"""긴급 신청과 심사 (FUNC-12 ~ FUNC-14)."""
from datetime import datetime

from psycopg import errors as pgerr

from .auth import Session, require_role
from .db import q, q1, run_tx
from .errors import (AlreadyDecided, ConflictOfInterest, DuplicateRequest, InvalidInput, NotQueued,
                     PriorityLimitExceeded)


def request_priority(conn, s: Session, job_id: int, reason: str, deadline_at: datetime) -> tuple[int, int, int]:
    """(신청 ID, 이번 학기 사용 횟수, 한도). 잠금 순서 job → wallet (설계 결정 D6)."""
    if not reason or not (10 <= len(reason) <= 500):
        raise InvalidInput("사유는 10~500자로 적어 주세요")

    def tx(c):
        j = q1(c, "QRY-15", job_id, s.user_id)                 # 1순위: job 행 잠금
        if j is None or j[1] != "QUEUED":
            raise NotQueued(f"작업 {job_id}번은 본인의 대기 중인 작업이 아닙니다")
        semester_id = j[0]
        q(c, "QRY-16", s.user_id, semester_id)                 # 2순위: wallet 행 잠금 (같은 사용자 신청 직렬화)
        limit = q1(c, "QRY-04")[7]
        used = q1(c, "QRY-17", s.user_id, semester_id)[0]
        if used >= limit:
            raise PriorityLimitExceeded(f"이번 학기 긴급 신청 한도({limit}회)를 모두 사용했습니다")
        rid = q1(c, "QRY-18", job_id, s.user_id, reason, deadline_at)[0]
        return rid, used + 1, limit

    try:
        return run_tx(conn, tx)
    except pgerr.UniqueViolation as e:
        raise DuplicateRequest(f"작업 {job_id}번은 이미 긴급 신청되어 있습니다") from e
    except pgerr.CheckViolation as e:
        raise InvalidInput("마감 시각은 지금 이후여야 합니다") from e


def list_pending_requests(conn, admin: Session):
    require_role(admin, "ADMIN")
    return q(conn, "QRY-19")


def decide_priority(conn, admin: Session, request_id: int, approve: bool) -> int:
    require_role(admin, "ADMIN")
    try:
        r = run_tx(conn, lambda c: q1(c, "QRY-20", request_id, "APPROVED" if approve else "REJECTED", admin.user_id))
    except pgerr.CheckViolation as e:
        if e.diag.constraint_name == "ck_no_self_approval":
            raise ConflictOfInterest("본인 작업의 긴급 신청은 승인·거절할 수 없습니다 (ck_no_self_approval)") from e
        raise
    if r is None:
        raise AlreadyDecided(f"신청 {request_id}번은 없거나, 이미 심사되었거나, 작업이 대기 중이 아닙니다")
    return r[0]
