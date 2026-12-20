"""통계와 무결성 감사 (FUNC-27 ~ FUNC-31)."""
from .auth import Session, require_role
from .db import q, run_tx
from .errors import InvalidInput


def usage_by_user(conn, admin: Session):
    require_role(admin, "ADMIN")
    return q(conn, "QRY-39", admin.need_semester())


def usage_by_period(conn, admin: Session, unit: str, since, until):
    require_role(admin, "ADMIN")
    if unit not in ("day", "week"):
        raise InvalidInput("단위는 day 또는 week여야 합니다")
    return q(conn, "QRY-40", admin.need_semester(), unit, since, until)


def fairness_report(conn, admin: Session):
    require_role(admin, "ADMIN")
    return q(conn, "QRY-41", admin.need_semester())


def gpu_usage(conn, admin: Session):
    require_role(admin, "ADMIN")
    return q(conn, "QRY-42", admin.need_semester())


def audit(conn, admin: Session):
    """(잔액-원장 불일치, 작업-원장 불일치, 지갑 수, 작업 수). 한 스냅샷(REPEATABLE READ, READ ONLY)에서 실행."""
    require_role(admin, "ADMIN")
    sid = admin.need_semester()

    def tx(c):
        w = q(c, "QRY-43", sid)
        j = q(c, "QRY-44", sid)
        counts = c.execute("SELECT (SELECT count(*) FROM wallet WHERE semester_id = %s), "
                           "(SELECT count(*) FROM job WHERE semester_id = %s)", (sid, sid)).fetchone()
        return w, j, counts[0], counts[1]
    return run_tx(conn, tx, isolation="REPEATABLE READ", read_only=True)
