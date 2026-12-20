"""로그인과 권한 (FUNC-01 ~ FUNC-03)."""
import hashlib
import hmac
import os
from dataclasses import dataclass

from .db import q1
from .errors import AuthError, PermissionDenied, NoSemester

N, R, P = 16384, 8, 1


@dataclass(frozen=True)
class Session:
    user_id: int
    login_name: str
    role: str
    semester_id: int | None

    def need_semester(self) -> int:
        if self.semester_id is None:
            raise NoSemester("진행 중인 학기가 없습니다 (학기 기간이 아니거나 이미 마감됨)")
        return self.semester_id


def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=N, r=R, p=P, dklen=32)
    return f"scrypt${N}${R}${P}${salt.hex()}${h.hex()}"


def verify_password(pw: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, h = stored.split("$")
        if algo != "scrypt":
            return False
        calc = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), dklen=len(h) // 2)
        return hmac.compare_digest(calc.hex(), h)   # 상수 시간 비교
    except (ValueError, TypeError):
        return False


def login(conn, login_name: str, password: str) -> Session:
    row = q1(conn, "QRY-01", login_name)
    # 없는 사용자와 비밀번호 불일치를 같은 메시지로 → 계정 존재 여부를 노출하지 않음
    if row is None or not verify_password(password, row[2]):
        raise AuthError("로그인 이름 또는 비밀번호가 올바르지 않습니다")
    sem = q1(conn, "QRY-04")
    return Session(user_id=row[0], login_name=login_name, role=row[1], semester_id=sem[0] if sem else None)


def require_role(s: Session, *roles: str) -> None:
    if s.role not in roles:
        raise PermissionDenied(f"이 기능은 {'/'.join(roles)}만 사용할 수 있습니다")
