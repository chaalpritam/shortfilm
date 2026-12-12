"""Database engine and session helpers."""

import json
from collections.abc import Iterator

from fastapi import Request
from pydantic_core import PydanticUndefined
from sqlalchemy import event, inspect, text
from sqlalchemy.engine import Engine
from sqlmodel import Session, SQLModel, create_engine

from shortfilm import models  # noqa: F401  (registers tables)


def make_engine(db_path) -> Engine:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(conn, _record):
        cur = conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    SQLModel.metadata.create_all(engine)
    add_missing_columns(engine)
    return engine


def add_missing_columns(engine: Engine) -> list[str]:
    """Minimal auto-migration: add columns that models gained since the DB was created.

    SQLite can add nullable columns in place; anything more involved needs a real migration.
    """
    models_by_table = {
        m.class_.__tablename__: m.class_
        for m in SQLModel._sa_registry.mappers  # type: ignore[attr-defined]
    }
    added = []
    inspector = inspect(engine)
    with engine.begin() as conn:
        for table in SQLModel.metadata.tables.values():
            existing = {c["name"] for c in inspector.get_columns(table.name)}
            for column in table.columns:
                if column.name in existing:
                    continue
                ddl_type = column.type.compile(dialect=engine.dialect)
                conn.execute(
                    text(f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {ddl_type}')
                )
                default = _model_default(models_by_table.get(table.name), column.name)
                if default is not None:
                    value = json.dumps(default) if isinstance(default, (list, dict)) else default
                    conn.execute(
                        text(f'UPDATE "{table.name}" SET "{column.name}" = :v'), {"v": value}
                    )
                added.append(f"{table.name}.{column.name}")
    return added


def _model_default(model, field_name: str):
    """The Python-side default for a model field, so existing rows get a sensible value."""
    field = model.model_fields.get(field_name) if model else None
    if field is None:
        return None
    if field.default_factory is not None:
        return field.default_factory()
    return None if field.default is PydanticUndefined else field.default


def get_session(request: Request) -> Iterator[Session]:
    with Session(request.app.state.engine) as session:
        yield session
