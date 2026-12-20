"""잔액·원장 조회 (FUNC-10, FUNC-11)."""
from .auth import Session
from .db import q, q1
from .errors import NotFound


def get_wallet(conn, s: Session):
    """(잔액, 학기 코드, 학기 지급액, 예치 중)"""
    r = q1(conn, "QRY-13", s.user_id, s.need_semester())
    if r is None:
        raise NotFound("이번 학기 지갑이 없습니다 (관리자에게 지급을 요청하세요)")
    return r


def list_ledger(conn, s: Session, page: int = 1, size: int = 20):
    return q(conn, "QRY-14", s.user_id, s.need_semester(), size, (page - 1) * size)
