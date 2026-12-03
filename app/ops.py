"""Operaciones sobre la hoja de participantes, compartidas por árbitro y admin."""
from fastapi import HTTPException

from .models import Card, Goal, Participant, Player


def remove_participant(s, m, pid):
    x = s.get(Participant, (m.id, pid))
    if not x:
        raise HTTPException(404, "No está en la hoja de participantes")
    if s.query(Goal).filter_by(match_id=m.id, player_id=pid).first() or s.query(Card).filter_by(match_id=m.id, player_id=pid).first():
        raise HTTPException(409, "Tiene goles o tarjetas en este partido; bórralos primero")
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
