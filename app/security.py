import hashlib
import hmac
import secrets
import time
from collections import defaultdict
from typing import Optional

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from passlib.context import CryptContext

from app.config import settings

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
session_serializer = URLSafeTimedSerializer(settings.SECRET_KEY, salt="session-v1")
csrf_serializer = URLSafeTimedSerializer(settings.SECRET_KEY, salt="csrf-v1")

# In-memory rate limiting / lockout trackers
_login_failures: dict[str, list[float]] = defaultdict(list)
_verify_hits_ip: dict[str, list[float]] = defaultdict(list)


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    return pwd_context.verify(plain_password, password_hash)


def create_session_token(user_id: int) -> str:
    return session_serializer.dumps({"uid": user_id})


def decode_session_token(token: str, max_age: int = 86400 * 7) -> Optional[int]:
    try:
        data = session_serializer.loads(token, max_age=max_age)
        return int(data["uid"])
    except (BadSignature, SignatureExpired, KeyError, ValueError, TypeError):
        return None


def generate_csrf_token() -> str:
    return csrf_serializer.dumps({"nonce": secrets.token_hex(16)})


def verify_csrf_token(token: str, max_age: int = 86400) -> bool:
    if not token:
        return False
    try:
        csrf_serializer.loads(token, max_age=max_age)
        return True
    except (BadSignature, SignatureExpired):
        return False


def sign_public_id(public_id: str) -> str:
    """Return 32-char hex HMAC-SHA256 signature for a document public_id."""
    mac = hmac.new(
        settings.QR_SIGNING_KEY.encode("utf-8"),
        public_id.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return mac[:32]


def verify_signature(public_id: str, signature: str) -> bool:
    if not public_id or not signature:
        return False
    expected = sign_public_id(public_id)
    return hmac.compare_digest(expected, signature.strip())


def is_login_locked(key: str) -> bool:
    now = time.time()
    window = settings.LOGIN_LOCKOUT_SECONDS
    _login_failures[key] = [t for t in _login_failures[key] if now - t < window]
    return len(_login_failures[key]) >= settings.LOGIN_MAX_ATTEMPTS


def record_login_failure(key: str) -> None:
    _login_failures[key].append(time.time())


def clear_login_failures(key: str) -> None:
    _login_failures.pop(key, None)


def check_verify_rate_limit(ip: str, limit: int = 60, window: int = 60) -> bool:
    """Return True if allowed, False if rate limit exceeded."""
    now = time.time()
    _verify_hits_ip[ip] = [t for t in _verify_hits_ip[ip] if now - t < window]
    if len(_verify_hits_ip[ip]) >= limit:
        return False
    _verify_hits_ip[ip].append(now)
    return True
