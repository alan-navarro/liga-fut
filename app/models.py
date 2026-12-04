import datetime as dt
import os

from sqlalchemy import DateTime, ForeignKey, String, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

url = os.getenv("DATABASE_URL", "sqlite:///./liga.db")
if url.startswith("postgres://"):  # Neon/Render entregan postgres:// o postgresql://; SQLAlchemy necesita el driver psycopg
    url = "postgresql://" + url[len("postgres://"):]
if url.startswith("postgresql://"):
    url = "postgresql+psycopg://" + url[len("postgresql://"):]
engine = create_engine(url, pool_pre_ping=True, connect_args={"check_same_thread": False} if url.startswith("sqlite") else {})
SessionLocal = sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class Season(Base):
    __tablename__ = "season"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))


class Team(Base):
    __tablename__ = "team"
    id: Mapped[int] = mapped_column(primary_key=True)
    season_id: Mapped[int] = mapped_column(ForeignKey("season.id"))
    name: Mapped[str] = mapped_column(String(80))
    players: Mapped[list["Player"]] = relationship(cascade="all, delete-orphan")


class Player(Base):
    __tablename__ = "player"
    id: Mapped[int] = mapped_column(primary_key=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("team.id"))
    name: Mapped[str] = mapped_column(String(80))
    guest: Mapped[bool] = mapped_column(default=False)  # invitado de un solo partido


class Match(Base):
    __tablename__ = "match"
    id: Mapped[int] = mapped_column(primary_key=True)
    season_id: Mapped[int] = mapped_column(ForeignKey("season.id"))
    round: Mapped[int]
    date: Mapped[dt.date]
    time: Mapped[dt.time]
    venue: Mapped[str] = mapped_column(String(80))
    home_id: Mapped[int] = mapped_column(ForeignKey("team.id"))
    away_id: Mapped[int] = mapped_column(ForeignKey("team.id"))
    status: Mapped[str] = mapped_column(String(12), default="scheduled")  # scheduled|live|finished|postponed
    pin: Mapped[str | None] = mapped_column(String(8), default=None)  # PIN del árbitro para este partido
    clock_acc: Mapped[float] = mapped_column(default=0.0)  # segundos acumulados con el reloj detenido
    clock_started_at: Mapped[dt.datetime | None] = mapped_column(DateTime, default=None)  # UTC; None = en pausa
    participants: Mapped[list["Participant"]] = relationship(cascade="all, delete-orphan")
    goals: Mapped[list["Goal"]] = relationship(cascade="all, delete-orphan")
    cards: Mapped[list["Card"]] = relationship(cascade="all, delete-orphan")
    fouls: Mapped[list["Foul"]] = relationship(cascade="all, delete-orphan")


class Participant(Base):  # 1 fila = 1 PJ
    __tablename__ = "participant"
    match_id: Mapped[int] = mapped_column(ForeignKey("match.id"), primary_key=True)
    player_id: Mapped[int] = mapped_column(ForeignKey("player.id"), primary_key=True)


class Goal(Base):
    __tablename__ = "goal"
    id: Mapped[int] = mapped_column(primary_key=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("match.id"))
    player_id: Mapped[int] = mapped_column(ForeignKey("player.id"))
    own: Mapped[bool] = mapped_column(default=False)
    minute: Mapped[int | None] = mapped_column(default=None)


class Card(Base):
    __tablename__ = "card"
    id: Mapped[int] = mapped_column(primary_key=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("match.id"))
    player_id: Mapped[int] = mapped_column(ForeignKey("player.id"))
    type: Mapped[str] = mapped_column(String(6))  # yellow|red
    minute: Mapped[int | None] = mapped_column(default=None)


class Foul(Base):
    __tablename__ = "foul"
    id: Mapped[int] = mapped_column(primary_key=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("match.id"))
    player_id: Mapped[int] = mapped_column(ForeignKey("player.id"))
    minute: Mapped[int | None] = mapped_column(default=None)
