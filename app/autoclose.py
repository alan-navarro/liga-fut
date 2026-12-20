"""Cierre automático de partidos olvidados: un partido en juego con el reloj corriendo se finaliza al llegar
a 50:00 (el reloj queda exactamente en 50:00). Un partido en pausa no avanza, así que no se cierra.
Se revisa con cada petición a la API (como máximo cada 20 s): no hace falta un proceso aparte que mantenga
despierta la base de datos."""
import threading
import time

from .models import Match, MatchFlag, SessionLocal
from .ops import AUTO_CLOSE, elapsed

_last = 0.0
_lock = threading.Lock()


def flag(s, m):
    f = s.get(MatchFlag, m.id)
    if not f:
        f = MatchFlag(match_id=m.id, auto_closed=False, no_auto=False)
        s.add(f)
    return f


def close_due(s):
    n = 0
    for m in s.query(Match).filter(Match.status == "live", Match.clock_started_at.isnot(None)):
        if elapsed(m) < AUTO_CLOSE:
            continue
        f = flag(s, m)
        if f.no_auto:
            continue
        m.clock_acc, m.clock_started_at, m.status, m.pin = float(AUTO_CLOSE), None, "finished", None
        f.auto_closed = True
        n += 1
    if n:
        s.commit()
    return n


def maybe_run():
    global _last
    if time.time() - _last < 20 or not _lock.acquire(blocking=False):
        return
    try:
        _last = time.time()
        with SessionLocal() as s:
            close_due(s)
    except Exception:
        pass  # nunca debe tumbar una petición
    finally:
        _lock.release()
