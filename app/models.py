import datetime as dt
import os

from sqlalchemy import DateTime, ForeignKey, LargeBinary, Numeric, String, create_engine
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
    photo: Mapped["TeamPhoto | None"] = relationship(cascade="all, delete-orphan")
    payments: Mapped[list["Payment"]] = relationship(cascade="all, delete-orphan")  # tabla vieja (ya sin uso); se conserva para que borrar equipos no choque con la llave foránea
    colors: Mapped["TeamColors | None"] = relationship(cascade="all, delete-orphan")
    contact: Mapped["TeamContact | None"] = relationship(cascade="all, delete-orphan")
    fees: Mapped[list["FeePayment"]] = relationship(cascade="all, delete-orphan")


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
    flag: Mapped["MatchFlag | None"] = relationship(cascade="all, delete-orphan")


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


class TeamPhoto(Base):  # foto de la plantilla (tabla nueva: no requiere migrar "team")
    __tablename__ = "team_photo"
    team_id: Mapped[int] = mapped_column(ForeignKey("team.id"), primary_key=True)
    mime: Mapped[str] = mapped_column(String(20))
    data: Mapped[bytes] = mapped_column(LargeBinary)
    updated: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)


class Payment(Base):  # OBSOLETO (sustituido por FeePayment / Finanzas). Libro simple por equipo: cargo = lo que debe; pago = lo que abonó. Saldo = cargos - pagos
    __tablename__ = "payment"
    id: Mapped[int] = mapped_column(primary_key=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("team.id"))
    kind: Mapped[str] = mapped_column(String(5))  # cargo|pago
    concept: Mapped[str] = mapped_column(String(80))
    amount = mapped_column(Numeric(10, 2))
    date: Mapped[dt.date]
    note: Mapped[str] = mapped_column(String(200), default="")


class TeamContact(Base):  # punto de contacto del equipo (tabla nueva: no requiere migrar "team")
    __tablename__ = "team_contact"
    team_id: Mapped[int] = mapped_column(ForeignKey("team.id"), primary_key=True)
    name: Mapped[str] = mapped_column(String(80), default="")
    email: Mapped[str] = mapped_column(String(120), default="")
    phone: Mapped[str] = mapped_column(String(20), default="")


class FeePayment(Base):  # Finanzas: pago (total o parcial) de la cuota por partido de un equipo en una jornada
    __tablename__ = "fee_payment"
    id: Mapped[int] = mapped_column(primary_key=True)  # folio = JED-000001
    team_id: Mapped[int] = mapped_column(ForeignKey("team.id"))
    season_id: Mapped[int] = mapped_column(ForeignKey("season.id"))
    round: Mapped[int]
    amount = mapped_column(Numeric(10, 2))
    method: Mapped[str] = mapped_column(String(15))  # efectivo|transferencia|terminal
    created: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)  # UTC
    token: Mapped[str] = mapped_column(String(32), unique=True)  # para el enlace del comprobante (no adivinable)
    void: Mapped[bool] = mapped_column(default=False)  # anulado: no cuenta, pero el comprobante queda como ANULADO


class TeamColors(Base):  # colores del uniforme (tabla nueva): predominante y vivos, en hex #rrggbb
    __tablename__ = "team_colors"
    team_id: Mapped[int] = mapped_column(ForeignKey("team.id"), primary_key=True)
    primary: Mapped[str] = mapped_column(String(7))
    secondary: Mapped[str] = mapped_column(String(7))


class AppSetting(Base):  # ajustes internos (p. ej. llaves VAPID de avisos push, generadas una sola vez)
    __tablename__ = "app_setting"
    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[str] = mapped_column(String(4000))


class PushSub(Base):  # teléfono del árbitro suscrito a avisos push (no guarda datos personales)
    __tablename__ = "push_sub"
    id: Mapped[int] = mapped_column(primary_key=True)
    endpoint: Mapped[str] = mapped_column(String(1000), unique=True)
    p256dh: Mapped[str] = mapped_column(String(200))
    auth: Mapped[str] = mapped_column(String(100))
    created: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)


class PushMsg(Base):  # historial de avisos enviados desde el admin
    __tablename__ = "push_msg"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(60))
    body: Mapped[str] = mapped_column(String(240))
    created: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)
    sent: Mapped[int] = mapped_column(default=0)
    failed: Mapped[int] = mapped_column(default=0)


class MatchFlag(Base):  # marcas extra del partido (tabla nueva para no alterar "match")
    __tablename__ = "match_flag"
    match_id: Mapped[int] = mapped_column(ForeignKey("match.id"), primary_key=True)
    auto_closed: Mapped[bool] = mapped_column(default=False)  # lo cerró el sistema al minuto 50
    no_auto: Mapped[bool] = mapped_column(default=False)  # se reabrió a mano: ya no se cierra solo


class PilotSub(Base):  # teléfono con la app piloto suscrito a avisos (anónimo: no se sabe quién es)
    __tablename__ = "pilot_sub"
    id: Mapped[int] = mapped_column(primary_key=True)
    endpoint: Mapped[str] = mapped_column(String(1000), unique=True)
    p256dh: Mapped[str] = mapped_column(String(200))
    auth: Mapped[str] = mapped_column(String(100))
    created: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)


class PushMsgMeta(Base):  # a qué app se envió cada aviso (arbitro|piloto)
    __tablename__ = "push_msg_meta"
    msg_id: Mapped[int] = mapped_column(ForeignKey("push_msg.id"), primary_key=True)
    target: Mapped[str] = mapped_column(String(10))
