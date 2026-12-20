"""DB 연결, 질의 실행, 트랜잭션 실행기 (FUNC-32 run_tx, FUNC-33 init_db)."""
import os
import random
import re
import time
from pathlib import Path

import psycopg
from psycopg import errors as pgerr

from .queries import SQL

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_DSN = "dbname=gpuq"


def dsn() -> str:
    return os.environ.get("GPUQ_DSN", DEFAULT_DSN)


def connect(autocommit: bool = True) -> psycopg.Connection:
    """접속 정보는 환경변수 GPUQ_DSN에서 읽는다 (비밀번호는 PGPASSWORD 또는 ~/.pgpass)."""
    d = dsn()
    kw = {} if "options" in d else {"options": "-c TimeZone=Asia/Seoul"}   # 일·주 집계를 한국 시간 기준으로
    return psycopg.connect(d, autocommit=autocommit, **kw)


# 명세의 $n 표기를 psycopg 이름 있는 매개변수(%(pN)s)로 바꾼다. 서버측 바인딩이므로 값은 SQL에 섞이지 않는다.
_PSYCOPG = {k: re.sub(r"\$(\d+)", r"%(p\1)s", v.replace("%", "%%")) for k, v in SQL.items()}


def q(conn, qid: str, *args):
    """명세의 질의 ID로 SQL을 실행한다. 결과 행이 있으면 list[tuple], 없으면 영향받은 행 수."""
    params = {f"p{i}": a for i, a in enumerate(args, 1)}
    cur = conn.execute(_PSYCOPG[qid], params)
    if cur.description is None:
        return cur.rowcount
    return cur.fetchall()


def q1(conn, qid: str, *args):
    """결과 첫 행 또는 None."""
    rows = q(conn, qid, *args)
    return rows[0] if rows else None


RETRYABLE = (pgerr.DeadlockDetected, pgerr.SerializationFailure)


def run_tx(conn, fn, retries: int = 3, isolation: str | None = None, read_only: bool = False):
    """BEGIN → fn(conn) → COMMIT. 예외면 ROLLBACK.
    교착(40P01)·직렬화 실패(40001)는 잠깐 기다린 뒤 다시 시도한다 (FUNC-32)."""
    attempt = 0
    while True:
        try:
            with conn.transaction():
                if isolation or read_only:
                    mode = f"ISOLATION LEVEL {isolation}" if isolation else ""
                    conn.execute(f"SET TRANSACTION {mode} {'READ ONLY' if read_only else ''}")
                return fn(conn)
        except RETRYABLE:
            attempt += 1
            if attempt > retries:
                raise
            time.sleep(0.05 * attempt + random.random() * 0.05)


def init_db(with_seed: bool = True) -> None:
    """sql/schema.sql, sql/seed.sql 적용 (FUNC-33). 두 스크립트 모두 BEGIN/COMMIT으로 감싸져 있다."""
    with connect() as conn:
        conn.execute((ROOT / "sql" / "schema.sql").read_text(encoding="utf-8"))
        if with_seed:
            conn.execute((ROOT / "sql" / "seed.sql").read_text(encoding="utf-8"))
