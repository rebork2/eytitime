"""Нормативно-справочная информация: справочники и производственный календарь.

Экраны справочников строятся по единому описанию (DIRECTORIES), поэтому
одна функция обслуживает все шесть справочников.
"""
import sqlite3
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import WEEKDAYS, calc, today
from ..auth import ROLE_NAMES, hash_password, role_required
from ..db import audit, execute, get_db, query

bp = Blueprint("directories", __name__, url_prefix="/directories")

# описание справочников: поле, подпись, тип, обязательность
DIRECTORIES = {
    "departments": {"title": "Подразделения", "order": "code", "fields": [
        ("code", "Код", "text", True), ("name", "Наименование", "text", True)]},
    "positions": {"title": "Должности", "order": "code", "fields": [
        ("code", "Код", "text", True), ("name", "Наименование", "text", True),
        ("cost_rate", "Себестоимость часа, ₽", "number", True)]},
    "clients": {"title": "Клиенты", "order": "code", "fields": [
        ("code", "Код", "text", True), ("name", "Наименование", "text", True),
        ("inn", "ИНН", "text", False), ("contact", "Контактное лицо", "text", False)]},
    "work_types": {"title": "Виды работ", "order": "code", "fields": [
        ("code", "Код", "text", True), ("name", "Наименование", "text", True),
        ("is_billable", "Оплачивается клиентом", "bool", False)]},
    "projects": {"title": "Проекты", "order": "code", "fields": [
        ("code", "Шифр", "text", True), ("name", "Наименование", "text", True),
        ("client_id", "Клиент", "ref:clients", False), ("manager_id", "Руководитель", "ref:managers", True),
        ("date_start", "Дата начала", "date", True), ("date_end", "Дата окончания", "date", False),
        ("budget_hours", "Бюджет, ч", "number", True), ("bill_rate", "Ставка для клиента, ₽/ч", "number", True),
        ("status", "Статус", "choice:active=Активный,paused=Приостановлен,closed=Закрыт", True)]},
    "employees": {"title": "Сотрудники", "order": "full_name", "fields": [
        ("tab_number", "Табельный №", "text", True), ("full_name", "ФИО", "text", True),
        ("department_id", "Подразделение", "ref:departments", True),
        ("position_id", "Должность", "ref:positions", True), ("email", "E-mail", "text", False),
        ("login", "Логин", "text", True),
        ("role", "Роль", "choice:" + ",".join(f"{k}={v}" for k, v in ROLE_NAMES.items()), True),
        ("rate_share", "Доля ставки", "number", True), ("hired_on", "Дата приёма", "date", True),
        ("is_active", "Работает", "bool", False)]},
}


def _options(kind):
    if kind == "managers":
        return [(r["id"], r["full_name"]) for r in query(
            "SELECT id, full_name FROM employees WHERE role IN ('manager','admin') AND is_active=1 ORDER BY full_name")]
    if kind == "clients":
        return [(r["id"], r["name"]) for r in query("SELECT id, name FROM clients ORDER BY name")]
    return [(r["id"], r["name"]) for r in query(f"SELECT id, name FROM {kind} ORDER BY name")]


def _form_meta(fields):
    meta = []
    for name, label, ftype, required in fields:
        item = {"name": name, "label": label, "type": ftype, "required": required}
        if ftype.startswith("ref:"):
            item["options"] = _options(ftype[4:])
            item["type"] = "select"
        elif ftype.startswith("choice:"):
            item["options"] = [tuple(p.split("=")) for p in ftype[7:].split(",")]
            item["type"] = "select"
        meta.append(item)
    return meta


@bp.route("/")
@role_required("manager")
def index():
    return redirect(url_for(".table", name="projects"))


@bp.route("/<name>", methods=["GET", "POST"])
@role_required("manager")
def table(name):
    if name not in DIRECTORIES:
        abort(404)
    cfg = DIRECTORIES[name]
    fields = _form_meta(cfg["fields"])
    edit_id = request.args.get("edit", type=int)

    if request.method == "POST":
        if g.user["role"] != "admin":
            abort(403)
        if request.form.get("action") == "delete":
            try:
                execute(f"DELETE FROM {name} WHERE id = ?", (int(request.form["id"]),))
                audit(f"{name}_delete", request.form["id"])
                flash("Запись удалена", "ok")
            except sqlite3.IntegrityError:
                flash("Нельзя удалить: на запись есть ссылки в других таблицах", "error")
            return redirect(url_for(".table", name=name))

        values, errors = {}, []
        for f in fields:
            raw = request.form.get(f["name"], "").strip()
            if f["type"] == "bool":
                values[f["name"]] = 1 if raw else 0
                continue
            if not raw:
                if f["required"]:
                    errors.append(f"Заполните поле «{f['label']}»")
                values[f["name"]] = None
                continue
            if f["type"] == "number":
                try:
                    values[f["name"]] = float(raw.replace(",", "."))
                except ValueError:
                    errors.append(f"«{f['label']}»: требуется число")
            elif f["type"] == "date":
                try:
                    values[f["name"]] = str(date.fromisoformat(raw))
                except ValueError:
                    errors.append(f"«{f['label']}»: неверная дата")
            elif f["type"] == "select" and f["name"].endswith("_id"):
                values[f["name"]] = int(raw)
            else:
                values[f["name"]] = raw.lower() if f["name"] == "login" else raw
        rec_id = request.form.get("id", type=int)
        password = request.form.get("password", "")
        if name == "employees":
            if not rec_id and len(password) < 8:
                errors.append("Для нового сотрудника задайте пароль не короче 8 символов")
            if password:
                values["password_hash"] = hash_password(password)
        if errors:
            for e in errors:
                flash(e, "error")
            return redirect(url_for(".table", name=name, edit=rec_id) if rec_id else url_for(".table", name=name))
        cols = list(values)
        try:
            if rec_id:
                execute(f"UPDATE {name} SET {', '.join(c + ' = ?' for c in cols)} WHERE id = ?",
                        [values[c] for c in cols] + [rec_id])
                audit(f"{name}_update", str(rec_id))
                flash("Изменения сохранены", "ok")
            else:
                new_id = execute(f"INSERT INTO {name} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                                 [values[c] for c in cols])
                audit(f"{name}_create", str(new_id))
                flash("Запись добавлена", "ok")
        except sqlite3.IntegrityError as exc:
            flash(f"Ошибка сохранения: значение уже используется или нарушена ссылка ({exc})", "error")
        return redirect(url_for(".table", name=name))

    rows = query(f"SELECT * FROM {name} ORDER BY {cfg['order']}")
    labels = {f["name"]: dict((str(k), v) for k, v in f.get("options", [])) for f in fields}
    editing = query(f"SELECT * FROM {name} WHERE id = ?", (edit_id,), one=True) if edit_id else None
    return render_template("directory.html", name=name, cfg=cfg, fields=fields, rows=rows, labels=labels,
                           editing=editing, directories=DIRECTORIES, can_edit=g.user["role"] == "admin")


@bp.route("/calendar", methods=["GET", "POST"])
@role_required("admin")
def calendar():
    conn = get_db()
    year = request.values.get("year", type=int) or today().year
    month = request.values.get("month", type=int) or today().month
    if request.method == "POST":
        day = request.form["day"]
        day_type = request.form["day_type"]
        hours = {"W": 8.0, "S": 7.0, "H": 0.0}[day_type]
        conn.execute("""INSERT INTO calendar_days (day, day_type, hours, note) VALUES (?, ?, ?, ?)
                        ON CONFLICT (day) DO UPDATE SET day_type = excluded.day_type, hours = excluded.hours,
                        note = excluded.note""", (day, day_type, hours, request.form.get("note") or None))
        conn.commit()
        audit("calendar_update", f"{day} -> {day_type}")
        return redirect(url_for(".calendar", year=year, month=month))
    d1, d2 = calc.month_bounds(year, month)
    hours = calc.load_calendar(conn, d1, d2)
    notes = {r["day"]: r for r in query("SELECT * FROM calendar_days WHERE day BETWEEN ? AND ?", (str(d1), str(d2)))}
    days = []
    for d in calc.days_between(d1, d2):
        h = hours[d.isoformat()]
        days.append({"date": d, "hours": h, "type": "H" if h == 0 else ("S" if h < 8 else "W"),
                     "note": notes[d.isoformat()]["note"] if d.isoformat() in notes else None})
    lead = d1.weekday()
    prev_m = (year, month - 1) if month > 1 else (year - 1, 12)
    next_m = (year, month + 1) if month < 12 else (year + 1, 1)
    return render_template("calendar.html", days=days, lead=lead, weekdays=WEEKDAYS, d1=d1,
                           total=sum(hours.values()), workdays=sum(1 for h in hours.values() if h > 0),
                           prev_m=prev_m, next_m=next_m, directories=DIRECTORIES)
