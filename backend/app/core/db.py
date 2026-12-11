"""Accès base de données (SQLAlchemy 2). SQLite par défaut (poste local), MariaDB via AFI_DATABASE_URL."""
from __future__ import annotations

import logging
from collections.abc import Iterator

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    pass


_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None


def configure(url: str) -> Engine:
    """(Re)configure le moteur. Utilisé au démarrage et par les tests (base isolée)."""
    global _engine, _SessionLocal
    if _engine is not None:
        _engine.dispose()
    kwargs: dict = {"future": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    _engine = create_engine(url, **kwargs)
    if url.startswith("sqlite"):
        @event.listens_for(_engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _record):  # pragma: no cover - plumbing
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()
    _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False, future=True)
    return _engine


def engine() -> Engine:
    if _engine is None:
        from .config import get_settings

        configure(get_settings().database_url)
    assert _engine is not None
    return _engine


def session() -> Session:
    engine()
    assert _SessionLocal is not None
    return _SessionLocal()


def get_db() -> Iterator[Session]:
    db = session()
    try:
        yield db
    finally:
        db.close()


def load_models() -> None:
    """Importe tous les modèles pour qu'ils soient enregistrés dans Base.metadata."""
    from . import audit, mission, sessions  # noqa: F401
    from ..dalila import models as _dalila_models  # noqa: F401
    from ..marches import models as _marches_models  # noqa: F401


def add_missing_columns(eng: Engine) -> list[str]:
    """Ajoute aux tables existantes les colonnes facultatives apparues depuis leur création.

    Seules les colonnes qui acceptent NULL sont ajoutées (ALTER TABLE … ADD COLUMN) : une base créée par une
    version précédente reste utilisable sans perte. Toute autre évolution de schéma relève d'une migration écrite.
    """
    insp = inspect(eng)
    added: list[str] = []
    existing_tables = set(insp.get_table_names())
    with eng.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if table.name not in existing_tables:
                continue
            present = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in present or not col.nullable or col.primary_key:
                    continue
                ddl = col.type.compile(dialect=eng.dialect)
                conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN {col.name} {ddl}'))
                added.append(f"{table.name}.{col.name}")
    if added:
        logging.getLogger(__name__).info("Colonnes ajoutées au schéma existant : %s", ", ".join(added))
    return added


def create_all(eng: Engine | None = None) -> None:
    """Crée les tables et les protections append-only du journal d'audit (base courante ou `eng`)."""
    load_models()
    eng = eng or engine()
    Base.metadata.create_all(eng)
    add_missing_columns(eng)
    with eng.begin() as conn:
        if eng.dialect.name == "sqlite":
            conn.execute(text(
                "CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_journal "
                "BEGIN SELECT RAISE(ABORT, 'journal append-only'); END;"))
            conn.execute(text(
                "CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_journal "
                "BEGIN SELECT RAISE(ABORT, 'journal append-only'); END;"))
        elif eng.dialect.name in {"mysql", "mariadb"}:  # pragma: no cover - production
            for op in ("UPDATE", "DELETE"):
                conn.execute(text(f"DROP TRIGGER IF EXISTS audit_no_{op.lower()}"))
                conn.execute(text(
                    f"CREATE TRIGGER audit_no_{op.lower()} BEFORE {op} ON audit_journal FOR EACH ROW "
                    "SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'journal append-only'"))
