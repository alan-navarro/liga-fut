"""API del árbitro: un token por partido (PIN). Solo escribe en ese partido."""
import datetime as dt
import hmac
import time

import jwt
import threading

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Request
from sqlalchemy.orm import Session

from . import ops, stats
from .api import SECRET, db, free_pin
from .models import Card, Foul, Goal, Match, Participant, Player, Team
from .autoclose import flag
from .ops import AUTO_CLOSE, PERIOD, clock_dict, elapsed, now, stop

ref = APIRouter(prefix="/api/ref")
MAX_FAILS, LOCK_SECS = 5, 300
_fails: dict[str, list] = {}  # ip -> [fallos, bloqueado_hasta]  (en memoria; basta con 1 instancia)


def ref_match(authorization: str = Header(""), s: Session = Depends(db)) -> Match:
    try:
        p = jwt.decode(authorization.removeprefix("Bearer "), SECRET, algorithms=["HS256"])
    except jwt.PyJWTError:
        raise HTTPException(401, "Sesión vencida")
    if p.get("role") != "referee":
        raise HTTPException(403, "Sin permiso")
    m = s.get(Match, p["match_id"])
    if not m:
        raise HTTPException(401, "Partido no existe")
    return m


_SEEN: dict = {}  # (partido, cid) ya procesados: si el teléfono reenvía tras un corte, no se duplica el evento
_SEEN_LOCK = threading.Lock()


def dup(m, body):
    """True si este envío (cid) ya se aplicó. Se llama una sola vez por petición, justo antes de escribir."""
    cid = str((body or {}).get("cid") or "")[:40]
    if not cid:
        return False
    with _SEEN_LOCK:
        if (m.id, cid) in _SEEN:
            return True
        if len(_SEEN) > 5000:
            _SEEN.clear()
        _SEEN[(m.id, cid)] = 1
    return False


def when_of(body):
    """Momento real de una acción hecha sin conexión (epoch en segundos); si es raro, se usa 'ahora'."""
    try:
        t = dt.datetime.fromtimestamp(float((body or {}).get("ts")), dt.timezone.utc).replace(tzinfo=None)
    except (TypeError, ValueError, OverflowError, OSError):
        return None
    n = now()
    return t if n - dt.timedelta(hours=12) <= t <= n else None


def need(m, *ok):
    if m.status not in ok:
        raise HTTPException(409, "El partido ya terminó" if m.status == "finished" else "Acción no disponible en este estado")


def state(s, m):
    s.expire_all()  # evita datos viejos en la sesión
    sc = stats.scores(s, m.season_id)[m.id]
    pl = {p.id: p for p in s.query(Player).filter(Player.team_id.in_([m.home_id, m.away_id]))}
    tn = {t.id: t.name for t in s.query(Team).filter(Team.id.in_([m.home_id, m.away_id]))}
    pids = {x.player_id for x in m.participants}
    teams = []
    for tid in (m.home_id, m.away_id):
        ps = sorted((p for p in pl.values() if p.team_id == tid and (not p.guest or p.id in pids)), key=lambda p: (p.guest, p.name))
        teams.append(dict(id=tid, name=tn[tid], players=[dict(id=p.id, name=p.name, guest=p.guest) for p in ps]))
    ev = [dict(kind="goal", id=g.id, player_id=g.player_id, player=pl[g.player_id].name, team=tn[pl[g.player_id].team_id], own=g.own, minute=g.minute) for g in m.goals]
    ev += [dict(kind="card", id=c.id, player_id=c.player_id, player=pl[c.player_id].name, team=tn[pl[c.player_id].team_id], type=c.type, minute=c.minute) for c in m.cards]
    ev += [dict(kind="foul", id=f.id, player_id=f.player_id, player=pl[f.player_id].name, team=tn[pl[f.player_id].team_id], minute=f.minute) for f in m.fouls]
    for e in ev:
        e["team_id"] = pl[e["player_id"]].team_id
    ev.sort(key=lambda e: (e["minute"] or 0, {"goal": 0, "card": 1, "foul": 2}[e["kind"]], e["id"]))
    return dict(id=m.id, round=m.round, date=m.date.isoformat(), time=m.time.strftime("%H:%M"), venue=m.venue, status=m.status,
                score=sc, teams=teams, participants=sorted(pids), events=ev,
                clock=clock_dict(m), auto_closed=bool(m.flag and m.flag.auto_closed),
                auto_limit=None if (m.flag and m.flag.no_auto) else AUTO_CLOSE)


@ref.post("/login")
def login(body: dict, request: Request, s: Session = Depends(db)):
    ip = request.client.host if request.client else "?"
    f = _fails.get(ip, [0, 0.0])
    if f[1] > time.time():
        raise HTTPException(429, "Demasiados intentos. Espera unos minutos.")
    pin = str(body.get("pin", "")).strip()
    m = s.query(Match).filter(Match.pin == pin).first() if pin else None  # el PIN es único por partido
    if not m:
        f[0] += 1
        _fails[ip] = [0, time.time() + LOCK_SECS] if f[0] >= MAX_FAILS else f
        raise HTTPException(401, "PIN incorrecto")
    _fails.pop(ip, None)
    exp = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=12)
    return {"token": jwt.encode({"role": "referee", "match_id": m.id, "exp": exp}, SECRET, algorithm="HS256")}


@ref.get("/match")
def get_match(m: Match = Depends(ref_match), s: Session = Depends(db)):
    return state(s, m)


@ref.post("/clock/{action}")
def clock(action: str, body: dict | None = Body(None), m: Match = Depends(ref_match), s: Session = Depends(db)):
    at = when_of(body)
    if action == "start":
        need(m, "scheduled"); m.status = "live"; m.clock_acc = 0.0; m.clock_started_at = at or now()
    elif action == "pause":
        need(m, "live"); stop(m, at)
    elif action == "resume":
        need(m, "live")
        if m.clock_started_at is None:
            m.clock_started_at = at or now()
    elif action == "reopen":  # el árbitro cerró por error: vuelve a "en juego" en pausa, con el reloj donde quedó
        need(m, "finished"); m.status = "live"; m.clock_started_at = None; m.pin = free_pin(s, m.id)
        f = flag(s, m); f.no_auto, f.auto_closed = True, False
    elif action == "finish":
        need(m, "live"); stop(m, at); m.status = "finished"; m.pin = None  # libera el PIN
    else:
        raise HTTPException(404, "Acción desconocida")
    s.commit()
    return state(s, m)


def player_of(s, m, pid):
    if not isinstance(pid, int) or isinstance(pid, bool):
        raise HTTPException(422, "Jugador inválido")
    p = s.get(Player, pid)
    if not p or p.team_id not in (m.home_id, m.away_id):
        raise HTTPException(404, "Jugador no pertenece a este partido")
    return p


def mark(s, m, pid):
    if not s.get(Participant, (m.id, pid)):
        s.add(Participant(match_id=m.id, player_id=pid))


def minute(m, body=None):
    v = (body or {}).get("minute")
    if isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 300:  # minuto marcado en el teléfono (sin conexión)
        return v
    return int(elapsed(m) // 60) + 1


@ref.post("/roster/{tid}")
def add_roster(tid: int, m: Match = Depends(ref_match), s: Session = Depends(db)):
    """Marca como participante a toda la plantilla (sin invitados) de uno de los dos equipos."""
    need(m, "scheduled", "live")
    if tid not in (m.home_id, m.away_id):
        raise HTTPException(404, "Ese equipo no juega este partido")
    for p in s.query(Player).filter_by(team_id=tid, guest=False):
        mark(s, m, p.id)
    s.commit()
    return state(s, m)


@ref.post("/participants/{pid}")
def add_participant(pid: int, m: Match = Depends(ref_match), s: Session = Depends(db)):
    need(m, "scheduled", "live"); player_of(s, m, pid); mark(s, m, pid); s.commit()
    return state(s, m)


@ref.delete("/participants/{pid}")
def del_participant(pid: int, m: Match = Depends(ref_match), s: Session = Depends(db)):
    need(m, "scheduled", "live"); ops.remove_participant(s, m, pid)
    return state(s, m)


@ref.post("/guests")
def guest(body: dict, m: Match = Depends(ref_match), s: Session = Depends(db)):
    need(m, "scheduled", "live"); ops.add_guest(s, m, body.get("team_id"))
    return state(s, m)


@ref.post("/goals")
def add_goal(body: dict, m: Match = Depends(ref_match), s: Session = Depends(db)):
    need(m, "live"); p = player_of(s, m, body.get("player_id"))
    if dup(m, body):
        return state(s, m)
    mark(s, m, p.id)
    s.add(Goal(match_id=m.id, player_id=p.id, own=bool(body.get("own")), minute=minute(m, body))); s.commit()
    return state(s, m)


@ref.post("/cards")
def add_card(body: dict, m: Match = Depends(ref_match), s: Session = Depends(db)):
    need(m, "live"); p = player_of(s, m, body.get("player_id"))
    if body.get("type") not in ("yellow", "red"):
        raise HTTPException(422, "Tipo de tarjeta inválido")
    if dup(m, body):
        return state(s, m)
    mark(s, m, p.id)
    s.add(Card(match_id=m.id, player_id=p.id, type=body["type"], minute=minute(m, body))); s.commit()
    return state(s, m)


@ref.post("/fouls")
def add_foul(body: dict, m: Match = Depends(ref_match), s: Session = Depends(db)):
    need(m, "live"); p = player_of(s, m, body.get("player_id"))
    if dup(m, body):
        return state(s, m)
    mark(s, m, p.id)
    s.add(Foul(match_id=m.id, player_id=p.id, minute=minute(m, body))); s.commit()
    return state(s, m)


@ref.delete("/fouls/{fid}")
def del_foul(fid: int, m: Match = Depends(ref_match), s: Session = Depends(db)):
    need(m, "live"); f = s.get(Foul, fid)
    if not f or f.match_id != m.id:
        raise HTTPException(404, "No encontrado")
    s.delete(f); s.commit()
    return state(s, m)


@ref.delete("/goals/{gid}")
def del_goal(gid: int, m: Match = Depends(ref_match), s: Session = Depends(db)):
    need(m, "live"); g = s.get(Goal, gid)
    if not g or g.match_id != m.id:
        raise HTTPException(404, "No encontrado")
    s.delete(g); s.commit()
    return state(s, m)


@ref.delete("/cards/{cid}")
def del_card(cid: int, m: Match = Depends(ref_match), s: Session = Depends(db)):
    need(m, "live"); c = s.get(Card, cid)
    if not c or c.match_id != m.id:
        raise HTTPException(404, "No encontrado")
    s.delete(c); s.commit()
    return state(s, m)
