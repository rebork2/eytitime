"""Запуск программного комплекса «ЭйТи Тайм».

    python3 run.py           — запустить (при первом запуске создаётся БД с демо-данными)
    python3 run.py --reset   — пересоздать БД с демонстрационными данными
    python3 run.py --empty   — пересоздать пустую БД (только календарь и администратор)
    python3 run.py --init-only    — создать БД, если её ещё нет, и выйти (используется в Docker)
    python3 run.py --purge-audit  — удалить записи журнала аудита старше срока хранения

Переменные окружения: HOST, PORT, SECRET_KEY, COOKIE_SECURE, TRUST_PROXY,
DEMO_DATA (0 — первая БД без демо-данных), ADMIN_PASSWORD (пароль admin в пустой БД),
AUDIT_RETENTION_DAYS (срок хранения журнала аудита, по умолчанию 365 дней).
"""
import os
import sys
import webbrowser
from datetime import date
from pathlib import Path
from threading import Timer

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "vendor"))      # библиотеки поставляются вместе с проектом
sys.path.insert(0, str(HERE))

if sys.version_info < (3, 10):
    sys.exit("Нужен Python 3.10 или новее. Установите его с https://www.python.org/downloads/")

from timetrack import create_app, db, seed  # noqa: E402

HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "5050"))   # порт 5000 на macOS занят AirPlay


def init_database(path: Path, demo: bool = True):
    path.parent.mkdir(exist_ok=True)
    if path.exists():
        path.unlink()
    conn = db.connect(str(path))
    db.init_schema(conn)
    today = date.today()
    seed.seed_calendar(conn, range(today.year - 1, today.year + 2))
    if demo:
        seed.seed_demo(conn, today)
    else:
        conn.execute("INSERT INTO departments (code, name) VALUES ('РУК', 'Руководство')")
        conn.execute("INSERT INTO positions (code, name, cost_rate) VALUES ('ADM', 'Администратор', 0)")
        conn.execute("""INSERT INTO employees (tab_number, full_name, department_id, position_id, login,
                        password_hash, role, hired_on) VALUES ('0001', 'Администратор', 1, 1, 'admin', ?, 'admin', ?)""",
                     (seed.hash_password(os.environ.get("ADMIN_PASSWORD") or seed.DEMO_PASSWORD), str(today)))
        conn.commit()
    conn.close()


def free_port(start: int) -> int:
    """Первый свободный порт начиная с start (если порт занят другой программой)."""
    import socket
    for port in range(start, start + 20):
        with socket.socket() as s:
            try:
                s.bind((HOST, port))
                return port
            except OSError:
                continue
    return start


def main():
    app = create_app()
    db_path = Path(app.config["DATABASE"])
    if "--reset" in sys.argv or "--empty" in sys.argv or not db_path.exists():
        print("Создание базы данных…")
        demo = "--empty" not in sys.argv and os.environ.get("DEMO_DATA", "1") != "0"
        init_database(db_path, demo=demo)
        if demo:
            print(f"Готово. Вход: логин admin / kovalev / petrov, пароль {seed.DEMO_PASSWORD}")
        else:
            print("Готово. Вход: логин admin, пароль " + ("из ADMIN_PASSWORD" if os.environ.get("ADMIN_PASSWORD")
                                                         else f"{seed.DEMO_PASSWORD} (смените его сразу после входа)"))
    if "--purge-audit" in sys.argv:
        days = int(os.environ.get("AUDIT_RETENTION_DAYS", "365"))
        conn = db.connect(str(db_path))
        print(f"Удалено записей журнала старше {days} дн.: {db.purge_audit(conn, days)}")
        conn.close()
        return
    if "--init-only" in sys.argv:
        return
    port = free_port(PORT)
    url = f"http://{'127.0.0.1' if HOST == '0.0.0.0' else HOST}:{port}/"
    print(f"\n  ЭйТи Тайм запущен: {url}\n  Для остановки нажмите Ctrl+C\n")
    if "--no-browser" not in sys.argv:
        Timer(1.2, lambda: webbrowser.open(url)).start()
    app.run(host=HOST, port=port, debug=False)


if __name__ == "__main__":
    main()
