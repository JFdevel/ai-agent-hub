"""Пароли (scrypt), TOTP (RFC 6238), токены сессий и защита входа от перебора.

Всё на стандартной библиотеке: для панели с root-доступом к серверам меньше зависимостей —
меньше того, чему нужно доверять.
"""

import base64
import hashlib
import hmac
import secrets
import struct
import time
from collections import defaultdict, deque
from urllib.parse import quote

SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**15, 8, 1
SESSION_TTL = 7 * 86400  # абсолютный срок сессии
SESSION_IDLE = 12 * 3600  # без активности столько — выход
MIN_PASSWORD = 10


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, maxmem=2**26, dklen=32)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, digest = stored.split("$")
        if algo != "scrypt":
            return False
        actual = hashlib.scrypt(
            password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), maxmem=2**26,
            dklen=len(bytes.fromhex(digest)),
        )
        return hmac.compare_digest(actual, bytes.fromhex(digest))
    except (ValueError, TypeError):
        return False


# Хеш-заглушка: вход с несуществующим логином тратит столько же времени, сколько с настоящим
DUMMY_HASH = hash_password(secrets.token_hex(8))


def password_problem(password: str) -> str | None:
    if len(password) < MIN_PASSWORD:
        return f"пароль короче {MIN_PASSWORD} символов"
    if len(set(password)) < 5:
        return "в пароле слишком мало разных символов"
    return None


# --- TOTP ---


def new_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _totp_at(secret: str, counter: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code:06d}"


def verify_totp(secret: str, code: str, now: float | None = None, window: int = 1) -> bool:
    code = (code or "").strip().replace(" ", "")
    if not (code.isdigit() and len(code) == 6):
        return False
    counter = int((now or time.time()) // 30)
    return any(hmac.compare_digest(_totp_at(secret, counter + d), code) for d in range(-window, window + 1))


def totp_uri(secret: str, username: str, issuer: str = "hub") -> str:
    return f"otpauth://totp/{quote(issuer)}:{quote(username)}?secret={secret}&issuer={quote(issuer)}&digits=6&period=30"


# --- сессии ---


def new_session_token() -> tuple[str, str]:
    """(значение cookie, его хеш для БД)."""
    token = secrets.token_urlsafe(32)
    return token, token_hash(token)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class LoginThrottle:
    """Не больше MAX_FAILS неудачных входов с одного IP (и на один логин) за WINDOW секунд."""

    MAX_FAILS = 5
    WINDOW = 900

    def __init__(self) -> None:
        self._fails: dict[str, deque[float]] = defaultdict(deque)

    def _recent(self, key: str) -> deque[float]:
        q = self._fails[key]
        cutoff = time.monotonic() - self.WINDOW
        while q and q[0] < cutoff:
            q.popleft()
        return q

    def blocked(self, ip: str, username: str) -> float:
        """Сколько секунд ещё ждать (0 — можно)."""
        wait = 0.0
        for key in (f"ip:{ip}", f"user:{username.lower()}"):
            q = self._recent(key)
            if len(q) >= self.MAX_FAILS:
                wait = max(wait, q[0] + self.WINDOW - time.monotonic())
        return wait

    def fail(self, ip: str, username: str) -> None:
        now = time.monotonic()
        self._recent(f"ip:{ip}").append(now)
        self._recent(f"user:{username.lower()}").append(now)

    def success(self, ip: str, username: str) -> None:
        self._fails.pop(f"ip:{ip}", None)
        self._fails.pop(f"user:{username.lower()}", None)
