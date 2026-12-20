"""gpuq 명령줄 프로그램. 사용법: ./gpuq <명령> --as <로그인 이름> ...
비밀번호는 입력받는다. 시연 자동화를 위해 환경변수 GPUQ_PASSWORD가 있으면 그 값을 쓴다."""
import argparse
import getpass
import os
import sys
import time
import unicodedata
from datetime import datetime, timedelta, timezone

from psycopg import errors as pgerr

from . import admin as A
from . import jobs as J
from . import priority as P
from . import queue as Q
from . import stats as S
from . import wallet as W
from .auth import login
from .db import connect, init_db
from .errors import GpuqError

KST = timezone(timedelta(hours=9))


def _w(s: str) -> int:
    """터미널 표시 폭 (한글은 2칸)."""
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in s)


def _pad(s: str, n: int) -> str:
    return s + " " * (n - _w(s))


def table(rows, headers):
    rows = [["" if v is None else (v.astimezone(KST).strftime("%Y-%m-%d %H:%M") if isinstance(v, datetime) else str(v))
             for v in r] for r in rows]
    w = [max(_w(h), *(_w(r[i]) for r in rows)) if rows else _w(h) for i, h in enumerate(headers)]
    print(" " + " | ".join(_pad(h, w[i]) for i, h in enumerate(headers)))
    print("-" + "-+-".join("-" * x for x in w) + "-")
    for r in rows:
        print(" " + " | ".join(_pad(v, w[i]) for i, v in enumerate(r)))
    print(f"({len(rows)}행)")


def dt(s):
    if s is None:
        return None
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=KST)
        except ValueError:
            pass
    raise argparse.ArgumentTypeError(f"날짜 형식은 YYYY-MM-DD 또는 'YYYY-MM-DD HH:MM': {s}")


def session(conn, args):
    if not args.as_user:
        raise GpuqError("--as <로그인 이름>이 필요합니다")
    pw = os.environ.get("GPUQ_PASSWORD") or getpass.getpass("Password: ")
    return login(conn, args.as_user, pw)


def build_parser():
    p = argparse.ArgumentParser(prog="gpuq", description="연구실 공용 GPU 서버 작업 배분 시스템")
    p.add_argument("--as", dest="as_user", help="로그인 이름")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, **kw):
        sp = sub.add_parser(name, **kw)
        sp.add_argument("--as", dest="as_user", default=argparse.SUPPRESS)
        return sp

    add("init", help="sql/schema.sql + sql/seed.sql 적용 (DB를 처음 상태로)").add_argument("--no-seed", action="store_true")
    sp = add("submit", help="작업 제출")
    sp.add_argument("--title", required=True); sp.add_argument("--cmd", dest="command", default="sim:ok")
    sp.add_argument("--est", type=int, required=True, help="예상 시간(분)")
    add("cancel", help="작업 취소").add_argument("job", type=int)
    sp = add("jobs", help="내 작업 목록")
    sp.add_argument("--status"); sp.add_argument("--keyword"); sp.add_argument("--since", type=dt)
    sp.add_argument("--until", type=dt); sp.add_argument("--sort", default="submitted")
    sp.add_argument("--page", type=int, default=1); sp.add_argument("--size", type=int, default=20)
    add("job", help="작업 상태 이력").add_argument("job", type=int)
    add("queue", help="대기 순번").add_argument("job", type=int)
    add("wallet", help="잔액")
    add("ledger", help="원장").add_argument("--page", type=int, default=1)

    pr = add("priority", help="긴급 신청").add_subparsers(dest="sub", required=True)
    sp = pr.add_parser("request"); sp.add_argument("job", type=int); sp.add_argument("--reason", required=True)
    sp.add_argument("--deadline", type=dt, required=True); sp.add_argument("--as", dest="as_user", default=argparse.SUPPRESS)

    ad = add("admin", help="관리자 기능").add_subparsers(dest="sub", required=True)

    def aadd(name, **kw):
        x = ad.add_parser(name, **kw); x.add_argument("--as", dest="as_user", default=argparse.SUPPRESS); return x
    sp = aadd("priority"); sp.add_argument("action", choices=["list", "approve", "reject"]); sp.add_argument("request", type=int, nargs="?")
    sp = aadd("user"); sp.add_argument("action", choices=["add"]); sp.add_argument("login")
    sp.add_argument("--name", required=True); sp.add_argument("--role", default="STUDENT")
    sp = aadd("semester"); sp.add_argument("action", choices=["create", "grant", "close"]); sp.add_argument("code")
    sp.add_argument("--start", type=dt); sp.add_argument("--end", type=dt); sp.add_argument("--base-credit", type=int, default=6000)
    sp = aadd("credit"); sp.add_argument("action", choices=["adjust"]); sp.add_argument("login")
    sp.add_argument("--delta", type=int, required=True); sp.add_argument("--memo", default="")
    sp = aadd("policy"); sp.add_argument("action", choices=["show", "set"]); sp.add_argument("--version", type=int)
    for f in A.POLICY_FIELDS:
        sp.add_argument("--" + f.replace("_", "-"), type=int)

    sp = add("stats", help="통계(관리자)"); sp.add_argument("kind", choices=["users", "period", "fairness", "gpu"])
    sp.add_argument("--unit", default="week"); sp.add_argument("--since", type=dt); sp.add_argument("--until", type=dt)
    add("audit", help="무결성 감사(관리자)")
    wk = add("worker", help="모의 워커").add_subparsers(dest="sub", required=True)
    sp = wk.add_parser("run"); sp.add_argument("gpu"); sp.add_argument("--once", action="store_true")
    sp = add("reclaim", help="점유 만료 작업 회수"); sp.add_argument("--every", type=float)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if args.cmd == "init":
            init_db(with_seed=not args.no_seed)
            print("스키마 생성 완료" + ("" if args.no_seed else " · 초기 데이터 입력 완료"))
            return 0
        if args.cmd == "worker":
            from .worker import run_mock_worker
            run_mock_worker(args.gpu, once=args.once)
            return 0
        if args.cmd == "reclaim":
            from .reclaim import reclaim_expired_jobs
            conn = connect()
            while True:
                requeued, failed = reclaim_expired_jobs(conn)
                for j, a, m in requeued:
                    print(f"회수: 작업 {j}번 → QUEUED (시도 {a}/{m})")
                for j, r in failed:
                    print(f"회수: 작업 {j}번 → FAILED(SYSTEM) · 전액 환불 {r}")
                if not args.every:
                    if not requeued and not failed:
                        print("회수할 작업 없음")
                    return 0
                time.sleep(args.every)

        conn = connect()
        s = session(conn, args)
        c = args.cmd
        if c == "submit":
            jid, bal = J.submit_job(conn, s, args.title, args.command, args.est)
            print(f"작업 {jid}번 제출됨 · 예치 {args.est} · 남은 잔액 {bal:,}")
        elif c == "cancel":
            charged, refund = J.cancel_job(conn, s, args.job)
            print(f"작업 {args.job}번 취소됨 · 과금 {charged}분 · 반환 {refund}")
        elif c == "jobs":
            rows = J.list_my_jobs(conn, s, args.status, args.keyword, args.since, args.until, args.sort, args.page, args.size)
            table(rows, ["job_id", "title", "status", "est", "charged", "submitted", "finished", "priority"])
        elif c == "job":
            table(J.get_job_detail(conn, s, args.job), ["event", "at", "from", "to", "actor", "worker", "memo"])
        elif c == "queue":
            tier, rank, recent = Q.get_queue_position(conn, s, args.job)
            print(f"작업 {args.job}번 · 단계 {tier}({Q.TIER_NAME[tier]}) · 대기 순번 {rank} · 최근 사용량 {recent:,}분")
            print("(동시 실행 상한에 걸린 사용자의 작업은 실제 배정 때 건너뛸 수 있음)")
        elif c == "wallet":
            bal, code, base, held = W.get_wallet(conn, s)
            print(f"학기 {code} · 잔액 {bal:,} · 예치 중 {held:,} · 학기 지급 {base:,}")
        elif c == "ledger":
            table(W.list_ledger(conn, s, args.page), ["entry", "at", "type", "amount", "job", "title", "memo", "running_balance"])
        elif c == "priority":
            rid, used, limit = P.request_priority(conn, s, args.job, args.reason, args.deadline)
            print(f"긴급 신청 {rid}번 등록 · 이번 학기 사용 {used}/{limit}회")
        elif c == "admin":
            run_admin(conn, s, args)
        elif c == "stats":
            run_stats(conn, s, args)
        elif c == "audit":
            w, j, nw, nj = S.audit(conn, s)
            print(f"지갑 {nw}개 · 잔액-원장 불일치 {len(w)}건")
            if w:
                table(w, ["wallet", "user", "balance", "ledger_sum"])
            print(f"작업 {nj:,}개 · 작업-원장 불일치 {len(j)}건")
            if j:
                table(j, ["job", "status", "est", "charged", "hold", "released"])
        return 0
    except GpuqError as e:
        print(f"오류: {e}", file=sys.stderr)
        return 1
    except pgerr.OperationalError as e:
        print(f"DB 연결 오류: {str(e).splitlines()[0]}\n환경변수 GPUQ_DSN을 확인하세요 (예: export GPUQ_DSN=\"host=localhost dbname=gpuq user=gpuq\")",
              file=sys.stderr)
        return 2
    except pgerr.Error as e:
        print(f"DB 오류({e.sqlstate}): {e.diag.message_primary or e}", file=sys.stderr)
        return 2


def run_admin(conn, s, a):
    if a.sub == "priority":
        if a.action == "list":
            table(P.list_pending_requests(conn, s), ["req", "job", "user", "title", "est", "reason", "deadline", "requested"])
        else:
            if a.request is None:
                raise GpuqError("신청 번호가 필요합니다")
            P.decide_priority(conn, s, a.request, a.action == "approve")
            print(f"신청 {a.request}번 {'승인' if a.action == 'approve' else '거절'}됨")
    elif a.sub == "user":
        pw = getpass.getpass("새 사용자 초기 비밀번호: ") if sys.stdin.isatty() else os.environ.get("GPUQ_NEW_PASSWORD", "pass1234")
        uid, granted = A.create_user(conn, s, a.login, a.name, a.role, pw)
        print(f"사용자 {a.login} 등록 (user_id={uid}) · 잔여 기간 비례 지급 {granted:,}")
    elif a.sub == "semester":
        if a.action == "create":
            if not (a.start and a.end):
                raise GpuqError("--start, --end가 필요합니다")
            sid = A.create_semester(conn, s, a.code, a.start.date(), a.end.date(), a.base_credit, A.Policy())
            print(f"학기 {a.code} 생성 (semester_id={sid})")
        elif a.action == "grant":
            n, amount = A.grant_semester_credits(conn, s, a.code)
            print(f"지급 완료: {n}명 × {amount:,}" if n else "지급 완료: 0명 (이미 지급됨)")
        else:
            n, total = A.close_semester(conn, s, a.code)
            print(f"학기 {a.code} 마감 · 소멸 {n}명 · 합계 {total:,}")
    elif a.sub == "credit":
        bal = A.adjust_credit(conn, s, a.login, a.delta, a.memo)
        print(f"{a.login} 잔액 조정 {a.delta:+,} → {bal:,}")
    elif a.sub == "policy":
        sid, ver, pol = A.read_policy(conn)
        if a.action == "show":
            print(f"version {ver}")
            for f in A.POLICY_FIELDS:
                print(f"  {f} = {getattr(pol, f)}")
        else:
            for f in A.POLICY_FIELDS:
                v = getattr(a, f)
                if v is not None:
                    setattr(pol, f, v)
            new = A.update_policy(conn, s, sid, a.version if a.version is not None else ver, pol)
            print(f"설정 저장됨 · version {new}")


def run_stats(conn, s, a):
    if a.kind == "users":
        table(S.usage_by_user(conn, s), ["user", "name", "succeeded", "failed", "cancelled", "charged_min", "balance"])
    elif a.kind == "period":
        since = a.since or datetime(2026, 9, 1, tzinfo=KST)
        until = a.until or datetime.now(KST) + timedelta(days=1)
        table(S.usage_by_period(conn, s, a.unit, since, until), ["period", "jobs", "charged_min", "users"])
    elif a.kind == "fairness":
        table(S.fairness_report(conn, s), ["user", "priority", "jobs", "avg_wait_min", "max_wait_min"])
    else:
        table(S.gpu_usage(conn, s), ["gpu", "jobs", "charged_min"])


if __name__ == "__main__":
    sys.exit(main())
