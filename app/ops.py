"""Operaciones sobre la hoja de participantes, compartidas por árbitro y admin."""
import datetime as dt

from fastapi import HTTPException

from .models import Card, Foul, Goal, Participant, Player

PERIOD = 20 * 60  # un solo tiempo de 20 min; después cuenta tiempo extra
AUTO_CLOSE = 50 * 60  # si el árbitro no termina el partido, el sistema lo cierra al minuto 50 de reloj


def now():
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def elapsed(m, at=None):
    e = m.clock_acc
    if m.clock_started_at:
        e += max(0.0, ((at or now()) - m.clock_started_at).total_seconds())
    return e


def stop(m, at=None):
    if m.clock_started_at:
        m.clock_acc = elapsed(m, at)
        m.clock_started_at = None


def clock_dict(m):
    return dict(elapsed=elapsed(m), running=m.clock_started_at is not None, period=PERIOD)


def remove_participant(s, m, pid):
    x = s.get(Participant, (m.id, pid))
    if not x:
        raise HTTPException(404, "No está en la hoja de participantes")
    if any(s.query(M).filter_by(match_id=m.id, player_id=pid).first() for M in (Goal, Card, Foul)):
        raise HTTPException(409, "Tiene goles, tarjetas o faltas en este partido; bórralos primero")
    p = s.get(Player, pid)
    s.delete(x); s.flush()
    if p and p.guest:
        s.delete(p)
    s.commit()


def add_guest(s, m, team_id):
    if team_id not in (m.home_id, m.away_id):
        raise HTTPException(404, "Ese equipo no juega este partido")
    pids = [x.player_id for x in s.query(Participant).filter_by(match_id=m.id)]
    used = {p.name for p in s.query(Player).filter(Player.team_id == team_id, Player.guest.is_(True), Player.id.in_(pids))}
    n = 1
    while f"Invitado {n}" in used:
        n += 1
    p = Player(team_id=team_id, name=f"Invitado {n}", guest=True)
    s.add(p); s.flush()
    s.add(Participant(match_id=m.id, player_id=p.id)); s.commit()
