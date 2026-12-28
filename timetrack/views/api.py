"""REST API версии 1 (JSON).

Права те же, что у экранов: вход по cookie сеанса, роли проверяются на сервере,
POST-запросы требуют заголовок X-CSRF-Token. Данные через API не изменяются.
"""
from datetime import date, timedelta
from functools import wraps

from flask import Blueprint, abort, g, jsonify, request

from .. import calc, today
from ..db import audit, get_db, query

bp = Blueprint("api", __name__, url_prefix="/api/v1")

UTILIZATION_FIELDS = ("id", "tab_number", "full_name", "dept", "position", "norm", "absent", "available", "plan",
                      "fact", "billable", "utilization", "billability", "plan_done", "overtime", "load_status")


def api_access(*roles):
    """Без входа — 401, без нужной роли — 403 (admin пускается всегда)."""
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if g.user is None:
                return jsonify(error="Требуется вход в систему"), 401
            if roles and g.user["role"] not in roles and g.user["role"] != "admin":
                audit("access_denied", request.path)
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


def _period():
    """Параметры from/to; по умолчанию — текущий месяц. Неверная дата — ошибка 400."""
    m1, m2 = calc.month_bounds(today().year, today().month)
    try:
        d1 = date.fromisoformat(request.args.get("from") or str(m1))
        d2 = date.fromisoformat(request.args.get("to") or str(m2))
    except ValueError:
        abort(400, "Даты from и to задаются в формате ГГГГ-ММ-ДД")
    if d1 > d2:
        abort(400, "Дата from позже даты to")
    return d1, d2


def _week(raw):
    try:
        return calc.week_start(raw) if raw else calc.week_start(today())
    except ValueError:
        abort(400, "Неделя week задаётся датой в формате ГГГГ-ММ-ДД")


@bp.get("/me")
@api_access()
def me():
    u = g.user
    return jsonify(id=u["id"], tab_number=u["tab_number"], full_name=u["full_name"], role=u["role"],
                   department=u["dept_name"], position=u["position_name"], rate_share=u["rate_share"])


@bp.get("/projects")
@api_access()
def projects():
    rows = query("SELECT id, code, name FROM projects WHERE status = 'active' ORDER BY code")
    return jsonify(items=[dict(r) for r in rows])


@bp.get("/timesheet")
@api_access()
def timesheet():
    """Табель текущего пользователя за неделю."""
    ws = _week(request.args.get("week"))
    we = ws + timedelta(days=6)
    rows = query("""SELECT t.work_date AS date, p.code AS project, w.code AS work_type, t.hours, t.status, t.comment
                    FROM time_entries t JOIN projects p ON p.id = t.project_id JOIN work_types w ON w.id = t.work_type_id
                    WHERE t.employee_id = ? AND t.work_date BETWEEN ? AND ?
                    ORDER BY t.work_date, p.code, w.code""", (g.user["id"], str(ws), str(we)))
    return jsonify(week_start=str(ws), week_end=str(we), items=[dict(r) for r in rows],
                   total=round(sum(r["hours"] for r in rows), 2),
                   fund=calc.available_hours(get_db(), g.user["id"], ws, we, g.user["rate_share"]))


@bp.post("/timesheet/validate")
@api_access()
def timesheet_validate():
    """Проверка недельного табеля до сохранения (правила calc.validate_week)."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("cells"), list):
        abort(400, "Ожидается JSON вида {week, cells: [{project_id, work_type_id, date, hours}]}")
    ws = _week(data.get("week"))
    cells = {}
    try:
        for c in data["cells"]:
            key = (int(c["project_id"]), int(c["work_type_id"]), str(date.fromisoformat(c["date"])))
            cells[key] = float(c["hours"])
    except (KeyError, TypeError, ValueError):
        abort(400, "Неверная ячейка табеля: нужны project_id, work_type_id, date, hours")
    return jsonify(calc.validate_week(get_db(), g.user["id"], ws, cells, today()))


@bp.get("/reports/plan-fact")
@api_access("manager")
def plan_fact():
    """Показатели проектов: руководителю — только его проекты, администратору — все."""
    d1, d2 = _period()
    scope = None if g.user["role"] == "admin" else g.user["id"]
    return jsonify({"from": str(d1), "to": str(d2), "items": calc.project_stats(get_db(), d1, d2, manager_id=scope)})


@bp.get("/reports/utilization")
@api_access("manager")
def utilization():
    d1, d2 = _period()
    rows = calc.employee_stats(get_db(), d1, d2)
    return jsonify({"from": str(d1), "to": str(d2),
                    "items": [{k: r[k] for k in UTILIZATION_FIELDS} for r in rows]})
