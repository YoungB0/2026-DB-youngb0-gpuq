"""관리자 기능 (FUNC-04, FUNC-22 ~ FUNC-26)."""
from dataclasses import dataclass, fields
from datetime import date

from psycopg import errors as pgerr

from .auth import Session, hash_password, require_role
from .db import q, q1, run_tx
from .errors import (ActiveJobsRemain, DuplicateLogin, InvalidInput, NegativeBalance, NotFound,
                     VersionConflict)


@dataclass
class Policy:
    max_running_per_user: int = 2
    max_est_minutes: int = 720
    aging_minutes: int = 180
    usage_window_days: int = 7
    lease_seconds: int = 30
    max_attempts: int = 3
    priority_limit: int = 3


POLICY_FIELDS = [f.name for f in fields(Policy)]


def create_user(conn, admin: Session, login_name: str, display_name: str, role: str, password: str) -> tuple[int, int]:
    """(사용자 ID, 비례 지급액)"""
    require_role(admin, "ADMIN")
    if role not in ("STUDENT", "ADMIN"):
        raise InvalidInput("역할은 STUDENT 또는 ADMIN이어야 합니다")

    def tx(c):
        uid = q1(c, "QRY-02", login_name, display_name, role, hash_password(password))[0]
        sem = q1(c, "QRY-04")
        granted = 0
        if sem:
            rows = q(c, "QRY-03", uid, sem[0], admin.user_id)
            granted = rows[0][0] if rows else 0
        return uid, granted

    try:
        return run_tx(conn, tx)
    except pgerr.UniqueViolation as e:
        raise DuplicateLogin(f"로그인 이름 '{login_name}'은 이미 사용 중입니다") from e
    except pgerr.CheckViolation as e:
        raise InvalidInput("로그인 이름은 영문 소문자·숫자·밑줄 3~30자여야 합니다") from e


def semester_id_by_code(conn, code: str) -> tuple[int, object]:
    r = q1(conn, "QRY-49", code)
    if r is None:
        raise NotFound(f"학기 '{code}'가 없습니다")
    return r


def create_semester(conn, admin: Session, code: str, starts_on: date, ends_on: date, base_credit: int,
                    policy: Policy) -> int:
    require_role(admin, "ADMIN")
    p = policy
    try:
        return run_tx(conn, lambda c: q1(c, "QRY-31", code, starts_on, ends_on, base_credit,
                                         p.max_running_per_user, p.max_est_minutes, p.aging_minutes,
                                         p.usage_window_days, p.lease_seconds, p.max_attempts,
                                         p.priority_limit, admin.user_id)[0])
    except pgerr.ExclusionViolation as e:
        raise InvalidInput("다른 학기와 기간이 겹칩니다") from e
    except pgerr.UniqueViolation as e:
        raise InvalidInput(f"학기 코드 '{code}'가 이미 있습니다") from e
    except pgerr.CheckViolation as e:
        raise InvalidInput(f"설정값이 허용 범위를 벗어났습니다 ({e.diag.constraint_name})") from e


def grant_semester_credits(conn, admin: Session, code: str) -> tuple[int, int]:
    """(지급 인원, 1인당 지급액). 이미 지갑이 있는 사용자는 건너뛰므로 다시 실행해도 중복 지급 없음."""
    require_role(admin, "ADMIN")
    sid, _ = semester_id_by_code(conn, code)
    rows = run_tx(conn, lambda c: q(c, "QRY-32", sid, admin.user_id))
    return len(rows), (rows[0][1] if rows else 0)


def close_semester(conn, admin: Session, code: str) -> tuple[int, int]:
    """(소멸 인원, 소멸 금액). 활성 작업이 있으면 전체 롤백."""
    require_role(admin, "ADMIN")
    sid, closed = semester_id_by_code(conn, code)
    if closed is not None:
        raise InvalidInput(f"학기 '{code}'는 이미 마감되었습니다")

    def tx(c):
        q(c, "QRY-33", sid)                                   # 지갑 전체를 ID 순으로 잠금
        active = q1(c, "QRY-34", sid)[0]
        if active:
            raise ActiveJobsRemain(f"대기·실행 중인 작업 {active}건이 남아 있어 마감할 수 없습니다")
        expired = q(c, "QRY-35", sid, admin.user_id)
        q(c, "QRY-36", sid, admin.user_id)
        return len(expired), sum(e[1] for e in expired)
    return run_tx(conn, tx)


def adjust_credit(conn, admin: Session, login_name: str, delta: int, memo: str) -> int:
    require_role(admin, "ADMIN")
    if delta == 0:
        raise InvalidInput("조정액은 0이 아니어야 합니다")
    sid = admin.need_semester()

    def tx(c):
        u = q1(c, "QRY-01", login_name)
        if u is None:
            raise NotFound(f"사용자 '{login_name}'이 없습니다")
        r = q1(c, "QRY-37", u[0], sid, delta)                 # 상대 갱신: balance = balance + delta
        if r is None:
            raise NegativeBalance("조정 후 잔액이 0보다 작아집니다")
        wallet_id, balance = r
        q(c, "QRY-07", wallet_id, None, "ADJUST", delta, admin.user_id, memo or "관리자 조정")
        return balance
    return run_tx(conn, tx)


def read_policy(conn) -> tuple[int, int, Policy]:
    """(학기 ID, version, 설정값)"""
    r = q1(conn, "QRY-04")
    if r is None:
        raise NotFound("진행 중인 학기가 없습니다")
    sid, mr, me, ag, uw, ls, ma, pl, ver = r
    return sid, ver, Policy(mr, me, ag, uw, ls, ma, pl)


def update_policy(conn, admin: Session, semester_id: int, expected_version: int, p: Policy) -> int:
    require_role(admin, "ADMIN")
    try:
        r = run_tx(conn, lambda c: q1(c, "QRY-38", semester_id, expected_version, p.max_running_per_user,
                                      p.max_est_minutes, p.aging_minutes, p.usage_window_days,
                                      p.lease_seconds, p.max_attempts, p.priority_limit, admin.user_id))
    except pgerr.CheckViolation as e:
        raise InvalidInput(f"설정값이 허용 범위를 벗어났습니다 ({e.diag.constraint_name})") from e
    if r is None:
        cur = q1(conn, "QRY-04")
        raise VersionConflict(f"다른 관리자가 먼저 변경했습니다 (읽은 version {expected_version}, "
                              f"현재 {cur[8] if cur else '?'}) — 다시 읽고 시도하세요")
    return r[0]
