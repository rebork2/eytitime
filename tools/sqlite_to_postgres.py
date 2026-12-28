"""Перенос данных «ЭйТи Тайм» из SQLite в PostgreSQL.

Скрипт читает файл SQLite и печатает SQL для psql: схему, данные (COPY) и сдвиг счётчиков id.
Всё выполняется одной транзакцией: при ошибке в PostgreSQL ничего не остаётся.

    python3 tools/sqlite_to_postgres.py instance/timetrack.db > dump.sql
    psql -v ON_ERROR_STOP=1 -d ittime -f dump.sql

Переносится только база. Чтобы само приложение работало с PostgreSQL,
нужно ещё заменить модуль timetrack/db.py и несколько запросов (см. README).
"""
import sqlite3
import sys
from pathlib import Path

# порядок учитывает внешние ключи: сначала справочники, затем ссылающиеся на них таблицы
TABLES = ("departments", "positions", "employees", "clients", "projects", "work_types", "calendar_days",
          "plan_entries", "time_entries", "absences", "audit_log")


def _cell(value) -> str:
    if value is None:
        return r"\N"
    return (str(value).replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r"))


def dump(conn, out):
    print("BEGIN;", file=out)
    print(Path(__file__).with_name("schema_postgresql.sql").read_text(encoding="utf-8"), file=out)
    for table in TABLES:
        cur = conn.execute(f"SELECT * FROM {table}")
        cols = [c[0] for c in cur.description]
        print(f"COPY {table} ({', '.join(cols)}) FROM stdin;", file=out)
        for row in cur:
            print("\t".join(_cell(v) for v in row), file=out)
        print("\\.", file=out)
        if "id" in cols:
            print(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
                  f"COALESCE(MAX(id), 1), MAX(id) IS NOT NULL) FROM {table};", file=out)
    print("COMMIT;", file=out)


if __name__ == "__main__":
    if len(sys.argv) != 2 or not Path(sys.argv[1]).is_file():
        sys.exit("Использование: python3 tools/sqlite_to_postgres.py <файл SQLite> > dump.sql")
    sys.stdout.reconfigure(encoding="utf-8")
    connection = sqlite3.connect(f"file:{Path(sys.argv[1]).resolve()}?mode=ro", uri=True)
    dump(connection, sys.stdout)
    connection.close()
