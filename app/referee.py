"""API del árbitro: un token por partido (PIN). Solo escribe en ese partido."""
import datetime as dt
import hmac
import time

import jwt
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy.orm import Session

from . import ops, stats
from .api import SECRET, db
from .models import Card, Goal, Match, Participant, Player, Team

ref = APIRouter(prefix="/api/ref")
PERIOD = 20 * 60          # un solo tiempo de 20 min; después cuenta tiempo extra
MAX_FAILS, LOCK_SECS = 5, 300
_fails: dict[str, list] = {}  # ip -> [fallos, bloqueado_hasta]  (en memoria; basta con 1 instancia)


def now():
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def elapsed(m):
    e = m.clock_acc
    if m.clock_started_at:
        e += (now() - m.clock_started_at).total_seconds()
    return e


def stop(m):
    if m.clock_started_at:
        m.clock_acc = elapsed(m)
        m.clock_started_at = None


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
    ev.sort(key=lambda e: (e["minute"] or 0, e["kind"] != "goal", e["id"]))
    return dict(id=m.id, round=m.round, date=m.date.isoformat(), time=m.time.strftime("%H:%M"), venue=m.venue, status=m.status,
                score=sc, teams=teams, participants=sorted(pids), events=ev,
                clock=dict(elapsed=elapsed(m), running=m.clock_started_at is not None, period=PERIOD))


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
def clock(action: str, m: Match = Depends(ref_match), s: Session = Depends(db)):
    if action == "start":
        need(m, "scheduled"); m.status = "live"; m.clock_acc = 0.0; m.clock_started_at = now()
    elif action == "pause":
        need(m, "live"); stop(m)
    elif action == "resume":
        need(m, "live")
        if m.clock_started_at is None:
            m.clock_started_at = now()
    elif action == "finish":
        need(m, "live"); stop(m); m.status = "finished"; m.pin = None  # libera el PIN
    else:
        raise HTTPException(404, "Acción desconocida")
    s.commit()
    return state(s, m)


def player_of(s, m, pid):
    p = s.get(Player, pid)
    if not p or p.team_id not in (m.home_id, m.away_id):
        raise HTTPException(404, "Jugador no pertenece a este partido")
    return p


def mark(s, m, pid):
    if not s.get(Participant, (m.id, pid)):
        s.add(Participant(match_id=m.id, player_id=pid))


def minute(m):
    return int(elapsed(m) // 60) + 1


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
    need(m, "live"); p = player_of(s, m, body.get("player_id")); mark(s, m, p.id)
    s.add(Goal(match_id=m.id, player_id=p.id, own=bool(body.get("own")), minute=minute(m))); s.commit()
    return state(s, m)


@ref.post("/cards")
def add_card(body: dict, m: Match = Depends(ref_match), s: Session = Depends(db)):
    need(m, "live"); p = player_of(s, m, body.get("player_id"))
    if body.get("type") not in ("yellow", "red"):
        raise HTTPException(422, "Tipo de tarjeta inválido")
    mark(s, m, p.id)
    s.add(Card(match_id=m.id, player_id=p.id, type=body["type"], minute=minute(m))); s.commit()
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
