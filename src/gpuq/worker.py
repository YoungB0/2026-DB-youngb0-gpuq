"""모의 워커 (FUNC-15, FUNC-17, FUNC-21).
실제 GPU 연산 대신 명령을 해석해 시간을 보낸다.
  sim:ok:N    N분 실행 후 완료
  sim:fail:N  N분 실행 후 사용자 오류로 실패 (사용분 과금)
  sim:hang    끝나지 않음 (예상 시간 도달 시 강제 종료 → 사용자 책임 실패)
시간 배율: 환경변수 GPUQ_SIM_SEC_PER_MIN (기본 0.05초 = 모의 1분)."""
import os
import socket
import time

from .db import connect, q, q1
from .errors import AlreadySettled, NotFound
from .queue import TIER_NAME, claim_next_job
from .settle import complete_job, fail_job

SEC_PER_MIN = float(os.environ.get("GPUQ_SIM_SEC_PER_MIN", "0.05"))


def register_worker(conn, gpu_label: str, worker_name: str | None = None) -> int:
    worker_name = worker_name or f"worker-{gpu_label}"
    r = q1(conn, "QRY-30", gpu_label, worker_name)
    if r is None:
        raise NotFound(f"GPU '{gpu_label}'가 없거나 비활성 상태입니다")
    return r[0]


def heartbeat(conn, worker_id: int, job_id: int, lease_seconds: int) -> bool:
    with conn.transaction():
        ok = q1(conn, "QRY-24", job_id, worker_id, lease_seconds) is not None
        q(conn, "QRY-25", worker_id)
    return ok


def parse(cmd: str, est: int) -> tuple[str, int]:
    parts = cmd.split(":")
    if len(parts) >= 2 and parts[0] == "sim":
        kind = parts[1]
        n = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else est
        if kind in ("ok", "fail"):
            return kind, n
        if kind == "hang":
            return "hang", 10**9
    return "ok", est


def run_job(conn, worker_id: int, label: str, job, log=print) -> str:
    kind, n = parse(job.command, job.est_minutes)
    minutes = min(n, job.est_minutes)                    # 예상 시간에 도달하면 강제 종료 (REQ-05)
    timed_out = n > job.est_minutes
    beat_every = max(1.0, job.lease_seconds / 3)
    start = time.monotonic()
    last_beat = start
    while time.monotonic() - start < minutes * SEC_PER_MIN:
        time.sleep(min(0.2, minutes * SEC_PER_MIN))
        if time.monotonic() - last_beat >= beat_every:
            last_beat = time.monotonic()
            if not heartbeat(conn, worker_id, job.job_id, job.lease_seconds):
                log(f"[worker-{label}] 점유 잃음: 작업 {job.job_id}번 (취소 또는 회수됨) → 실행 중단")
                return "lost"
    try:
        if timed_out or kind == "hang":
            refund = fail_job(conn, worker_id, job.job_id, "USER", job.est_minutes)
            log(f"[worker-{label}] 시간 초과 강제 종료: 작업 {job.job_id}번 · 과금 {job.est_minutes}분 · 반환 {refund}")
            return "timeout"
        if kind == "fail":
            refund = fail_job(conn, worker_id, job.job_id, "USER", minutes)
            log(f"[worker-{label}] 실패(USER): 작업 {job.job_id}번 · 사용 {minutes}분 · 반환 {refund}")
            return "failed"
        refund = complete_job(conn, worker_id, job.job_id, minutes)
        log(f"[worker-{label}] 완료: 작업 {job.job_id}번 · 사용 {minutes}분 · 반환 {refund}")
        return "done"
    except AlreadySettled as e:
        log(f"[worker-{label}] {e}")
        return "lost"


def run_mock_worker(gpu_label: str, once: bool = False, poll_seconds: float = 1.0, log=print) -> None:
    conn = connect()
    worker_id = register_worker(conn, gpu_label, f"worker-{gpu_label}")
    log(f"[worker-{gpu_label}] 시작 (worker_id={worker_id}, pid={os.getpid()}, host={socket.gethostname()})")
    while True:
        job = claim_next_job(conn, worker_id)
        if job is None:
            if once:
                log(f"[worker-{gpu_label}] 대기 작업 없음")
                return
            time.sleep(poll_seconds)
            continue
        for sk in job.skipped:
            log(f"[worker-{gpu_label}] 건너뜀: 작업 {sk}번 (사용자 동시 실행 상한)")
        log(f"[worker-{gpu_label}] 배정: 작업 {job.job_id}번 (user_id={job.user_id}, 예상 {job.est_minutes}분, "
            f"시도 {job.attempt}, 명령 {job.command})")
        run_job(conn, worker_id, gpu_label, job, log)
        if once:
            return
