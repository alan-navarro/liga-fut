"""Lógica de negocio. Posiciones, goleo y PJ se calculan siempre desde partidos y eventos."""
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.orm import Session

from .models import Card, Goal, Match, MatchParticipant, Player, Roster, Season, Team


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def active_season(db: Session) -> Season:
    s = db.scalar(select(Season).where(Season.is_active))
    if not s:
        s = Season(name="Temporada", is_active=True)
        db.add(s)
        db.commit()
    return s


# ---------- reloj ----------
def elapsed_ms(m: Match) -> int:
    run = int((utcnow() - m.clock_started_at).total_seconds() * 1000) if m.clock_started_at else 0
    return m.clock_acc_ms + run


def _need(m: Match, *ok: str) -> None:
    if m.status not in ok:
        raise HTTPException(409, f"No disponible con el partido en estado «{m.status}»")


def has_both_teams(db: Session, m: Match) -> bool:
    teams = set(db.scalars(select(MatchParticipant.team_id).where(MatchParticipant.match_id == m.id)))
    return {m.home_team_id, m.away_team_id} <= teams


def clock_start(db: Session, m: Match) -> None:
    _need(m, "scheduled")
    if not has_both_teams(db, m):
        raise HTTPException(422, "Registra al menos un participante por equipo antes de iniciar")
    m.status, m.clock_acc_ms, m.clock_started_at = "live", 0, utcnow()
    db.commit()


def clock_pause(db: Session, m: Match) -> None:
    _need(m, "live")
    if m.clock_started_at:
        m.clock_acc_ms, m.clock_started_at = elapsed_ms(m), None
        db.commit()


def clock_resume(db: Session, m: Match) -> None:
    _need(m, "live")
    if not m.clock_started_at:
        m.clock_started_at = utcnow()
        db.commit()


def finish(db: Session, m: Match) -> None:
    _need(m, "live")
    m.clock_acc_ms, m.clock_started_at, m.status = elapsed_ms(m), None, "finished"
    db.commit()


def reset_clock(m: Match) -> None:
    m.clock_acc_ms, m.clock_started_at = 0, None


# ---------- eventos del partido ----------
def set_participants(db: Session, m: Match, player_ids: list[int]) -> None:
    _need(m, "scheduled", "live")
    ids = set(player_ids)
    roster = {
        r.player_id: r.team_id
        for r in db.scalars(select(Roster).where(
            Roster.season_id == m.season_id, Roster.team_id.in_([m.home_team_id, m.away_team_id])))
    }
    if ids - set(roster):
        raise HTTPException(422, "Hay jugadores que no pertenecen a los equipos del partido")
    db.execute(delete(MatchParticipant).where(MatchParticipant.match_id == m.id))
    db.add_all([MatchParticipant(match_id=m.id, player_id=i, team_id=roster[i]) for i in ids])
    gone = ~Goal.player_id.in_(list(ids))
    db.execute(delete(Goal).where(Goal.match_id == m.id, gone))
    db.execute(delete(Card).where(Card.match_id == m.id, ~Card.player_id.in_(list(ids))))
    db.commit()


def _participant(db: Session, m: Match, player_id: int) -> MatchParticipant:
    p = db.get(MatchParticipant, (m.id, player_id))
    if not p:
        raise HTTPException(422, "El jugador no está en la hoja de participantes")
    return p


def add_goal(db: Session, m: Match, player_id: int, own_goal: bool) -> None:
    _need(m, "live")
    _participant(db, m, player_id)
    db.add(Goal(match_id=m.id, player_id=player_id, own_goal=own_goal, minute=elapsed_ms(m) // 60000 + 1))
    db.commit()


def add_card(db: Session, m: Match, player_id: int, kind: str) -> None:
    _need(m, "live")
    _participant(db, m, player_id)
    db.add(Card(match_id=m.id, player_id=player_id, type=kind, minute=elapsed_ms(m) // 60000 + 1))
    db.commit()


def remove_event(db: Session, m: Match, model, event_id: int) -> None:
    _need(m, "live")
    e = db.get(model, event_id)
    if not e or e.match_id != m.id:
        raise HTTPException(404, "Evento no encontrado")
    db.delete(e)
    db.commit()


def delete_match(db: Session, m: Match) -> None:
    _need(m, "scheduled", "postponed")
    if db.scalar(select(MatchParticipant.player_id).where(MatchParticipant.match_id == m.id).limit(1)):
        raise HTTPException(409, "El partido ya tiene participantes registrados")
    db.delete(m)
    db.commit()


# ---------- calendario ----------
def find_clash(db: Session, season_id: int, match_id: int, starts_at: datetime, teams: list[int]):
    return db.scalar(select(Match).where(
        Match.season_id == season_id, Match.id != match_id, Match.status != "postponed",
        Match.starts_at > starts_at - timedelta(minutes=60),
        Match.starts_at < starts_at + timedelta(minutes=60),
        or_(Match.home_team_id.in_(teams), Match.away_team_id.in_(teams))))


def validate_schedule(db: Session, m_id: int, season_id: int, starts_at: datetime, home: int, away: int) -> None:
    if home == away:
        raise HTTPException(422, "Local y visitante deben ser distintos")
    if db.get(Team, home) is None or db.get(Team, away) is None:
        raise HTTPException(422, "Equipo inexistente")
    c = find_clash(db, season_id, m_id, starts_at, [home, away])
    if c:
        raise HTTPException(409, f"Choque de horario con el partido #{c.id} ({c.starts_at:%d/%m %H:%M})")


# ---------- serialización ----------
def team_names(db: Session) -> dict[int, str]:
    return {t.id: t.name for t in db.scalars(select(Team))}


def score_map(db: Session, matches: list[Match]) -> dict[int, list[int]]:
    res = {m.id: [0, 0] for m in matches}
    if not matches:
        return res
    by = {m.id: m for m in matches}
    rows = db.execute(
        select(Goal.match_id, Goal.own_goal, MatchParticipant.team_id)
        .join(MatchParticipant, and_(MatchParticipant.match_id == Goal.match_id,
                                     MatchParticipant.player_id == Goal.player_id))
        .where(Goal.match_id.in_(list(by)))).all()
    for mid, own, tid in rows:
        m = by[mid]
        credited = (m.away_team_id if tid == m.home_team_id else m.home_team_id) if own else tid
        res[mid][0 if credited == m.home_team_id else 1] += 1
    return res


def match_row(m: Match, names: dict[int, str], sc: list[int], public: bool = False) -> dict:
    status = m.status
    if public and status == "live":
        status = "scheduled"  # el público ve el partido solo al terminar
    show = status in ("finished",) or (not public and m.status in ("live", "finished"))
    return {
        "id": m.id, "round": m.round, "starts_at": m.starts_at.isoformat(timespec="minutes"),
        "venue": m.venue, "status": status,
        "home": {"id": m.home_team_id, "name": names.get(m.home_team_id)},
        "away": {"id": m.away_team_id, "name": names.get(m.away_team_id)},
        "score": {"home": sc[0], "away": sc[1]} if show else None,
    }


def match_list(db: Session, rnd: int | None, public: bool) -> list[dict]:
    s = active_season(db)
    q = select(Match).where(Match.season_id == s.id).order_by(Match.round, Match.starts_at)
    if rnd is not None:
        q = q.where(Match.round == rnd)
    ms = db.scalars(q).all()
    names, sc = team_names(db), score_map(db, ms)
    return [match_row(m, names, sc[m.id], public) for m in ms]


def match_detail(db: Session, m: Match) -> dict:
    out = match_row(m, team_names(db), score_map(db, [m])[m.id])
    parts = db.execute(
        select(MatchParticipant.player_id, MatchParticipant.team_id, Player.name)
        .join(Player, Player.id == MatchParticipant.player_id)
        .where(MatchParticipant.match_id == m.id).order_by(Player.name)).all()
    pname = {p[0]: p[2] for p in parts}
    pteam = {p[0]: p[1] for p in parts}
    goals = [{"id": g.id, "player_id": g.player_id, "player": pname.get(g.player_id),
              "team_id": pteam.get(g.player_id), "own_goal": g.own_goal, "minute": g.minute}
             for g in db.scalars(select(Goal).where(Goal.match_id == m.id).order_by(Goal.id))]
    cards = [{"id": c.id, "player_id": c.player_id, "player": pname.get(c.player_id),
              "team_id": pteam.get(c.player_id), "type": c.type, "minute": c.minute}
             for c in db.scalars(select(Card).where(Card.match_id == m.id).order_by(Card.id))]
    out.update(
        participants=[{"player_id": p[0], "team_id": p[1], "name": p[2]} for p in parts],
        goals=goals, cards=cards, has_pin=bool(m.pin_hash),
        locked=bool(parts or goals or cards),
        clock={"elapsed_ms": elapsed_ms(m), "running": m.clock_started_at is not None})
    return out


def roster_of(db: Session, m: Match) -> list[dict]:
    rows = db.execute(
        select(Player.id, Player.name, Roster.team_id).join(Roster, Roster.player_id == Player.id)
        .where(Roster.season_id == m.season_id, Roster.team_id.in_([m.home_team_id, m.away_team_id]))
        .order_by(Player.name)).all()
    return [{"player_id": r[0], "name": r[1], "team_id": r[2]} for r in rows]


# ---------- estadísticas derivadas ----------
def standings(db: Session) -> list[dict]:
    s = active_season(db)
    rows = {tid: dict(team_id=tid, team=n, pj=0, pg=0, pe=0, pp=0, gf=0, gc=0) for tid, n in team_names(db).items()}
    ms = db.scalars(select(Match).where(Match.season_id == s.id, Match.status == "finished")).all()
    for m in ms:
        h, a = score_map(db, [m])[m.id]
        H, A = rows[m.home_team_id], rows[m.away_team_id]
        H["pj"] += 1; A["pj"] += 1
        H["gf"] += h; H["gc"] += a; A["gf"] += a; A["gc"] += h
        if h > a: H["pg"] += 1; A["pp"] += 1
        elif h < a: A["pg"] += 1; H["pp"] += 1
        else: H["pe"] += 1; A["pe"] += 1
    out = list(rows.values())
    for r in out:
        r["dg"], r["pts"] = r["gf"] - r["gc"], r["pg"] * 3 + r["pe"]
    out.sort(key=lambda r: (-r["pts"], -r["dg"], -r["gf"], r["team"]))
    for i, r in enumerate(out, 1):
        r["pos"] = i
    return out


def scorers(db: Session) -> list[dict]:
    s = active_season(db)
    n = func.count(Goal.id)
    rows = db.execute(
        select(Player.id, Player.name, Team.id, Team.name, n)
        .select_from(Goal).join(Match, Match.id == Goal.match_id)
        .join(Player, Player.id == Goal.player_id)
        .join(Roster, and_(Roster.player_id == Player.id, Roster.season_id == s.id))
        .join(Team, Team.id == Roster.team_id)
        .where(Match.status == "finished", Goal.own_goal.is_(False), Match.season_id == s.id)
        .group_by(Player.id, Player.name, Team.id, Team.name).order_by(n.desc(), Player.name)).all()
    return [{"pos": i, "player_id": r[0], "player": r[1], "team_id": r[2], "team": r[3], "goals": r[4]}
            for i, r in enumerate(rows, 1)]


def team_stats(db: Session, team_id: int) -> dict:
    row = next((r for r in standings(db) if r["team_id"] == team_id), None)
    if not row:
        raise HTTPException(404, "Equipo no encontrado")
    s = active_season(db)
    players = db.execute(select(Player.id, Player.name).join(Roster, Roster.player_id == Player.id)
                         .where(Roster.season_id == s.id, Roster.team_id == team_id).order_by(Player.name)).all()
    fin = Match.status == "finished"
    pj = dict(db.execute(select(MatchParticipant.player_id, func.count())
                         .join(Match, Match.id == MatchParticipant.match_id)
                         .where(fin, MatchParticipant.team_id == team_id)
                         .group_by(MatchParticipant.player_id)).all())
    goals = dict(db.execute(select(Goal.player_id, func.count()).join(Match, Match.id == Goal.match_id)
                            .where(fin, Goal.own_goal.is_(False)).group_by(Goal.player_id)).all())
    cards: dict[tuple[int, str], int] = {}
    for pid, kind, c in db.execute(select(Card.player_id, Card.type, func.count())
                                   .join(Match, Match.id == Card.match_id).where(fin)
                                   .group_by(Card.player_id, Card.type)).all():
        cards[(pid, kind)] = c
    plist = [{"player_id": pid, "name": n, "pj": pj.get(pid, 0), "goals": goals.get(pid, 0),
              "yellow": cards.get((pid, "yellow"), 0), "red": cards.get((pid, "red"), 0)} for pid, n in players]
    plist.sort(key=lambda p: (-p["goals"], -p["pj"], p["name"]))
    return {"summary": row, "players": plist}
