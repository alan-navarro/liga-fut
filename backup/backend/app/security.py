import hashlib
import hmac
import secrets
import time
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import HTTPException

from .config import settings

ALG = "HS256"


def make_token(role: str, match_id: int | None = None) -> str:
    exp = datetime.now(timezone.utc) + timedelta(hours=settings.token_hours)
    payload = {"role": role, "exp": exp}
    if match_id is not None:
        payload["match_id"] = match_id
    return jwt.encode(payload, settings.secret_key, ALG)


def read_token(token: str) -> dict:
    try:
        return jwt.decode(token, settings.secret_key, algorithms=[ALG])
    except jwt.PyJWTError:
        raise HTTPException(401, "Sesión inválida o vencida")


def new_pin() -> str:
    return f"{secrets.randbelow(10**6):06d}"


def pin_hash(match_id: int, pin: str) -> str:
    return hmac.new(settings.secret_key.encode(), f"{match_id}:{pin}".encode(), hashlib.sha256).hexdigest()


_fails: dict[int, list[float]] = {}


def pin_locked(match_id: int) -> bool:
    now = time.time()
    recent = [t for t in _fails.get(match_id, []) if now - t < 900]
    _fails[match_id] = recent
    return len(recent) >= 8


def pin_failed(match_id: int) -> None:
    _fails.setdefault(match_id, []).append(time.time())
