"""Программный комплекс «ЭйТи Тайм»: планирование и учёт рабочего времени.

Точка сборки веб-приложения (паттерн «фабрика приложения»).
"""
import os
import secrets
from datetime import date, timedelta
from pathlib import Path

from flask import Flask, g, jsonify, render_template, request
from werkzeug.middleware.proxy_fix import ProxyFix

from . import auth, db

BASE_DIR = Path(__file__).resolve().parent.parent
MONTHS = ["январь", "февраль", "март", "апрель", "май", "июнь", "июль",
          "август", "сентябрь", "октябрь", "ноябрь", "декабрь"]
WEEKDAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]


def _secret_key() -> str:
    """Секретный ключ сессий: генерируется один раз и хранится в instance/."""
    path = BASE_DIR / "instance" / "secret.key"
    path.parent.mkdir(exist_ok=True)
    if not path.exists():
        path.write_text(secrets.token_hex(32))
    return path.read_text().strip()


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def create_app(test_config=None) -> Flask:
    app = Flask(__name__)
    app.config.update(
        DATABASE=str(BASE_DIR / "instance" / "timetrack.db"),
        SECRET_KEY=os.environ.get("SECRET_KEY") or _secret_key(),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        # Secure включается на сервере с HTTPS (COOKIE_SECURE=1); при локальном запуске
        # по HTTP признак выключен, иначе браузер не вернёт cookie и вход не сработает
        SESSION_COOKIE_SECURE=_env_flag("COOKIE_SECURE"),
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        TODAY=None,   # для демонстрации можно «зафиксировать» текущую дату
        MAX_CONTENT_LENGTH=5 * 1024 * 1024,   # ограничение размера загружаемого файла — 5 МБ
    )
    if test_config:
        app.config.update(test_config)

    if _env_flag("TRUST_PROXY"):
        # за обратным прокси адрес клиента и схема берутся из X-Forwarded-For / X-Forwarded-Proto;
        # включать только тогда, когда приложение доступно исключительно через прокси
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

    db.init_app(app)

    @app.before_request
    def _before():
        auth.load_user()
        auth.check_csrf()

    @app.context_processor
    def _ctx():
        return {"csrf_token": auth.csrf_token, "ROLE_NAMES": auth.ROLE_NAMES,
                "user": g.get("user"), "today": today()}

    # ---- фильтры шаблонов (форматирование чисел и дат по-русски)
    @app.template_filter("h")
    def fmt_hours(v):
        v = round(float(v or 0), 1)
        text = f"{v:,.0f}" if v == int(v) else f"{v:,.1f}"
        return text.replace(",", " ").replace(".", ",")

    @app.template_filter("pct")
    def fmt_pct(v):
        return f"{float(v or 0) * 100:.0f} %"

    @app.template_filter("rub")
    def fmt_rub(v):
        return f"{float(v or 0):,.0f} ₽".replace(",", " ")

    @app.template_filter("nice_max")
    def nice_max(v):
        """Округляет максимум шкалы диаграммы вверх до «красивого» числа (кратного 4 делениям)."""
        import math
        v = max(float(v or 0), 1.0)
        step = v / 4
        mag = 10 ** math.floor(math.log10(step))
        for k in (1, 2, 2.5, 5, 10):
            if step <= k * mag:
                return k * mag * 4
        return v

    @app.template_filter("d")
    def fmt_date(v):
        if not v:
            return ""
        d = date.fromisoformat(str(v)[:10])
        return d.strftime("%d.%m.%Y")

    @app.template_filter("month")
    def fmt_month(d):
        return f"{MONTHS[d.month - 1].capitalize()} {d.year}"

    from .views import absences, api, approvals, directories, imports, main, planning, reports, timesheet
    for module in (auth, main, timesheet, planning, approvals, absences, directories, reports, imports, api):
        app.register_blueprint(module.bp)

    def error(code, message):
        """Ошибка в формате запроса: JSON для REST API, страница для остальных адресов."""
        if request.path.startswith("/api/"):
            return jsonify(error=message), code
        return render_template("error.html", code=code, message=message), code

    @app.errorhandler(403)
    def _403(_e):
        return error(403, "Недостаточно прав для просмотра этой страницы")

    @app.errorhandler(404)
    def _404(_e):
        return error(404, "Страница не найдена")

    @app.errorhandler(413)
    def _413(_e):
        return error(413, "Файл слишком большой (не более 5 МБ)")

    @app.errorhandler(400)
    def _400(e):
        return error(400, e.description)

    @app.errorhandler(405)
    def _405(_e):
        return error(405, "Метод не поддерживается")

    @app.route("/healthz")
    def healthz():
        """Проверка работоспособности для Docker и балансировщика (без входа в систему)."""
        db.query("SELECT 1 FROM employees LIMIT 1")
        return jsonify(status="ok")

    return app


def today() -> date:
    """Текущая дата (в демо-режиме может быть зафиксирована в конфигурации)."""
    from flask import current_app
    fixed = current_app.config.get("TODAY")
    return date.fromisoformat(fixed) if fixed else date.today()
