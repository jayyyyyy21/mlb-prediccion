"""Modelos de base de datos (PostgreSQL en producción, SQLite por defecto en desarrollo)."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from .config import settings


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Team(Base):
    __tablename__ = "teams"
    id: Mapped[str] = mapped_column(String(8), primary_key=True)  # ESPN team id
    abbr: Mapped[str] = mapped_column(String(8))
    name: Mapped[str] = mapped_column(String(64))
    logo: Mapped[str | None] = mapped_column(String(256), nullable=True)
    color: Mapped[str | None] = mapped_column(String(8), nullable=True)


class Player(Base):
    __tablename__ = "players"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)  # ESPN athlete id
    name: Mapped[str] = mapped_column(String(96), index=True)
    position: Mapped[str | None] = mapped_column(String(8), nullable=True)
    team_id: Mapped[str | None] = mapped_column(String(8), nullable=True, index=True)
    headshot: Mapped[str | None] = mapped_column(String(256), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Game(Base):
    __tablename__ = "games"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)  # ESPN event id
    season: Mapped[int] = mapped_column(Integer, index=True)
    season_type: Mapped[int] = mapped_column(Integer, default=2)
    start_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    local_date: Mapped[str] = mapped_column(String(10), index=True)  # fecha de la jornada (ET)
    home_id: Mapped[str] = mapped_column(String(8))
    away_id: Mapped[str] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(32))  # STATUS_SCHEDULED / STATUS_FINAL ...
    home_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    away_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    venue: Mapped[str | None] = mapped_column(String(128), nullable=True)
    neutral_site: Mapped[bool] = mapped_column(Boolean, default=False)
    boxscore_ingested: Mapped[bool] = mapped_column(Boolean, default=False)
    periods: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PlayerGame(Base):
    """Línea de boxscore de un jugador en un partido (incluye los que no jugaron, con dnp=True)."""

    __tablename__ = "player_games"
    __table_args__ = (UniqueConstraint("game_id", "player_id"), Index("ix_pg_player_date", "player_id", "game_date"))
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    game_id: Mapped[str] = mapped_column(String(16), ForeignKey("games.id"), index=True)
    player_id: Mapped[str] = mapped_column(String(16), index=True)
    team_id: Mapped[str] = mapped_column(String(8), index=True)
    opp_id: Mapped[str] = mapped_column(String(8), index=True)
    game_date: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    home: Mapped[bool] = mapped_column(Boolean)
    starter: Mapped[bool] = mapped_column(Boolean, default=False)
    dnp: Mapped[bool] = mapped_column(Boolean, default=False)
    dnp_reason: Mapped[str | None] = mapped_column(String(128), nullable=True)
    position: Mapped[str | None] = mapped_column(String(8), nullable=True)
    minutes: Mapped[float] = mapped_column(Float, default=0)
    pts: Mapped[int] = mapped_column(Integer, default=0)
    fgm: Mapped[int] = mapped_column(Integer, default=0)
    fga: Mapped[int] = mapped_column(Integer, default=0)
    tpm: Mapped[int] = mapped_column(Integer, default=0)
    tpa: Mapped[int] = mapped_column(Integer, default=0)
    ftm: Mapped[int] = mapped_column(Integer, default=0)
    fta: Mapped[int] = mapped_column(Integer, default=0)
    reb: Mapped[int] = mapped_column(Integer, default=0)
    oreb: Mapped[int] = mapped_column(Integer, default=0)
    dreb: Mapped[int] = mapped_column(Integer, default=0)
    ast: Mapped[int] = mapped_column(Integer, default=0)
    stl: Mapped[int] = mapped_column(Integer, default=0)
    blk: Mapped[int] = mapped_column(Integer, default=0)
    tov: Mapped[int] = mapped_column(Integer, default=0)
    pf: Mapped[int] = mapped_column(Integer, default=0)
    plus_minus: Mapped[int] = mapped_column(Integer, default=0)


class TeamGame(Base):
    """Totales de equipo por partido, con posesiones estimadas."""

    __tablename__ = "team_games"
    __table_args__ = (UniqueConstraint("game_id", "team_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    game_id: Mapped[str] = mapped_column(String(16), ForeignKey("games.id"), index=True)
    team_id: Mapped[str] = mapped_column(String(8), index=True)
    opp_id: Mapped[str] = mapped_column(String(8), index=True)
    game_date: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    home: Mapped[bool] = mapped_column(Boolean)
    pts: Mapped[int] = mapped_column(Integer)
    opp_pts: Mapped[int] = mapped_column(Integer)
    fgm: Mapped[int] = mapped_column(Integer)
    fga: Mapped[int] = mapped_column(Integer)
    tpm: Mapped[int] = mapped_column(Integer)
    tpa: Mapped[int] = mapped_column(Integer)
    ftm: Mapped[int] = mapped_column(Integer)
    fta: Mapped[int] = mapped_column(Integer)
    oreb: Mapped[int] = mapped_column(Integer)
    dreb: Mapped[int] = mapped_column(Integer)
    reb: Mapped[int] = mapped_column(Integer)
    ast: Mapped[int] = mapped_column(Integer)
    stl: Mapped[int] = mapped_column(Integer)
    blk: Mapped[int] = mapped_column(Integer)
    tov: Mapped[int] = mapped_column(Integer)
    pf: Mapped[int] = mapped_column(Integer)
    possessions: Mapped[float] = mapped_column(Float)
    minutes: Mapped[float] = mapped_column(Float, default=240)


class ShotProfile(Base):
    """Tiros por jugador y partido, clasificados a partir de la jugada a jugada de ESPN.

    Las categorías son aproximaciones de tipo de jugada derivadas del texto de ESPN
    (no son datos de Synergy): rim, paint, mid, three_cs, three_pu, drive, cut, post, putback, pullup.
    """

    __tablename__ = "shot_profiles"
    __table_args__ = (UniqueConstraint("game_id", "player_id", "category"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    game_id: Mapped[str] = mapped_column(String(16), index=True)
    player_id: Mapped[str] = mapped_column(String(16), index=True)
    team_id: Mapped[str] = mapped_column(String(8), index=True)
    opp_id: Mapped[str] = mapped_column(String(8), index=True)
    game_date: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    category: Mapped[str] = mapped_column(String(16))
    attempts: Mapped[int] = mapped_column(Integer)
    makes: Mapped[int] = mapped_column(Integer)
    points: Mapped[int] = mapped_column(Integer)
    assisted: Mapped[int] = mapped_column(Integer, default=0)


class InjuryEntry(Base):
    __tablename__ = "injuries"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    player_id: Mapped[str] = mapped_column(String(16), index=True)
    player_name: Mapped[str] = mapped_column(String(96))
    team_id: Mapped[str] = mapped_column(String(8), index=True)
    status: Mapped[str] = mapped_column(String(32))
    short_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    reported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, index=True)


class Prediction(Base):
    """Predicción emitida. Una vez que el partido empieza, la versión vigente queda bloqueada.

    Cada recálculo previo al partido crea una versión nueva (version+1); la anterior se marca
    superseded=True. Nunca se modifica una fila después de la hora de inicio.
    """

    __tablename__ = "predictions"
    __table_args__ = (
        Index("ix_pred_game_player", "game_id", "player_id"),
        Index("ix_pred_date", "local_date"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(96), index=True)  # game:player:stat:threshold
    version: Mapped[int] = mapped_column(Integer, default=1)
    superseded: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    game_id: Mapped[str] = mapped_column(String(16), index=True)
    local_date: Mapped[str] = mapped_column(String(10))
    player_id: Mapped[str] = mapped_column(String(16), index=True)
    player_name: Mapped[str] = mapped_column(String(96))
    team_id: Mapped[str] = mapped_column(String(8))
    opp_id: Mapped[str] = mapped_column(String(8))
    home: Mapped[bool] = mapped_column(Boolean)
    stat: Mapped[str] = mapped_column(String(16), index=True)
    threshold: Mapped[float] = mapped_column(Float)
    probability: Mapped[float] = mapped_column(Float)
    probability_raw: Mapped[float] = mapped_column(Float)
    projection: Mapped[float] = mapped_column(Float)
    projection_median: Mapped[float] = mapped_column(Float)
    projected_minutes: Mapped[float] = mapped_column(Float)
    tier: Mapped[str] = mapped_column(String(24))
    risk_level: Mapped[str] = mapped_column(String(12))
    data_quality: Mapped[float] = mapped_column(Float)
    consistency: Mapped[float] = mapped_column(Float)
    hit_rate_l10: Mapped[str | None] = mapped_column(String(16), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="published")  # published | discarded
    discard_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    details: Mapped[dict] = mapped_column(JSON)
    n_sims: Mapped[int] = mapped_column(Integer)
    model_version: Mapped[str] = mapped_column(String(32))
    payload_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    game_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Resultado (se rellena tras el partido; no altera la predicción).
    actual: Mapped[float | None] = mapped_column(Float, nullable=True)
    hit: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    graded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    void_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)


class PredictionChange(Base):
    __tablename__ = "prediction_changes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(96), index=True)
    game_id: Mapped[str] = mapped_column(String(16), index=True)
    local_date: Mapped[str] = mapped_column(String(10), index=True)
    player_name: Mapped[str] = mapped_column(String(96))
    stat: Mapped[str] = mapped_column(String(16))
    threshold: Mapped[float] = mapped_column(Float)
    old_probability: Mapped[float | None] = mapped_column(Float, nullable=True)
    new_probability: Mapped[float | None] = mapped_column(Float, nullable=True)
    old_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    new_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    reason: Mapped[str] = mapped_column(Text)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BacktestResult(Base):
    """Predicciones de validación cronológica (walk-forward). Separadas de las predicciones reales."""

    __tablename__ = "backtest_results"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(32), index=True)
    game_id: Mapped[str] = mapped_column(String(16))
    local_date: Mapped[str] = mapped_column(String(10), index=True)
    player_id: Mapped[str] = mapped_column(String(16))
    player_name: Mapped[str] = mapped_column(String(96))
    team_id: Mapped[str] = mapped_column(String(8))
    stat: Mapped[str] = mapped_column(String(16), index=True)
    threshold: Mapped[float] = mapped_column(Float)
    probability_raw: Mapped[float] = mapped_column(Float)
    # Calibrada solo con meses anteriores (validación honesta fuera de muestra); None si aún no había calibración
    probability_cal: Mapped[float | None] = mapped_column(Float, nullable=True)
    projection: Mapped[float] = mapped_column(Float)
    actual: Mapped[float] = mapped_column(Float)
    hit: Mapped[bool] = mapped_column(Boolean)


class CalibrationModel(Base):
    """Mapa de calibración isotónica por estadística, ajustado solo con backtest cronológico."""

    __tablename__ = "calibration_models"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    stat: Mapped[str] = mapped_column(String(16), index=True)
    x: Mapped[list] = mapped_column(JSON)
    y: Mapped[list] = mapped_column(JSON)
    n: Mapped[int] = mapped_column(Integer)
    fitted_through: Mapped[str] = mapped_column(String(10))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ModelSelection(Base):
    """Resultado de la selección de modelo de contexto (GLM vs XGBoost vs base) por estadística."""

    __tablename__ = "model_selection"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    stat: Mapped[str] = mapped_column(String(16), index=True)
    chosen: Mapped[str] = mapped_column(String(16))
    scores: Mapped[dict] = mapped_column(JSON)
    coefficients: Mapped[dict] = mapped_column(JSON)
    n_train: Mapped[int] = mapped_column(Integer)
    trained_through: Mapped[str] = mapped_column(String(10))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SourceStatus(Base):
    __tablename__ = "source_status"
    name: Mapped[str] = mapped_column(String(48), primary_key=True)
    url: Mapped[str] = mapped_column(String(256))
    available: Mapped[bool] = mapped_column(Boolean)
    last_success: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_attempt: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)


class JobRun(Base):
    __tablename__ = "job_runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job: Mapped[str] = mapped_column(String(48), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)


_connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
engine = create_engine(settings.database_url, connect_args=_connect_args, pool_pre_ping=True)

if settings.database_url.startswith("sqlite"):

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _):  # pragma: no cover - configuración
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.close()


SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def init_db() -> None:
    Base.metadata.create_all(engine)
