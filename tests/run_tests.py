"""명세서 Test 시트의 TEST-01 ~ TEST-20을 실제 DB에서 실행한다.
각 테스트 전에 ./gpuq init 으로 DB를 처음 상태로 되돌린다 (테스트끼리 영향 없음).

  python tests/run_tests.py            # 전체
  python tests/run_tests.py 04 10      # 일부

결과: tests/results.json, tests/results.md (명세서 Test 시트 '실제 결과·통과 여부'에 반영)"""
import json
import os
import subprocess
import sys
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

from _common import audit_counts, balance, connect, scalar, sess  # noqa: E402
import demo_concurrent as DC  # noqa: E402
from demo_crash import demo_crash  # noqa: E402
from explain_compare import explain_compare  # noqa: E402
from gpuq import admin as A  # noqa: E402
from gpuq import jobs as J  # noqa: E402
from gpuq import priority as P  # noqa: E402
from gpuq.db import init_db, q1  # noqa: E402
from gpuq.errors import (ActiveJobsRemain, AlreadyFinished, ConflictOfInterest, InsufficientCredit,  # noqa: E402
                         InvalidInput, NotFound, PriorityLimitExceeded)
from gpuq.queue import claim_next_job, get_queue_position  # noqa: E402
from gpuq.reclaim import reclaim_expired_jobs  # noqa: E402
from gpuq.worker import register_worker  # noqa: E402

GPUQ = [sys.executable, str(ROOT / "run_gpuq.py")]
KST = timezone(timedelta(hours=9))
quiet = lambda *a, **k: None  # noqa: E731


def cli(*args, env=None):
    r = subprocess.run([*GPUQ, *args], capture_output=True, text=True, env={**os.environ, **(env or {})})
    return r.returncode, (r.stdout + r.stderr).strip()


def expect_err(exc, fn, *a):
    try:
        fn(*a)
    except exc as e:
        return str(e)
    raise AssertionError(f"{exc.__name__}가 나야 하는데 성공함")


def set_policy(c, **kw):
    sid, ver, pol = A.read_policy(c)
    for k, v in kw.items():
        setattr(pol, k, v)
    A.update_policy(c, sess(c, "ta_kim"), sid, ver, pol)


def counts(c):
    return (scalar(c, "SELECT count(*) FROM job"), scalar(c, "SELECT count(*) FROM credit_ledger"))


# ------------------------------------------------------------------ 테스트
def t01(c):
    b0 = balance(c, "lee")
    rc, out = cli("submit", "--as", "lee", "--title", "t1", "--cmd", "sim:ok:20", "--est", "30")
    jid = int(out.split("작업 ")[1].split("번")[0])
    rc2, out2 = cli("worker", "run", "gpu0", "--once")
    st, ch = c.execute("SELECT status, charged_minutes FROM job WHERE job_id = %s", (jid,)).fetchone()
    led = c.execute("SELECT entry_type, amount FROM credit_ledger WHERE job_id = %s ORDER BY entry_id", (jid,)).fetchall()
    b1 = balance(c, "lee")
    ok = st == "SUCCEEDED" and ch == 20 and led == [("HOLD", -30), ("RELEASE", 10)] and b1 - b0 == -20
    return ok, f"job {st}, charged {ch}. 원장 {led}. 잔액 {b0}→{b1} (차이 {b1 - b0})"


def t02(c):
    A.adjust_credit(c, sess(c, "ta_kim"), "choi", 50 - balance(c, "choi"), "테스트 준비")
    before = counts(c), balance(c, "choi")
    msg = expect_err(InsufficientCredit, J.submit_job, c, sess(c, "choi"), "big", "sim:ok", 100)
    after = counts(c), balance(c, "choi")
    return before == after, f"'{msg}'. job·원장 행 수 {before[0]}→{after[0]}, 잔액 {before[1]}→{after[1]}"


def t03(c):
    s = sess(c, "lee")
    m0 = expect_err(InvalidInput, J.submit_job, c, s, "t", "sim:ok", 0)
    m1 = expect_err(InvalidInput, J.submit_job, c, s, "t", "sim:ok", 721)
    evil = "'; DROP TABLE job; --"
    jid, _ = J.submit_job(c, s, evil, "sim:ok:1", 5)
    title = scalar(c, "SELECT title FROM job WHERE job_id = %s", jid)
    exists = scalar(c, "SELECT to_regclass('job') IS NOT NULL")
    ok = title == evil and exists
    return ok, f"est 0 → '{m0}', est 721 → '{m1}'. 인젝션 문자열 제목 그대로 저장={title == evil}, job 테이블 유지={exists}"


def t04(c):
    r = DC.scenario_submit("choi", 60, 2, 60, log=quiet)
    ok = r["ok"] == 1 and r["fail"] == 1 and r["after"] == 0 and r["holds"] == 1
    return ok, f"성공 {r['ok']}건, 실패 {r['fail']}건(잔액 부족). 잔액 {r['before']}→{r['after']}, 새 HOLD {r['holds']}건"


def t05(c):
    r = DC.scenario_claim(4, 10, log=quiet)
    ok = r["assigned"] == 4 and r["distinct"] == 4 and r["running"] == 4 and r["per_worker_max"] == 1
    return ok, f"배정 {r['assigned']}건, 서로 다른 작업 {r['distinct']}개, RUNNING {r['running']}건, 워커당 최대 {r['per_worker_max']}건"


def t06(c):
    set_policy(c, usage_window_days=30)          # 시드의 과거 사용량이 '최근 사용량'에 들어가도록
    jl, _ = J.submit_job(c, sess(c, "lee"), "lee 일반", "sim:hang", 10)
    js, _ = J.submit_job(c, sess(c, "seo"), "seo 일반", "sim:hang", 10)
    ja, _ = J.submit_job(c, sess(c, "kang"), "kang 오래 대기", "sim:hang", 10)
    c.execute("UPDATE job SET submitted_at = now() - interval '4 hours' WHERE job_id = %s", (ja,))  # 테스트 준비: 4시간 전 제출
    jp, _ = J.submit_job(c, sess(c, "park"), "park 긴급", "sim:hang", 10)
    rid, _, _ = P.request_priority(c, sess(c, "park"), jp, "학회 마감이 임박했습니다 (테스트)", datetime.now(KST) + timedelta(days=2))
    P.decide_priority(c, sess(c, "ta_kim"), rid, True)
    pos = {n: get_queue_position(c, sess(c, u), j)[:2] for n, u, j in
           [("park", "park", jp), ("kang", "kang", ja), ("seo", "seo", js), ("lee", "lee", jl)]}
    names = {jl: "lee", js: "seo", ja: "kang", jp: "park"}
    order = [names.get(claim_next_job(c, register_worker(c, f"gpu{i}")).job_id) for i in range(4)]
    ok = order == ["park", "kang", "seo", "lee"] and [pos[n][1] for n in order] == [1, 2, 3, 4]
    return ok, f"배정 순서 {order}. 조회한 (단계, 순번) {pos}"


def t07(c):
    s = sess(c, "lee")
    lee = [J.submit_job(c, s, f"lee {i}", "sim:hang", 10)[0] for i in range(3)]
    jj, _ = J.submit_job(c, sess(c, "jung"), "jung", "sim:hang", 10)
    got = [claim_next_job(c, register_worker(c, f"gpu{i}")) for i in range(4)]
    run = dict(c.execute("SELECT u.login_name, count(*) FROM job j JOIN app_user u USING (user_id) "
                         "WHERE j.status = 'RUNNING' GROUP BY 1").fetchall())
    third = scalar(c, "SELECT status FROM job WHERE job_id = %s", lee[2])
    ok = run == {"lee": 2, "jung": 1} and third == "QUEUED" and got[3] is None
    return ok, f"RUNNING {run}, lee 세 번째 작업 {third}, 4번째 워커 배정 결과 {'없음' if got[3] is None else got[3].job_id}(상한으로 건너뜀)"


def t08(c):
    s = sess(c, "ta_kim")
    jid, _ = J.submit_job(c, s, "조교 실험", "sim:ok", 10)
    rid, _, _ = P.request_priority(c, s, jid, "조교 본인 실험 마감 임박", datetime.now(KST) + timedelta(days=1))
    msg = expect_err(ConflictOfInterest, P.decide_priority, c, s, rid, True)
    dec = scalar(c, "SELECT decision FROM priority_request WHERE request_id = %s", rid)
    return dec == "PENDING", f"'{msg}'. decision {dec}"


def t09(c):
    s = sess(c, "park")
    jobs = [J.submit_job(c, s, f"p{i}", "sim:ok", 10)[0] for i in range(4)]
    dl = datetime.now(KST) + timedelta(days=3)
    for j in jobs[:3]:
        P.request_priority(c, s, j, "논문 마감 때문에 긴급 신청합니다", dl)
    msg = expect_err(PriorityLimitExceeded, P.request_priority, c, s, jobs[3], "논문 마감 때문에 긴급 신청합니다", dl)
    n = scalar(c, "SELECT count(*) FROM priority_request")
    return n == 3, f"3건 등록 후 4번째 '{msg}'. priority_request {n}행"


def t10(c):
    res = [DC.scenario_cancel_vs_complete(log=quiet) for _ in range(5)]
    ok = all(r["ok"] == 1 and r["release"] == 1 and r["audit"] == 0 for r in res)
    return ok, "5회 반복: " + "; ".join(f"{r['status']}·성공 {r['ok']}·RELEASE {r['release']}" for r in res) + \
        f". 감사 불일치 {sum(r['audit'] for r in res)}건"


def t11(c):
    set_policy(c, lease_seconds=10, max_attempts=2)
    jid, _ = J.submit_job(c, sess(c, "seo"), "멈추는 작업", "sim:hang", 30)
    log = []
    for gpu in ("gpu3", "gpu2"):
        p = subprocess.Popen([*GPUQ, "worker", "run", gpu, "--once"], stdout=subprocess.PIPE, text=True,
                             env=os.environ.copy())
        for _ in range(50):
            if scalar(c, "SELECT status FROM job WHERE job_id = %s", jid) == "RUNNING":
                break
            time.sleep(0.2)
        p.kill()                                       # kill -9 (Windows는 TerminateProcess)
        p.wait()
        time.sleep(11)                                 # 점유 만료 대기 (lease_seconds = 10)
        requeued, failed = reclaim_expired_jobs(c)
        log.append(f"{gpu} kill -9 → 회수 {requeued or failed}")
    st, reason, ch, att = c.execute("SELECT status, fail_reason, charged_minutes, attempt_count FROM job WHERE job_id = %s",
                                    (jid,)).fetchone()
    led = c.execute("SELECT entry_type, amount FROM credit_ledger WHERE job_id = %s ORDER BY entry_id", (jid,)).fetchall()
    ok = st == "FAILED" and reason == "SYSTEM" and ch == 0 and led == [("HOLD", -30), ("RELEASE", 30)]
    return ok, "; ".join(log) + f". 최종 {st}({reason}), 시도 {att}회, 과금 {ch}, 원장 {led}"


def t12(c):
    r = demo_crash(log=quiet)
    b, a, f = r["before"], r["after_crash"], r["final"]
    ok = (a == b and r["retries"][0].startswith("정산 성공") and "이미 처리된" in r["retries"][1]
          and f[0] == "SUCCEEDED" and f[2] == 1 and f[1] - b[1] == r["expected_refund"] and r["audit"] == 0)
    return ok, (f"강제 종료 직후 (상태, 잔액, RELEASE) {b}→{a} (변화 없음). 재정산 1회차 '{r['retries'][0]}', "
                f"2회차 '{r['retries'][1]}'. 최종 {f}, 감사 불일치 {r['audit']}건")


def t13(c):
    r = DC.scenario_policy(log=quiet)
    return r["ok"] == 1 and r["version"] == 2, f"성공 {r['ok']}건·VersionConflict 1건. version 1→{r['version']}, aging {r['aging']}(한쪽 값만 반영)"


def t14(c):
    r = DC.scenario_adjust("lee", 100, 30, 20, log=quiet)
    ok = r["ok"] and r["final"] == r["expect"] and r["audit"] == 0
    return ok, f"20회씩 동시 실행. 기대 잔액 {r['expect']:,}, 실제 {r['final']:,}, 감사 불일치 {r['audit']}건"


def t15(c):
    safe = DC.scenario_priority_vs_claim(20, unsafe=False, log=quiet)
    unsafe = DC.scenario_priority_vs_claim(5, unsafe=True, log=quiet)
    ok = safe["deadlocks"] == 0 and unsafe["deadlocks"] > 0
    return ok, (f"규칙(job→wallet) 20회: 교착 {safe['deadlocks']}건 {safe['outcomes']}. "
                f"대조군(wallet→job) 5회: 교착 {unsafe['deadlocks']}건 → 잠금 순서 규칙이 교착을 막음을 확인")


def t16(c):
    a = sess(c, "ta_kim")
    jid, _ = J.submit_job(c, sess(c, "lee"), "남은 작업", "sim:ok", 10)
    before = (scalar(c, "SELECT sum(balance) FROM wallet"), counts(c))
    msg = expect_err(ActiveJobsRemain, A.close_semester, c, a, "2026-2")
    mid = (scalar(c, "SELECT sum(balance) FROM wallet"), counts(c))
    J.cancel_job(c, sess(c, "lee"), jid)
    total = scalar(c, "SELECT sum(balance) FROM wallet")
    n, expired = A.close_semester(c, a, "2026-2")
    after = scalar(c, "SELECT sum(balance) FROM wallet")
    exp_sum = -scalar(c, "SELECT sum(amount) FROM credit_ledger WHERE entry_type = 'EXPIRE'")
    closed = scalar(c, "SELECT closed_at IS NOT NULL FROM semester WHERE code = '2026-2'")
    ok = before == mid and after == 0 and exp_sum == total == expired and closed
    return ok, (f"1회차 '{msg}', 변화 없음={before == mid}. 2회차: {n}명 소멸, 소멸 전 잔액 합 {total:,} = "
                f"EXPIRE 합 {exp_sum:,}, 마감 후 잔액 합 {after}, closed_at 기록={closed}")


def t17(c):
    DC.scenario_submit("choi", 60, 2, 60, log=quiet)
    DC.scenario_cancel_vs_complete(log=quiet)
    DC.scenario_adjust("lee", 100, 30, 5, log=quiet)
    demo_crash(log=quiet)
    cli("worker", "run", "gpu3", "--once")
    w, j = audit_counts(c)
    nj = scalar(c, "SELECT count(*) FROM job")
    return w == 0 and j == 0, f"제출·배정·완료·취소·조정·강제 종료 시나리오 실행 후 작업 {nj:,}건 감사: 잔액-원장 {w}건, 작업-원장 {j}건"


def t18(c):
    r = explain_compare("ix_job_usage", 10000, 7, log=quiet)
    def pick(p, key):
        return next((ln.strip() for ln in p.splitlines() if key in ln), "")
    wo, wi = r["without"], r["with"]
    ok = "Seq Scan" in wo and "Index Only Scan" in wi
    return ok, (f"job {r['total']:,}행(최근 7일 {r['recent']}행). 없음: {pick(wo, 'Scan on job')[:60]}… {pick(wo, 'Execution Time')}, "
                f"{pick(wo, 'Buffers')}. 있음: Index Only Scan using ix_job_usage… {pick(wi, 'Execution Time')}, {pick(wi, 'Buffers')}")


def t19(c):
    jid, _ = J.submit_job(c, sess(c, "lee"), "lee 작업", "sim:ok", 10)
    m1 = expect_err(AlreadyFinished, J.cancel_job, c, sess(c, "park"), jid)
    m2 = expect_err(NotFound, J.get_job_detail, c, sess(c, "park"), jid)
    st = scalar(c, "SELECT status FROM job WHERE job_id = %s", jid)
    return st == "QUEUED", f"취소 '{m1}', 조회 '{m2}'. 작업 상태 {st} 그대로"


def t20(c):
    base = os.environ["GPUQ_DSN"]
    admin_dsn = base.replace("dbname=gpuq", "dbname=postgres")
    with __import__("psycopg").connect(admin_dsn, autocommit=True) as a:
        a.execute("DROP DATABASE IF EXISTS gpuq_test")
        a.execute("CREATE DATABASE gpuq_test")
    env = {"GPUQ_DSN": base.replace("dbname=gpuq", "dbname=gpuq_test")}
    r1 = cli("init", env=env)
    r2 = cli("submit", "--as", "lee", "--title", "재현", "--cmd", "sim:ok:20", "--est", "30", env=env)
    r3 = cli("worker", "run", "gpu0", "--once", env=env)
    r4 = cli("audit", "--as", "ta_kim", env=env)
    ok = all(r[0] == 0 for r in (r1, r2, r3, r4)) and "불일치 0건" in r4[1] and "완료" in r3[1]
    with __import__("psycopg").connect(admin_dsn, autocommit=True) as a:
        a.execute("DROP DATABASE gpuq_test")
    return ok, f"빈 DB gpuq_test 생성 → init '{r1[1]}' → submit '{r2[1]}' → worker '{r3[1].splitlines()[-1]}' → audit '{r4[1].splitlines()[0]}'"


TESTS = {f"{i:02d}": globals()[f"t{i:02d}"] for i in range(1, 21)}


def main(only):
    results = {}
    for k, fn in TESTS.items():
        if only and k not in only:
            continue
        init_db()
        c = connect()
        t0 = time.time()
        try:
            ok, actual = fn(c)
        except Exception as e:
            ok, actual = False, f"예외: {type(e).__name__}: {e}\n{traceback.format_exc(limit=3)}"
        c.close()
        results[f"TEST-{k}"] = {"pass": bool(ok), "actual": actual, "seconds": round(time.time() - t0, 1)}
        print(f"TEST-{k} {'PASS' if ok else 'FAIL'} ({results[f'TEST-{k}']['seconds']}s) {actual}", flush=True)
    init_db()
    out = ROOT / "tests"
    stamp = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    meta = {"run_at": stamp, "postgres": scalar(connect(), "SHOW server_version"), "results": results}
    (out / "results.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2))
    md = [f"# 테스트 결과 ({stamp}, PostgreSQL {meta['postgres']})", "", "| ID | 결과 | 실제 결과 |", "|---|---|---|"]
    md += [f"| {k} | {'통과' if v['pass'] else '실패'} | {v['actual'].replace('|', '/')} |" for k, v in results.items()]
    (out / "results.md").write_text("\n".join(md) + "\n")
    print(f"\n통과 {sum(v['pass'] for v in results.values())}/{len(results)}")
    return 0 if all(v["pass"] for v in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main(set(sys.argv[1:])))
