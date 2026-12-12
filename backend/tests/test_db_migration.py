import sqlite3

from sqlmodel import Session

from shortfilm.db import make_engine
from shortfilm.models import Scene


def test_missing_columns_are_added_with_defaults(tmp_path):
    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE scene (id VARCHAR PRIMARY KEY, project_id VARCHAR, "index" INTEGER,
            heading VARCHAR, location VARCHAR, int_ext VARCHAR, time_of_day VARCHAR,
            synopsis VARCHAR, locked BOOLEAN, budget_usd FLOAT, created_at DATETIME);
        INSERT INTO scene VALUES ('s1', 'p1', 0, 'INT. X', '', '', '', '', 0, NULL,
            '2026-01-01 00:00:00');
        """
    )
    conn.commit()
    conn.close()

    engine = make_engine(db)
    with Session(engine) as s:
        scene = s.get(Scene, "s1")
        assert scene.characters == []
        assert scene.elements == []
        assert scene.scene_number is None
