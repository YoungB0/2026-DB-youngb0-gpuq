"""정산 도중 강제 종료 시연 (FUNC-36, SC-17, TEST-12).

  python scripts/demo_crash.py            # 새 작업을 만들어 실행 상태로 둔 뒤 시연
  python scripts/demo_crash.py --job N    # 이미 RUNNING인 작업 N으로 시연

자식 프로세스가 complete_job 트랜잭션에서 '지갑 반환 UPDATE'까지 실행하고 멈추면,
부모가 그 프로세스를 SIGKILL로 죽인다. 커밋 전이므로 PostgreSQL이 전체를 롤백해야 한다."""
import argparse
import multiprocessing as mp
import time

from _common import audit_counts, connect, free_worker, scalar, sess

from gpuq import jobs as J
from gpuq import settle
from gpuq.errors import AlreadySettled
from gpuq.queue import claim_next_job


def child(job_id, worker_id, used, pipe):
    def hook(stage):
        pipe.send(stage)
        time.sleep(60)                  # 부모가 죽일 때까지 커밋하지 않고 대기
    settle.FAULT_HOOK = hook
    conn = connect()
    settle.complete_job(conn, worker_id, job_id, used)
    pipe.send("committed")              # 여기까지 오면 안 됨


def state(c, job_id, user_id, sid):
    return (scalar(c, "SELECT status FROM job WHERE job_id = %s", job_id),
            scalar(c, "SELECT balance FROM wallet WHERE user_id = %s AND semester_id = %s", user_id, sid),
            scalar(c, "SELECT count(*) FROM credit_ledger WHERE job_id = %s AND entry_type = 'RELEASE'", job_id))


def demo_crash(job_id=None, used=15, log=print):
    c = connect()
    if job_id is None:
        s = sess(c, "lee")
        job_id, _ = J.submit_job(c, s, "강제 종료 시연", "sim:hang", 30)
        w, label = free_worker(c, "gpu0")
        while True:
            cl = claim_next_job(c, w)
            if cl is None or cl.job_id == job_id:
                break
            settle.complete_job(c, w, cl.job_id, 1)
    worker_id, user_id, sid, est = c.execute(
        "SELECT worker_id, user_id, semester_id, est_minutes FROM job WHERE job_id = %s AND status = 'RUNNING'",
        (job_id,)).fetchone()
    before = state(c, job_id, user_id, sid)
    log(f"[before] 작업 {job_id}번 = {before[0]} · 잔액 {before[1]:,} · RELEASE 원장 {before[2]}건")

    parent, kid = mp.Pipe()
    p = mp.Process(target=child, args=(job_id, worker_id, used, kid))
    p.start()
    stage = parent.recv() if parent.poll(10) else None
    log(f"[crash] 정산 트랜잭션 진행 중: {stage} (SUCCEEDED 변경 + 지갑 +{est - used} 실행, 원장 기록 전)")
    p.kill()                            # SIGKILL (Windows는 TerminateProcess)
    p.join()
    log(f"[crash] 프로세스 {p.pid} 강제 종료 (SIGKILL) · 커밋되지 않음")
    time.sleep(0.5)
    after = state(c, job_id, user_id, sid)
    log(f"[check] 작업 {job_id}번 = {after[0]} · 잔액 {after[1]:,} (변화 {after[1] - before[1]}) · RELEASE 원장 {after[2]}건")

    results = []
    for i in (1, 2):
        try:
            refund = settle.complete_job(c, worker_id, job_id, used)
            results.append(f"정산 성공 · 반환 {refund}")
        except AlreadySettled as e:
            results.append(str(e))
        log(f"[retry {i}] {results[-1]}")
    final = state(c, job_id, user_id, sid)
    aw, aj = audit_counts(c)
    log(f"[check] 작업 {job_id}번 = {final[0]} · 잔액 {final[1]:,} (정산 반환 +{final[1] - before[1]}) · "
        f"RELEASE 원장 {final[2]}건 · 감사 불일치 {aw + aj}건")
    return {"before": before, "after_crash": after, "retries": results, "final": final, "audit": aw + aj,
            "expected_refund": est - used}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--job", type=int)
    ap.add_argument("--used", type=int, default=15)
    a = ap.parse_args()
    demo_crash(a.job, a.used)
