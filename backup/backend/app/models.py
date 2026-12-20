"""Fuente de verdad: partidos y sus eventos. Todo lo demás se deriva."""
from datetime import datetime

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


class Season(Base):
    __tablename__ = "seasons"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    is_active: Mapped[bool] = mapped_column(default=True)


class Team(Base):
    __tablename__ = "teams"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)


class Player(Base):
    __tablename__ = "players"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))


class Roster(Base):
    """Plantilla de un equipo en una temporada."""
    __tablename__ = "roster"
    __table_args__ = (UniqueConstraint("season_id", "player_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    season_id: Mapped[int] = mapped_column(ForeignKey("seasons.id"))
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"))
    player_id: Mapped[int] = mapped_column(ForeignKey("players.id"))


class Match(Base):
    __tablename__ = "matches"
    id: Mapped[int] = mapped_column(primary_key=True)
    season_id: Mapped[int] = mapped_column(ForeignKey("seasons.id"))
    round: Mapped[int]
    starts_at: Mapped[datetime]  # hora local de la liga, sin zona
    venue: Mapped[str] = mapped_column(String(60), default="")
    home_team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"))
    away_team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"))
    # scheduled | live | finished | postponed
    status: Mapped[str] = mapped_column(String(12), default="scheduled")
    clock_acc_ms: Mapped[int] = mapped_column(default=0)
    clock_started_at: Mapped[datetime | None] = mapped_column(nullable=True)  # UTC
    pin_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)


class MatchParticipant(Base):
    """Hoja del partido: cada fila suma 1 PJ al jugador."""
    __tablename__ = "match_participants"
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id"), primary_key=True)
    player_id: Mapped[int] = mapped_column(ForeignKey("players.id"), primary_key=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"))


class Goal(Base):
    __tablename__ = "goals"
    id: Mapped[int] = mapped_column(primary_key=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id"), index=True)
    player_id: Mapped[int] = mapped_column(ForeignKey("players.id"))
    own_goal: Mapped[bool] = mapped_column(default=False)
    minute: Mapped[int | None] = mapped_column(nullable=True)


class Card(Base):
    __tablename__ = "cards"
    id: Mapped[int] = mapped_column(primary_key=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id"), index=True)
    player_id: Mapped[int] = mapped_column(ForeignKey("players.id"))
    type: Mapped[str] = mapped_column(String(6))  # yellow | red
    minute: Mapped[int | None] = mapped_column(nullable=True)
