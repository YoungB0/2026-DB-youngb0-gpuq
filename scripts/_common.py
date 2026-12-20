"""시연 스크립트 공통: src/ 경로 등록, 로그인 도우미."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from gpuq.auth import login  # noqa: E402
from gpuq.db import connect  # noqa: E402

PASSWORD = os.environ.get("GPUQ_PASSWORD", "pass1234")


def sess(conn, user):
    return login(conn, user, PASSWORD)


def scalar(conn, sql, *args):
    return conn.execute(sql, args).fetchone()[0]


def balance(conn, user):
    return scalar(conn, "SELECT w.balance FROM wallet w JOIN app_user u USING (user_id) "
                        "JOIN semester s USING (semester_id) WHERE u.login_name = %s AND s.closed_at IS NULL", user)


def audit_counts(conn):
    from gpuq.stats import audit
    w, j, _, _ = audit(conn, sess(conn, "ta_kim"))
    return len(w), len(j)


def free_worker(conn, prefer=None):
    """실행 중인 작업이 없는 GPU의 워커 ID (시연 준비용)."""
    from gpuq.worker import register_worker
    labels = [r[0] for r in conn.execute(
        "SELECT g.label FROM gpu g LEFT JOIN worker w ON w.gpu_id = g.gpu_id "
        "WHERE g.is_active AND NOT EXISTS (SELECT 1 FROM job j WHERE j.worker_id = w.worker_id AND j.status = 'RUNNING') "
        "ORDER BY g.gpu_id").fetchall()]
    if not labels:
        raise SystemExit("모든 GPU가 사용 중입니다. ./gpuq init 으로 초기화하거나 실행 중인 작업을 정리하세요.")
    label = prefer if prefer in labels else labels[0]
    return register_worker(conn, label), label
