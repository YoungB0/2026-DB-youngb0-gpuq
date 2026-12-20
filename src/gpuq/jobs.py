"""작업 제출·취소·조회 (FUNC-05 ~ FUNC-08)."""
from datetime import datetime, timezone

from psycopg import errors as pgerr

from .auth import Session
from .db import q, q1, run_tx
from .errors import AlreadyFinished, InsufficientCredit, InvalidInput, NotFound

STATUSES = {"QUEUED", "RUNNING", "SUCCEEDED", "FAILED", "CANCELLED"}
# 정렬 열은 바인딩할 수 없으므로 허용 목록에서만 고른다 (REQ-16)
SORTS = {
    "submitted": "j.submitted_at DESC, j.job_id DESC",
    "submitted_asc": "j.submitted_at ASC, j.job_id ASC",
    "est": "j.est_minutes DESC, j.job_id DESC",
    "status": "j.status ASC, j.job_id DESC",
}


def submit_job(conn, s: Session, title: str, command: str, est_minutes: int) -> tuple[int, int]:
    """예치 + 작업 등록 + 원장(HOLD) + 이력을 한 트랜잭션으로. (작업 ID, 남은 잔액) 반환."""
    sem = q1(conn, "QRY-04")
    if sem is None:
        raise InvalidInput("진행 중인 학기가 없어 제출할 수 없습니다")
    semester_id, max_est = sem[0], sem[2]
    if not (1 <= est_minutes <= max_est):
        raise InvalidInput(f"예상 시간은 1~{max_est}분이어야 합니다")
    if not title or len(title) > 100:
        raise InvalidInput("제목은 1~100자여야 합니다")

    def tx(c):
        r = q1(c, "QRY-05", s.user_id, semester_id, est_minutes)
        if r is None:
            w = q1(c, "QRY-13", s.user_id, semester_id)
            raise InsufficientCredit(f"잔액이 부족합니다 (필요 {est_minutes}, 잔액 {w[0] if w else 0})")
        wallet_id, balance = r
        job_id, _ = q1(c, "QRY-06", s.user_id, semester_id, title, command, est_minutes)
        q(c, "QRY-07", wallet_id, job_id, "HOLD", -est_minutes, s.user_id, "작업 제출 예치")
        q(c, "QRY-08", job_id, None, "QUEUED", "USER", s.user_id, None, None)
        return job_id, balance

    try:
        return run_tx(conn, tx)
    except pgerr.CheckViolation as e:
        raise InvalidInput(f"입력값이 제약조건을 위반했습니다 ({e.diag.constraint_name})") from e


def release(c, user_id: int, semester_id: int, job_id: int, refund: int, actor: int | None, memo: str) -> None:
    """남은 예치금 반환과 원장 기록 (QRY-10, QRY-07). 반환액이 0이면 아무것도 하지 않는다."""
    if refund > 0:
        wallet_id, _ = q1(c, "QRY-10", user_id, semester_id, refund)
        q(c, "QRY-07", wallet_id, job_id, "RELEASE", refund, actor, memo)


def cancel_job(conn, s: Session, job_id: int) -> tuple[int, int]:
    """본인 작업 취소. (과금 분, 반환 크레딧) 반환. 잠금 순서 job → wallet."""
    def tx(c):
        r = q1(c, "QRY-09", job_id, s.user_id)
        if r is None:
            raise AlreadyFinished(f"작업 {job_id}번은 없거나, 본인 작업이 아니거나, 이미 종료되었습니다")
        from_status, semester_id, refund, worker_id, charged = r
        release(c, s.user_id, semester_id, job_id, refund, s.user_id, "작업 취소 반환")
        q(c, "QRY-08", job_id, from_status, "CANCELLED", "USER", s.user_id, worker_id, None)
        return charged, refund
    return run_tx(conn, tx)


def list_my_jobs(conn, s: Session, status=None, keyword=None, since=None, until=None,
                 sort="submitted", page=1, size=20):
    if status is not None and status not in STATUSES:
        raise InvalidInput(f"상태는 {', '.join(sorted(STATUSES))} 중 하나여야 합니다")
    if sort not in SORTS:
        raise InvalidInput(f"정렬은 {', '.join(SORTS)} 중 하나여야 합니다")
    if page < 1 or not (1 <= size <= 100):
        raise InvalidInput("페이지는 1 이상, 크기는 1~100이어야 합니다")
    if keyword is not None:   # ILIKE 와일드카드 이스케이프
        keyword = keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    since = since or datetime(1970, 1, 1, tzinfo=timezone.utc)
    until = until or datetime(9999, 1, 1, tzinfo=timezone.utc)
    from .db import _PSYCOPG
    sql = _PSYCOPG["QRY-11"].replace("ORDER BY j.submitted_at DESC, j.job_id DESC", "ORDER BY " + SORTS[sort])
    params = {"p1": s.user_id, "p2": status, "p3": keyword, "p4": since, "p5": until,
              "p6": size, "p7": (page - 1) * size}
    return conn.execute(sql, params).fetchall()


def get_job_detail(conn, s: Session, job_id: int):
    rows = q(conn, "QRY-48", job_id, s.user_id)
    if not rows:
        raise NotFound(f"작업 {job_id}번을 찾을 수 없습니다")
    return rows
