import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "database" / "secureexam.db"
SCHEMA_PATH = BASE_DIR / "database" / "schema.sql"


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()
    conn.executescript(SCHEMA_PATH.read_text())

    user_cols = [r["name"] for r in conn.execute("PRAGMA table_info(users)")]
    if "face_embedding" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN face_embedding BLOB")

    attempt_cols = [r["name"] for r in conn.execute("PRAGMA table_info(exam_attempts)")]
    new_cols = [
        ("suspended", "INTEGER NOT NULL DEFAULT 0"),
        ("review_status", "TEXT NOT NULL DEFAULT 'pending'"),
        ("review_note", "TEXT"),
        ("reviewed_by", "INTEGER"),
        ("reviewed_at", "TIMESTAMP"),
        ("exam_id", "INTEGER"),
        ("deadline", "TEXT"),
        ("submitted", "INTEGER NOT NULL DEFAULT 0"),
        ("score", "REAL"),
        ("total_marks", "REAL"),
        ("final_score", "REAL"),
    ]
    for name, ddl in new_cols:
        if name not in attempt_cols:
            conn.execute(f"ALTER TABLE exam_attempts ADD COLUMN {name} {ddl}")

    exam_cols = [r["name"] for r in conn.execute("PRAGMA table_info(exams)")]
    if "show_answers" not in exam_cols:
        conn.execute("ALTER TABLE exams ADD COLUMN show_answers INTEGER NOT NULL DEFAULT 0")

    conn.commit()
    conn.close()

