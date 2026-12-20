"""동시성 시연 (FUNC-35). 연결 n개를 Barrier로 동시에 출발시킨다.

  python scripts/demo_concurrent.py submit --user choi --est 60 --n 2 --set-balance 60   (SC-12, TEST-04)
  python scripts/demo_concurrent.py claim --n 4 --prepare 10                             (SC-13, TEST-05)
  python scripts/demo_concurrent.py cancel_vs_complete                                   (SC-14, TEST-10)
  python scripts/demo_concurrent.py policy                                               (SC-15a, TEST-13)
  python scripts/demo_concurrent.py adjust --user lee --delta 100 --est 30 --repeat 20  (SC-15b, TEST-14)
  python scripts/demo_concurrent.py priority_vs_claim --n 20 [--unsafe]                  (D6, TEST-15)
"""
import argparse
import threading
import time

from _common import audit_counts, balance, connect, free_worker, scalar, sess

from gpuq import admin as A
from gpuq import jobs as J
from gpuq.db import q, q1
from gpuq.errors import GpuqError
from gpuq.priority import decide_priority  # noqa: F401
from gpuq.queue import claim_next_job
from gpuq.settle import complete_job
from gpuq.worker import register_worker


def race(specs):
    """specs: [(fn(conn, arg), setup(conn) -> arg), ...]
    각자 연결에서 setup을 마친 뒤 Barrier로 동시에 fn을 출발시킨다. 결과는 ("ok", 값) 또는 ("err", 메시지)."""
    bar = threading.Barrier(len(specs))
    out = [None] * len(specs)

    def run(i, fn, setup):
        conn = connect()
        try:
            arg = setup(conn)
            bar.wait()
            out[i] = ("ok", fn(conn, arg))
        except GpuqError as e:
            out[i] = ("err", str(e))
        except Exception as e:  # DB 오류도 이름과 함께 그대로 보여 줌
            out[i] = ("err", f"{type(e).__name__}: {e}")
        finally:
            conn.close()
    ts = [threading.Thread(target=run, args=(i, f, st)) for i, (f, st) in enumerate(specs)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    return out


def scenario_submit(user="choi", est=60, n=2, set_balance=None, log=print):
    c = connect()
    if set_balance is not None:
        cur = balance(c, user)
        if cur != set_balance:
            A.adjust_credit(c, sess(c, "ta_kim"), user, set_balance - cur, "시연 준비: 잔액 맞춤")
    before = balance(c, user)
    holds0 = scalar(c, "SELECT count(*) FROM credit_ledger WHERE entry_type = 'HOLD'")
    res = race([(lambda conn, s: J.submit_job(conn, s, "동시 제출", "sim:ok", est), lambda conn: sess(conn, user))] * n)
    for i, (k, v) in enumerate(res, 1):
        log(f"[{i}] " + (f"작업 {v[0]}번 제출됨 · 남은 잔액 {v[1]}" if k == "ok" else f"오류: {v}"))
    ok = sum(1 for k, _ in res if k == "ok")
    holds = scalar(c, "SELECT count(*) FROM credit_ledger WHERE entry_type = 'HOLD'") - holds0
    after = balance(c, user)
    log(f"결과: 성공 {ok} / 실패 {n - ok} · 잔액 {before} → {after} · 새 HOLD 원장 {holds}건")
    return {"ok": ok, "fail": n - ok, "before": before, "after": after, "holds": holds}


def scenario_claim(n=4, prepare=10, log=print):
    c = connect()
    users = ["jung", "yoon", "han", "seo", "kang"]
    for i in range(prepare):
        J.submit_job(c, sess(c, users[i % len(users)]), f"배정 대기 {i}", "sim:hang", 30)
    workers = [register_worker(c, f"gpu{i}") for i in range(n)]
    res = race([(lambda conn, w: claim_next_job(conn, w), (lambda conn, w=w: w)) for w in workers])
    got = [v.job_id if k == "ok" and v else None for k, v in res]
    log("  ".join(f"[gpu{i}] {('작업 ' + str(g) + '번') if g else '없음'}" for i, g in enumerate(got)))
    running = scalar(c, "SELECT count(*) FROM job WHERE status = 'RUNNING'")
    per_worker = scalar(c, "SELECT coalesce(max(n), 0) FROM (SELECT count(*) n FROM job WHERE status = 'RUNNING' GROUP BY worker_id) x")
    distinct = len({g for g in got if g})
    log(f"결과: 배정 {sum(1 for g in got if g)}건 · 서로 다른 작업 {distinct}개 · RUNNING {running}건 · 워커당 최대 {per_worker}건")
    return {"assigned": sum(1 for g in got if g), "distinct": distinct, "running": running, "per_worker_max": per_worker}


def _running_job(c, user="seo", est=30):
    s = sess(c, user)
    jid, _ = J.submit_job(c, s, "취소·완료 경쟁", "sim:hang", est)
    w, _ = free_worker(c, "gpu1")
    # 다른 대기 작업이 먼저 잡히지 않도록 이 작업이 잡힐 때까지 배정
    while True:
        cl = claim_next_job(c, w)
        if cl is None or cl.job_id == jid:
            break
        complete_job(c, w, cl.job_id, 1)
    return jid, w


def scenario_cancel_vs_complete(log=print):
    c = connect()
    jid, w = _running_job(c)
    rel0 = scalar(c, "SELECT count(*) FROM credit_ledger WHERE job_id = %s AND entry_type = 'RELEASE'", jid)
    res = race([
        (lambda conn, s: J.cancel_job(conn, s, jid), lambda conn: sess(conn, "seo")),
        (lambda conn, _: complete_job(conn, w, jid, 5), lambda conn: None),
    ])
    names = ["cancel", "complete"]
    for name, (k, v) in zip(names, res):
        if k == "ok":
            log(f"[{name}] 성공 · " + (f"과금 {v[0]}분 · 반환 {v[1]}" if name == "cancel" else f"반환 {v}"))
        else:
            log(f"[{name}] {v}")
    status = scalar(c, "SELECT status FROM job WHERE job_id = %s", jid)
    rel = scalar(c, "SELECT count(*) FROM credit_ledger WHERE job_id = %s AND entry_type = 'RELEASE'", jid) - rel0
    aw, aj = audit_counts(c)
    log(f"결과: 최종 상태 {status} · RELEASE 원장 {rel}건 · 감사 불일치 {aw + aj}건")
    return {"ok": sum(1 for k, _ in res if k == "ok"), "status": status, "release": rel, "audit": aw + aj}


def scenario_policy(log=print):
    c = connect()
    sid, ver, pol = A.read_policy(c)

    def change(val):
        def f(conn, s):
            p = A.Policy(**vars(pol))
            p.aging_minutes = val
            return A.update_policy(conn, s, sid, ver, p)
        return f
    res = race([(change(120), lambda conn: sess(conn, "ta_kim")), (change(240), lambda conn: sess(conn, "ta_kim"))])
    for i, (k, v) in enumerate(res, 1):
        log(f"[admin{i}] " + (f"설정 저장됨 · version {v}" if k == "ok" else f"오류: {v}"))
    _, ver2, pol2 = A.read_policy(c)
    log(f"결과: version {ver} → {ver2} · aging_minutes = {pol2.aging_minutes} (두 값이 섞이지 않음)")
    return {"ok": sum(1 for k, _ in res if k == "ok"), "version": ver2, "aging": pol2.aging_minutes}


def scenario_adjust(user="lee", delta=100, est=30, repeat=20, log=print):
    c = connect()
    start = balance(c, user)

    def admin_side(conn, s):
        for _ in range(repeat):
            A.adjust_credit(conn, s, user, delta, "동시 조정 시연")
        return repeat

    def user_side(conn, s):
        for _ in range(repeat):
            J.submit_job(conn, s, "동시 제출", "sim:ok", est)
        return repeat
    res = race([(admin_side, lambda conn: sess(conn, "ta_kim")), (user_side, lambda conn: sess(conn, user))])
    expect = start + delta * repeat - est * repeat
    final = balance(c, user)
    aw, aj = audit_counts(c)
    log(f"결과: 시작 {start:,} + 조정 {delta * repeat:,} - 예치 {est * repeat:,} = {expect:,} · 실제 잔액 {final:,} · 감사 불일치 {aw + aj}건")
    return {"ok": all(k == "ok" for k, _ in res), "expect": expect, "final": final, "audit": aw + aj}


def scenario_priority_vs_claim(n=20, unsafe=False, hold=0.3, log=print):
    """긴급 신청과 배정이 같은 작업·같은 지갑을 동시에 잠근다. 두 쪽 모두 잠금 사이에 hold초 쉬어 경쟁을 확실히 만든다.
    --unsafe면 신청 쪽이 wallet을 먼저 잠근다(잠금 순서 규칙 위반) → 교착을 재현한다."""
    from psycopg import errors as pgerr
    c = connect()
    sid = sess(c, "park").semester_id
    w, _ = free_worker(c, "gpu2")
    deadlocks, outcomes = 0, {}
    for i in range(n):
        jid, _ = J.submit_job(c, sess(c, "park"), f"교착 실험 {i}", "sim:hang", 10)
        uid = scalar(c, "SELECT user_id FROM job WHERE job_id = %s", jid)

        def requester(conn, _):
            with conn.transaction():
                if unsafe:
                    q(conn, "QRY-16", uid, sid); time.sleep(hold); q(conn, "QRY-15", jid, uid)
                else:
                    q(conn, "QRY-15", jid, uid); time.sleep(hold); q(conn, "QRY-16", uid, sid)
                q(conn, "QRY-18", jid, uid, "교착 실험용 긴급 신청입니다", "2099-01-01")
            return "신청"

        def claimer(conn, _):
            with conn.transaction():
                r = q1(conn, "QRY-21", sid, [])
                if r is None or r[0] != jid:
                    return "다른 작업/없음"
                time.sleep(hold)
                q(conn, "QRY-16", uid, sid)
                q(conn, "QRY-23", jid, w, 30)
            return "배정"
        res = race([(requester, lambda conn: None), (claimer, lambda conn: None)])
        for k, v in res:
            if k == "err" and "DeadlockDetected" in v:
                deadlocks += 1
        key = " / ".join(v if k == "ok" else ("교착" if "Deadlock" in v else "오류") for k, v in res)
        outcomes[key] = outcomes.get(key, 0) + 1
        J.cancel_job(c, sess(c, "park"), jid)   # 다음 회차를 위해 정상 절차로 취소(예치금 반환)
    mode = "잠금 순서 위반(wallet→job)" if unsafe else "잠금 순서 규칙(job→wallet)"
    log(f"{mode} · {n}회 · 교착 {deadlocks}건 · 결과 분포 {outcomes}")
    return {"deadlocks": deadlocks, "outcomes": outcomes}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("scenario", choices=["submit", "claim", "cancel_vs_complete", "policy", "adjust", "priority_vs_claim"])
    ap.add_argument("--user"); ap.add_argument("--est", type=int); ap.add_argument("--n", type=int)
    ap.add_argument("--set-balance", type=int); ap.add_argument("--prepare", type=int, default=10)
    ap.add_argument("--delta", type=int, default=100); ap.add_argument("--repeat", type=int, default=20)
    ap.add_argument("--unsafe", action="store_true")
    a = ap.parse_args()
    if a.scenario == "submit":
        scenario_submit(a.user or "choi", a.est or 60, a.n or 2, a.set_balance)
    elif a.scenario == "claim":
        scenario_claim(a.n or 4, a.prepare)
    elif a.scenario == "cancel_vs_complete":
        scenario_cancel_vs_complete()
    elif a.scenario == "policy":
        scenario_policy()
    elif a.scenario == "adjust":
        scenario_adjust(a.user or "lee", a.delta, a.est or 30, a.repeat)
    else:
        scenario_priority_vs_claim(a.n or 20, a.unsafe)


if __name__ == "__main__":
    main()
