"""인덱스 전후 실행 계획 비교 (FUNC-34, SC-19, TEST-18).

  python scripts/explain_compare.py [--index ix_job_usage] [--extra 10000]

(1) 비교용 작업 행 --extra건 추가(커밋) → VACUUM ANALYZE (Index Only Scan이 가능하도록 visibility map 갱신)
(2) 인덱스 있는 상태로 EXPLAIN ANALYZE → (3) 트랜잭션 안에서 DROP INDEX → 같은 질의 EXPLAIN ANALYZE → ROLLBACK(인덱스 복구)
(4) 비교용 행 삭제(--keep이면 남김). 끝나면 DB는 원래 상태 그대로다."""
import argparse
import sys

from psycopg import sql

from _common import connect

sys.path.insert(0, __import__("_common").ROOT.__str__() + "/src")
from gpuq.queries import SQL  # noqa: E402

QUERY = SQL["QRY-47"].replace("$1", "%(sid)s").replace("$2", "%(days)s")


def plan(conn, sid, days):
    rows = conn.execute(QUERY, {"sid": sid, "days": days}).fetchall()
    return "\n".join(r[0] for r in rows)


def explain_compare(index="ix_job_usage", extra=10000, days=7, keep=False, log=print):
    ac = connect()                                   # 자동 커밋 (VACUUM용)
    sid = ac.execute("SELECT semester_id FROM semester WHERE closed_at IS NULL ORDER BY starts_on DESC LIMIT 1").fetchone()[0]
    if extra:
        ac.execute(f"""
            INSERT INTO job (user_id, semester_id, title, command, est_minutes, status, submitted_at, worker_id,
                             started_at, finished_at, attempt_count, charged_minutes)
            SELECT w.user_id, w.semester_id, '실행 계획 비교용', 'sim:ok', 30, 'SUCCEEDED',
                   now() - make_interval(mins => g * 12) - interval '30 minutes',
                   (SELECT min(worker_id) FROM worker), now() - make_interval(mins => g * 12) - interval '20 minutes',
                   now() - make_interval(mins => g * 12), 1, 20
            FROM generate_series(1, {int(extra)}) g
            JOIN LATERAL (SELECT user_id, semester_id FROM wallet WHERE semester_id = %s
                          ORDER BY user_id OFFSET g %% 9 LIMIT 1) w ON true""", (sid,))
    ac.execute("VACUUM ANALYZE job")
    total = ac.execute("SELECT count(*) FROM job").fetchone()[0]
    recent = ac.execute("SELECT count(*) FROM job WHERE semester_id = %s AND finished_at >= now() - make_interval(days => %s)",
                        (sid, days)).fetchone()[0]
    plan(ac, sid, days)                              # 캐시 예열 (두 측정 조건을 같게)
    with_idx = plan(ac, sid, days)
    tx = connect(autocommit=False)
    try:
        tx.execute(sql.SQL("DROP INDEX {}").format(sql.Identifier(index)))
        plan(tx, sid, days)
        without_idx = plan(tx, sid, days)
    finally:
        tx.rollback()                                # 인덱스 복구
        tx.close()
    if extra and not keep:
        ac.execute("DELETE FROM job WHERE title = '실행 계획 비교용' AND command = 'sim:ok' AND est_minutes = 30 "
                   "AND NOT EXISTS (SELECT 1 FROM credit_ledger l WHERE l.job_id = job.job_id)")
        ac.execute("VACUUM ANALYZE job")
    ac.close()
    log(f"job 전체 {total:,}행 · 최근 {days}일 종료 {recent:,}행 · 비교 인덱스 {index}")
    log("\n[인덱스 없음]\n" + without_idx)
    log("\n[인덱스 있음]\n" + with_idx)
    return {"total": total, "recent": recent, "without": without_idx, "with": with_idx}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--index", default="ix_job_usage")
    ap.add_argument("--extra", type=int, default=10000)
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--keep", action="store_true", help="비교용 행을 지우지 않음")
    a = ap.parse_args()
    explain_compare(a.index, a.extra, a.days, a.keep)
