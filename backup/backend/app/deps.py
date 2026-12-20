from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from .db import get_db
from .models import Match
from .security import read_token

bearer = HTTPBearer(auto_error=False)


def claims(creds: HTTPAuthorizationCredentials | None = Depends(bearer)) -> dict:
    if not creds:
        raise HTTPException(401, "Falta iniciar sesión")
    return read_token(creds.credentials)


def require_admin(c: dict = Depends(claims)) -> dict:
    if c.get("role") != "admin":
        raise HTTPException(403, "Solo el administrador puede hacer esto")
    return c


def require_referee(c: dict = Depends(claims), db: Session = Depends(get_db)) -> Match:
    """El árbitro solo puede tocar el partido de su token."""
    if c.get("role") != "referee":
        raise HTTPException(403, "Solo el árbitro puede hacer esto")
    m = db.get(Match, c["match_id"])
    if not m:
        raise HTTPException(404, "Partido no encontrado")
    return m
