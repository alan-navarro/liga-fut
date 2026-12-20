import datetime as dt
import hmac
import os
import re
import secrets
import threading

import jwt
from fastapi import APIRouter, Depends, File, Header, HTTPException, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from . import importer, ops, stats
from .models import Card, Foul, Goal, Match, Participant, Player, SessionLocal, Team, TeamColors, TeamContact, TeamPhoto, url as DB_URL

SECRET = os.getenv("JWT_SECRET", "dev-secret-change-me")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "admin").strip()  # sin espacios/saltos de línea pegados por accidente
if not DB_URL.startswith("sqlite") and (SECRET == "dev-secret-change-me" or ADMIN_PASSWORD in ("admin", "cambia-esto")):
    raise RuntimeError("Con base de datos real define ADMIN_PASSWORD y JWT_SECRET propios")
IMPORT_LOCK = threading.Lock()  # una importación a la vez: evita duplicados si llegan dos confirmaciones simultáneas
STATUSES = {"scheduled", "live", "finished", "postponed"}


def db():
    with SessionLocal() as s:
        yield s


def require_admin(authorization: str = Header("")):
    try:
        p = jwt.decode(authorization.removeprefix("Bearer "), SECRET, algorithms=["HS256"])
    except jwt.PyJWTError:
        raise HTTPException(401, "No autorizado")
    if p.get("role") != "admin":
        raise HTTPException(403, "Sin permiso")


public = APIRouter(prefix="/api")
adm = APIRouter(prefix="/api/admin", dependencies=[Depends(require_admin)])


def or_404(obj):
    if not obj:
        raise HTTPException(404, "No encontrado")
    return obj


def mdict(m, sc, admin=False):
    d = dict(id=m.id, round=m.round, date=m.date.isoformat(), time=m.time.strftime("%H:%M"), venue=m.venue,
             home_id=m.home_id, away_id=m.away_id, status=m.status)
    if m.status in ("finished", "live") or admin:
        d["score"] = sc[m.id]
    if m.status == "live":
        d["clock"] = ops.clock_dict(m)
    if admin:
        d["pin"] = m.pin
    return d


# ---------- público (solo lectura) ----------
@public.get("/matches")
def matches(s: Session = Depends(db)):
    sid = stats.current_season(s); sc = stats.scores(s, sid)
    ms = s.query(Match).filter_by(season_id=sid).order_by(Match.round, Match.date, Match.time)
    return [mdict(m, sc) for m in ms]


@public.get("/matches/{mid}")
def match_public(mid: int, s: Session = Depends(db)):
    m = or_404(s.get(Match, mid))
    sc = stats.scores(s, m.season_id)
    d = mdict(m, sc)
    tn = {t.id: t.name for t in s.query(Team).filter(Team.id.in_([m.home_id, m.away_id]))}
    d["home"], d["away"] = tn[m.home_id], tn[m.away_id]
    d["events"] = []
    if m.status in ("finished", "live"):  # solo goles y tarjetas; sin PIN ni faltas
        pl = {p.id: p for p in s.query(Player).filter(Player.team_id.in_([m.home_id, m.away_id]))}
        ev = [dict(kind="goal", id=g.id, player=pl[g.player_id].name, team_id=pl[g.player_id].team_id, own=g.own, minute=g.minute) for g in m.goals]
        ev += [dict(kind="card", id=c.id, player=pl[c.player_id].name, team_id=pl[c.player_id].team_id, type=c.type, minute=c.minute) for c in m.cards]
        ev.sort(key=lambda e: (e["minute"] or 0, e["id"]))
        d["events"] = ev
    return d


@public.get("/standings")
def standings(s: Session = Depends(db)):
    rows = stats.standings(s, stats.current_season(s))
    col = {c.team_id: [c.primary, c.secondary] for c in s.query(TeamColors)}
    for r in rows:
        r["colors"] = col.get(r["id"])  # [predominante, vivos] o None
    return rows


@public.get("/scorers")
def scorers(s: Session = Depends(db)):
    return stats.scorers(s, stats.current_season(s))


@public.get("/cards")
def cards(s: Session = Depends(db)):
    return stats.cards(s, stats.current_season(s))


@public.get("/plantilla-jugadores.xlsx", include_in_schema=False)
def import_template():  # no contiene datos: solo encabezados
    return Response(importer.template_bytes(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="plantilla-jugadores.xlsx"'})


@public.get("/plantilla-calendario.xlsx", include_in_schema=False)
def calendar_template():
    return Response(importer.calendar_template_bytes(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="plantilla-calendario.xlsx"'})


@public.get("/teams/{tid}")
def team(tid: int, s: Session = Depends(db)):
    t = or_404(s.get(Team, tid))
    row = next(r for r in stats.standings(s, t.season_id) if r["id"] == tid)
    ph = s.query(TeamPhoto.updated).filter_by(team_id=tid).first()
    return dict(summary=row, players=stats.team_players(s, tid), photo_v=int(ph[0].timestamp()) if ph else None)


@public.get("/teams/{tid}/photo")
def team_photo(tid: int, s: Session = Depends(db)):
    p = or_404(s.get(TeamPhoto, tid))
    return Response(p.data, media_type=p.mime, headers={"Cache-Control": "public, max-age=86400", "X-Content-Type-Options": "nosniff"})


@public.post("/admin/login")
def login(body: dict):
    if not hmac.compare_digest(str(body.get("password", "")).strip().encode("utf-8"), ADMIN_PASSWORD.encode("utf-8")):
        raise HTTPException(401, "Contraseña incorrecta")
    exp = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=7)
    return {"token": jwt.encode({"role": "admin", "exp": exp}, SECRET, algorithm="HS256")}


# ---------- admin ----------
class MatchIn(BaseModel):
    round: int
    date: dt.date
    time: dt.time
    venue: str
    home_id: int
    away_id: int
    status: str | None = None


def validate(s, b, sid, mid=None):
    if b.home_id == b.away_id:
        raise HTTPException(422, "Local y visitante deben ser distintos")
    for t in (b.home_id, b.away_id):
        x = s.get(Team, t)
        if not x or x.season_id != sid:
            raise HTTPException(422, "Equipo inválido")
    mins = lambda t: t.hour * 60 + t.minute
    for x in s.query(Match).filter(Match.season_id == sid, Match.date == b.date):
        if x.id != mid and {x.home_id, x.away_id} & {b.home_id, b.away_id} and abs(mins(x.time) - mins(b.time)) < 60:
            raise HTTPException(409, f"Choque de horario con el partido #{x.id} ({x.time:%H:%M})")
    if b.status and b.status not in STATUSES:
        raise HTTPException(422, "Estado inválido")


@adm.get("/teams")
def teams(s: Session = Depends(db)):
    sid = stats.current_season(s)
    cnt = {}
    for m in s.query(Match).filter_by(season_id=sid):
        for tid in (m.home_id, m.away_id):
            c = cnt.setdefault(tid, [0, 0])
            c[0] += 1
            c[1] += m.status == "finished"
    ph = {r[0]: int(r[1].timestamp()) for r in s.query(TeamPhoto.team_id, TeamPhoto.updated)}
    ct = {c.team_id: dict(name=c.name, email=c.email, phone=c.phone) for c in s.query(TeamContact)}
    col = {c.team_id: [c.primary, c.secondary] for c in s.query(TeamColors)}
    return [dict(id=t.id, name=t.name, players=[dict(id=p.id, name=p.name) for p in t.players if not p.guest],
                 matches=cnt.get(t.id, [0, 0])[0], finished=cnt.get(t.id, [0, 0])[1], photo_v=ph.get(t.id),
                 contact=ct.get(t.id, dict(name="", email="", phone="")), colors=col.get(t.id))
            for t in s.query(Team).filter_by(season_id=sid).order_by(Team.name)]


MAX_PHOTO = 800 * 1024


def photo_mime(b: bytes):
    if b[:3] == b"\xff\xd8\xff": return "image/jpeg"
    if b[:8] == b"\x89PNG\r\n\x1a\n": return "image/png"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP": return "image/webp"
    return None


@adm.post("/teams/{tid}/photo")
async def set_photo(tid: int, file: UploadFile = File(...), s: Session = Depends(db)):
    or_404(s.get(Team, tid))
    data = await file.read(MAX_PHOTO + 1)
    if len(data) > MAX_PHOTO:
        raise HTTPException(413, "La foto pesa más de 800 KB")
    mime = photo_mime(data)
    if not mime:
        raise HTTPException(400, "Solo JPG, PNG o WebP")
    p = s.get(TeamPhoto, tid)
    if p:
        p.data, p.mime, p.updated = data, mime, dt.datetime.utcnow()
    else:
        s.add(TeamPhoto(team_id=tid, mime=mime, data=data))
    s.commit()
    return {"ok": True}


@adm.delete("/teams/{tid}/photo")
def del_photo(tid: int, s: Session = Depends(db)):
    p = s.get(TeamPhoto, tid)
    if p:
        s.delete(p); s.commit()
    return {"ok": True}


@adm.get("/fouls")
def fouls_admin(s: Session = Depends(db)):  # las faltas ya no son públicas: solo árbitro y administrador
    return stats.fouls(s, stats.current_season(s))


@adm.get("/attendance")
def attendance(s: Session = Depends(db)):
    return stats.attendance(s, stats.current_season(s))


HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


@adm.put("/teams/{tid}/colors")
def set_colors(tid: int, b: dict, s: Session = Depends(db)):
    or_404(s.get(Team, tid))
    p, q = str(b.get("primary") or ""), str(b.get("secondary") or "")
    if not (HEX.match(p) and HEX.match(q)):
        raise HTTPException(400, "Colores inválidos")
    c = s.get(TeamColors, tid) or TeamColors(team_id=tid)
    c.primary, c.secondary = p.lower(), q.lower()
    s.add(c); s.commit()
    return {"ok": True}


@adm.delete("/teams/{tid}/colors")
def del_colors(tid: int, s: Session = Depends(db)):
    c = s.get(TeamColors, tid)
    if c:
        s.delete(c); s.commit()
    return {"ok": True}


@adm.post("/teams")
def add_team(b: dict, s: Session = Depends(db)):
    t = Team(season_id=stats.current_season(s), name=str(b.get("name", "")).strip() or "Equipo")
    s.add(t); s.commit()
    return {"id": t.id}


@adm.delete("/teams/{tid}")
def del_team(tid: int, s: Session = Depends(db)):
    """Borra el equipo, su plantilla y TODOS sus partidos (futuros y finalizados, con sus eventos).
    Las posiciones y el goleo de los rivales se recalculan solos sin esos partidos."""
    t = or_404(s.get(Team, tid))
    ms = s.query(Match).filter((Match.home_id == tid) | (Match.away_id == tid)).all()
    for m in ms:
        s.delete(m)  # cascada: participantes, goles, tarjetas y faltas
    s.flush()
    s.delete(t); s.commit()  # cascada: jugadores (incluye invitados)
    return {"ok": True, "matches_deleted": len(ms)}


@adm.post("/players")
def add_player(b: dict, s: Session = Depends(db)):
    or_404(s.get(Team, b.get("team_id")))
    p = Player(team_id=b["team_id"], name=str(b.get("name", "")).strip() or "Jugador")
    s.add(p); s.commit()
    return {"id": p.id}


@adm.delete("/players/{pid}")
def del_player(pid: int, s: Session = Depends(db)):
    p = or_404(s.get(Player, pid))
    if any(s.query(M).filter_by(player_id=pid).first() for M in (Participant, Goal, Card, Foul)):
        raise HTTPException(409, "El jugador tiene partidos o eventos registrados")
    s.delete(p); s.commit()
    return {"ok": True}


@adm.get("/matches")
def admin_matches(s: Session = Depends(db)):
    sid = stats.current_season(s); sc = stats.scores(s, sid)
    ms = s.query(Match).filter_by(season_id=sid).order_by(Match.round, Match.date, Match.time)
    return [mdict(m, sc, True) for m in ms]


@adm.get("/matches/{mid}")
def match_detail(mid: int, s: Session = Depends(db)):
    m = or_404(s.get(Match, mid)); sc = stats.scores(s, m.season_id)
    pl = {p.id: p for p in s.query(Player)}; tn = {t.id: t.name for t in s.query(Team)}
    who = lambda pid: dict(player=pl[pid].name, team=tn[pl[pid].team_id])
    return {**mdict(m, sc, True),
            "participants": [{**who(x.player_id), "player_id": x.player_id, "guest": pl[x.player_id].guest} for x in m.participants],
            "goals": [{**who(g.player_id), "id": g.id, "own": g.own, "minute": g.minute} for g in m.goals],
            "cards": [{**who(c.player_id), "id": c.id, "type": c.type, "minute": c.minute} for c in m.cards],
            "fouls": [{**who(f.player_id), "id": f.id, "minute": f.minute} for f in m.fouls]}


def free_pin(s, exclude=None):
    """PIN de 4 dígitos que no use ningún otro partido."""
    taken = {p for (p,) in s.query(Match.pin).filter(Match.pin.isnot(None), Match.id != (exclude or 0))}
    free = [f"{i:04d}" for i in range(10000) if f"{i:04d}" not in taken]
    if not free:
        raise HTTPException(409, "No quedan PINs libres")
    return secrets.choice(free)


@adm.post("/matches")
def add_match(b: MatchIn, s: Session = Depends(db)):
    sid = stats.current_season(s); validate(s, b, sid)
    m = Match(season_id=sid, **b.model_dump(exclude={"status"}))
    s.add(m); s.flush()
    m.pin = free_pin(s, m.id); s.commit()
    return {"id": m.id, "pin": m.pin}


@adm.patch("/matches/{mid}")
def edit_match(mid: int, b: MatchIn, s: Session = Depends(db)):
    m = or_404(s.get(Match, mid)); validate(s, b, m.season_id, mid)
    if (m.participants or m.goals or m.cards) and (b.home_id, b.away_id) != (m.home_id, m.away_id):
        raise HTTPException(409, "No se pueden cambiar los rivales: hay participantes o eventos registrados")
    for k, v in b.model_dump(exclude={"status"}).items():
        setattr(m, k, v)
    if b.status:
        if b.status == "live" and m.status == "finished":  # el admin lo reabre: ya no se cierra solo
            from .autoclose import flag
            f = flag(s, m); f.no_auto, f.auto_closed = True, False
        m.status = b.status
    if m.status == "finished":
        m.pin = None
    elif not m.pin:
        m.pin = free_pin(s, mid)  # reabierto o sin PIN: asigna uno automáticamente
    s.commit()
    return {"ok": True}


@adm.post("/matches/dedupe")
def dedupe(s: Session = Depends(db)):
    """Quita partidos repetidos (mismo local, visitante y fecha). Conserva el que tiene más avance/eventos."""
    sid = stats.current_season(s)
    groups = {}
    for m in s.query(Match).filter_by(season_id=sid):
        groups.setdefault((m.home_id, m.away_id, m.date), []).append(m)
    rank = {"finished": 3, "live": 2, "postponed": 1, "scheduled": 0}
    removed = 0
    for g in groups.values():
        if len(g) < 2:
            continue
        g.sort(key=lambda m: (-rank[m.status], -(len(m.goals) + len(m.cards) + len(m.fouls) + len(m.participants)), m.id))
        for m in g[1:]:
            s.delete(m); removed += 1
    s.commit()
    return {"removed": removed}


@adm.delete("/matches/{mid}")
def del_match(mid: int, s: Session = Depends(db)):
    s.delete(or_404(s.get(Match, mid))); s.commit()
    return {"ok": True}


@adm.delete("/goals/{gid}")
def del_goal(gid: int, s: Session = Depends(db)):
    s.delete(or_404(s.get(Goal, gid))); s.commit()
    return {"ok": True}


@adm.delete("/fouls/{fid}")
def del_foul(fid: int, s: Session = Depends(db)):
    s.delete(or_404(s.get(Foul, fid))); s.commit()
    return {"ok": True}


@adm.get("/live")
def live(s: Session = Depends(db)):
    """Partidos en juego con marcador y reloj (solo admin; el público no ve nada en vivo)."""
    sid = stats.current_season(s); sc = stats.scores(s, sid)
    tn = {t.id: t.name for t in s.query(Team).filter_by(season_id=sid)}
    ms = s.query(Match).filter_by(season_id=sid, status="live").order_by(Match.date, Match.time)
    return [dict(id=m.id, round=m.round, venue=m.venue, home=tn[m.home_id], away=tn[m.away_id], score=sc[m.id],
                 clock=ops.clock_dict(m)) for m in ms]


@adm.post("/import")
def import_xlsx(file: UploadFile = File(...), confirm: bool = False, s: Session = Depends(db)):
    """Sin confirm: vista previa. Con confirm=true: agrega equipos y jugadores nuevos."""
    rows, errors = importer.parse(file.file.read(importer.MAX_BYTES + 1))
    with IMPORT_LOCK:  # el plan se calcula ya dentro del candado, con los datos más recientes
        sid = stats.current_season(s)
        teams, dup = importer.plan(s, sid, rows)
        out = importer.summary(teams, dup, errors)
        if confirm:
            if errors:
                raise HTTPException(422, "Corrige los errores del archivo antes de importar")
            if not teams:
                raise HTTPException(422, "El archivo no tiene filas con equipo y jugador")
            importer.apply(s, sid, teams)
            out["applied"] = True
        return out


@adm.post("/import-calendar")
def import_calendar(file: UploadFile = File(...), confirm: bool = False, s: Session = Depends(db)):
    """Sin confirm: vista previa. Con confirm=true: agrega los partidos nuevos con su PIN."""
    rows, perr = importer.parse_calendar(file.file.read(importer.MAX_BYTES + 1))
    with IMPORT_LOCK:
        sid = stats.current_season(s)
        new, existing, errs = importer.plan_calendar(s, sid, rows)
        out = importer.calendar_summary(new, existing, perr, errs)
        if confirm:
            if out["errors_total"]:
                raise HTTPException(422, "Corrige los errores del archivo antes de importar")
            if not new:
                raise HTTPException(422, "No hay partidos nuevos para importar")
            importer.apply_calendar(s, sid, new, free_pin)
            out["applied"] = True
        return out


@adm.delete("/cards/{cid}")
def del_card(cid: int, s: Session = Depends(db)):
    s.delete(or_404(s.get(Card, cid))); s.commit()
    return {"ok": True}


@adm.delete("/matches/{mid}/participants/{pid}")
def del_participant(mid: int, pid: int, s: Session = Depends(db)):
    ops.remove_participant(s, or_404(s.get(Match, mid)), pid)
    return {"ok": True}


@adm.post("/matches/{mid}/pin")
def new_pin(mid: int, s: Session = Depends(db)):
    m = or_404(s.get(Match, mid)); m.pin = free_pin(s, mid); s.commit()
    return {"pin": m.pin}


@adm.post("/demo")
def demo(s: Session = Depends(db)):
    if s.query(Team).count():
        raise HTTPException(409, "Ya hay equipos")
    sid = stats.current_season(s)
    FN = ["Juan", "Carlos", "Luis", "Miguel", "Diego", "Andrés", "Pedro", "Raúl"]
    LN = ["Pérez", "López", "Soto", "Ruiz", "Mora", "Vega", "Cruz", "Ríos", "Nava", "Lara"]
    ids = []
    for n in ["Águilas FC", "Tigres", "Halcones", "Lobos", "Toros", "Cóndores"]:
        t = Team(season_id=sid, name=n); s.add(t); s.flush(); ids.append(t.id)
        for k in range(7):
            s.add(Player(team_id=t.id, name=f"{FN[(t.id * 3 + k) % 8]} {LN[(t.id * 7 + k * 3) % 10]}"))
    for r in range(5):
        for i in range(3):
            a, b = ids[i], ids[5 - i]
            h, w = (b, a) if r % 2 else (a, b)
            s.add(Match(season_id=sid, round=r + 1, date=dt.date(2026, 11, 14) + dt.timedelta(days=7 * r),
                        time=dt.time(16 + 2 * i), venue=f"Cancha {i + 1}", home_id=h, away_id=w))
        ids.insert(1, ids.pop())
    s.flush()
    for m in s.query(Match):
        m.pin = free_pin(s, m.id); s.flush()
    s.commit()
    return {"ok": True}
