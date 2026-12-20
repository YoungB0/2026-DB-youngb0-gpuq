"""대기 순번 조회와 작업 배정 (FUNC-09, FUNC-16)."""
from dataclasses import dataclass
from datetime import datetime

from .auth import Session
from .db import q, q1, run_tx
from .errors import NoSemester, NotQueued

TIER_NAME = {1: "긴급 승인", 2: "장기 대기", 3: "일반"}


@dataclass
class Claimed:
    job_id: int
    user_id: int
    est_minutes: int
    command: str
    attempt: int
    lease_expires_at: datetime
    lease_seconds: int
    skipped: list


def get_queue_position(conn, s: Session, job_id: int) -> tuple[int, int, int]:
    """(단계, 순번, 최근 사용량). 배정 질의(QRY-21)와 같은 정렬식."""
    r = q1(conn, "QRY-12", s.need_semester(), job_id, s.user_id)
    if r is None:
        raise NotQueued(f"작업 {job_id}번은 본인의 대기 중인 작업이 아닙니다")
    _, tier, recent, rank = r
    return tier, rank, recent


def claim_next_job(conn, worker_id: int) -> Claimed | None:
    """3단계 정렬로 후보를 SKIP LOCKED 잠금 → 그 사용자 지갑 잠금 → 실행 수 재확인 → RUNNING.
    상한이면 그 작업을 제외 목록에 넣고 새 트랜잭션에서 다음 후보를 찾는다."""
    sem = q1(conn, "QRY-04")
    if sem is None:
        raise NoSemester("진행 중인 학기가 없습니다")
    semester_id, max_running, lease_seconds = sem[0], sem[1], sem[5]
    skipped: list[int] = []

    class _Skip(Exception):
        pass

    while True:
        def tx(c):
            r = q1(c, "QRY-21", semester_id, skipped)
            if r is None:
                return None
            job_id, user_id, est = r
            q(c, "QRY-16", user_id, semester_id)                 # 잠금 순서: job(위) → wallet
            running = q1(c, "QRY-22", user_id, semester_id)[0]
            if running >= max_running:
                skipped.append(job_id)
                raise _Skip()                                     # 이 후보의 잠금을 풀고 다시
            attempt, lease, cmd = q1(c, "QRY-23", job_id, worker_id, lease_seconds)
            q(c, "QRY-08", job_id, "QUEUED", "RUNNING", "WORKER", None, worker_id, f"시도 {attempt}")
            return Claimed(job_id, user_id, est, cmd, attempt, lease, lease_seconds, list(skipped))
        try:
            return run_tx(conn, tx)
        except _Skip:
            continue
