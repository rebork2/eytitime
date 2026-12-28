"""Модуль доступа к базе данных (SQLite).

Отвечает за подключение к БД в рамках одного HTTP-запроса,
создание схемы и запись событий в журнал аудита.
"""
import sqlite3
from pathlib import Path

from flask import current_app, g, request, session

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def get_db() -> sqlite3.Connection:
    """Возвращает соединение с БД, открытое для текущего запроса."""
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def connect(path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, detect_types=0)
    conn.row_factory = sqlite3.Row          # доступ к полям по имени: row["name"]
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def close_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_schema(conn: sqlite3.Connection):
    """Создаёт все таблицы (если их ещё нет)."""
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    conn.commit()


def query(sql, params=(), one=False):
    """Выполняет SELECT и возвращает список строк (или одну строку)."""
    cur = get_db().execute(sql, params)
    rows = cur.fetchall()
    cur.close()
    return (rows[0] if rows else None) if one else rows


def execute(sql, params=()):
    """Выполняет INSERT/UPDATE/DELETE, фиксирует транзакцию, возвращает id."""
    db = get_db()
    cur = db.execute(sql, params)
    db.commit()
    return cur.lastrowid


def audit(action: str, details: str = ""):
    """Пишет событие в журнал аудита (кто, что, когда, с какого IP)."""
    try:
        ip = request.remote_addr
    except RuntimeError:
        ip = None
    execute(
        "INSERT INTO audit_log (user_id, action, details, ip) VALUES (?, ?, ?, ?)",
        (session.get("user_id"), action, details, ip),
    )


def purge_audit(conn: sqlite3.Connection, days: int) -> int:
    """Удаляет записи журнала аудита старше days дней, возвращает их число."""
    if days < 1:
        raise ValueError("Срок хранения журнала должен быть не меньше одного дня")
    n = conn.execute("DELETE FROM audit_log WHERE ts < datetime('now', 'localtime', ?)", (f"-{days} days",)).rowcount
    conn.execute("INSERT INTO audit_log (action, details) VALUES ('audit_purge', ?)",
                 (f"срок {days} дн., удалено записей: {n}",))
    conn.commit()
    return n


def migrate(conn: sqlite3.Connection):
    """Обновляет структуру ранее созданной базы данных до текущей версии."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(time_entries)")}
    if cols and "source" not in cols:
        conn.execute("ALTER TABLE time_entries ADD COLUMN source TEXT NOT NULL DEFAULT 'manual' "
                     "CHECK (source IN ('manual', 'import'))")
        conn.commit()


def init_app(app):
    app.teardown_appcontext(close_db)
    if not Path(app.config["DATABASE"]).exists():
        return                      # базы ещё нет — она будет создана при первом запуске
    try:
        conn = connect(app.config["DATABASE"])
        migrate(conn)
        conn.close()
    except sqlite3.Error:
        pass
