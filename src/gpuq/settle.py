"""완료·실패 정산 (FUNC-18, FUNC-19).
각 함수는 한 트랜잭션: job 조건부 UPDATE(1순위 잠금) → wallet 반환(2순위) → 원장 → 이력.
중간에 프로세스가 죽으면 PostgreSQL이 전체를 롤백한다. 다시 보내면 status='RUNNING' 조건 때문에 한 번만 반영된다."""
from .db import q, q1, run_tx
from .errors import AlreadySettled, InvalidInput
from .jobs import release

# 시연용 장애 주입 지점 (scripts/demo_crash.py). 운영 중에는 None.
FAULT_HOOK = None


def complete_job(conn, worker_id: int, job_id: int, used_minutes: int) -> int:
    def tx(c):
        r = q1(c, "QRY-26", job_id, worker_id, used_minutes)
        if r is None:
            raise AlreadySettled(f"작업 {job_id}번은 이미 처리된 작업입니다 (취소·회수·정산 완료)")
        user_id, semester_id, refund = r
        if refund > 0:
            wallet_id, _ = q1(c, "QRY-10", user_id, semester_id, refund)
            if FAULT_HOOK:
                FAULT_HOOK("after_refund_update")
            q(c, "QRY-07", wallet_id, job_id, "RELEASE", refund, None, "완료 정산 반환")
        q(c, "QRY-08", job_id, "RUNNING", "SUCCEEDED", "WORKER", None, worker_id, f"사용 {used_minutes}분")
        return refund
    return run_tx(conn, tx)


def fail_job(conn, worker_id: int | None, job_id: int, reason: str, used_minutes: int) -> int:
    """reason: USER(사용분 과금) / SYSTEM(전액 환불). worker_id가 None이면 시스템 회수 경로."""
    if reason not in ("USER", "SYSTEM"):
        raise InvalidInput("실패 사유는 USER 또는 SYSTEM이어야 합니다")

    def tx(c):
        r = q1(c, "QRY-27", job_id, worker_id, reason, used_minutes)
        if r is None:
            raise AlreadySettled(f"작업 {job_id}번은 이미 처리된 작업입니다")
        user_id, semester_id, refund = r
        release(c, user_id, semester_id, job_id, refund, None, f"실패({reason}) 정산 반환")
        q(c, "QRY-08", job_id, "RUNNING", "FAILED", "SYSTEM" if worker_id is None else "WORKER",
          None, worker_id, f"실패 사유 {reason}")
        return refund
    return run_tx(conn, tx)
