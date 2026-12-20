"""점유 만료 작업 회수 (FUNC-20). 여러 개를 동시에 돌려도 SKIP LOCKED 때문에 같은 작업을 두 번 처리하지 않는다."""
from .db import q, run_tx
from .jobs import release


def reclaim_expired_jobs(conn) -> tuple[list, list]:
    """(대기열로 되돌린 작업, SYSTEM 실패 처리한 작업) 목록."""
    def tx(c):
        requeued, failed = [], []
        for job_id, attempt, max_attempts, worker_id in q(c, "QRY-28"):
            if attempt < max_attempts:
                if q(c, "QRY-29", job_id) == 1:
                    q(c, "QRY-08", job_id, "RUNNING", "QUEUED", "SYSTEM", None, worker_id,
                      f"점유 만료 회수 (시도 {attempt}/{max_attempts})")
                    requeued.append((job_id, attempt, max_attempts))
            else:
                r = q(c, "QRY-27", job_id, None, "SYSTEM", 0)
                if r:
                    user_id, semester_id, refund = r[0]
                    release(c, user_id, semester_id, job_id, refund, None, "시스템 실패 전액 환불")
                    q(c, "QRY-08", job_id, "RUNNING", "FAILED", "SYSTEM", None, worker_id,
                      f"재시도 한도 초과 (시도 {attempt}/{max_attempts})")
                    failed.append((job_id, refund))
        return requeued, failed
    return run_tx(conn, tx)
