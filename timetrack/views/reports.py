"""Отчёты: план/факт по проектам, загрузка сотрудников, выгрузки в Excel, журнал аудита."""
from datetime import date

from flask import Blueprint, g, render_template, request, send_file

from .. import calc, export, today
from ..auth import role_required
from ..db import audit, get_db, query

bp = Blueprint("reports", __name__, url_prefix="/reports")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _period():
    """Период отчёта: параметры from/to, по умолчанию — текущий месяц."""
    m1, m2 = calc.month_bounds(today().year, today().month)
    try:
        d1 = date.fromisoformat(request.args["from"]) if request.args.get("from") else m1
        d2 = date.fromisoformat(request.args["to"]) if request.args.get("to") else m2
    except ValueError:
        d1, d2 = m1, m2
    return (d1, d2) if d1 <= d2 else (d2, d1)


def _manager_scope():
    return None if g.user["role"] == "admin" else g.user["id"]


@bp.route("/plan-fact")
@role_required("manager")
def plan_fact():
    d1, d2 = _period()
    rows = calc.project_stats(get_db(), d1, d2, manager_id=_manager_scope())
    totals = {k: sum(r[k] for r in rows) for k in ("plan", "fact", "revenue", "cost", "margin")}
    return render_template("report_plan_fact.html", rows=rows, totals=totals, d1=d1, d2=d2)


@bp.route("/utilization")
@role_required("manager")
def utilization():
    d1, d2 = _period()
    rows = calc.employee_stats(get_db(), d1, d2)
    fact = sum(r["fact"] for r in rows)
    avail = sum(r["available"] for r in rows)
    summary = {"fact": fact, "available": avail, "utilization": fact / avail if avail else 0,
               "billable": sum(r["billable"] for r in rows), "overtime": sum(r["overtime"] for r in rows),
               "over": sum(r["load_status"] == "overload" for r in rows),
               "under": sum(r["load_status"] == "underload" for r in rows)}
    return render_template("report_utilization.html", rows=rows, summary=summary, d1=d1, d2=d2)


@bp.route("/export/<kind>.xlsx")
@role_required("manager")
def export_xlsx(kind):
    d1, d2 = _period()
    conn = get_db()
    if kind == "t13":
        buf, title = export.timesheet_t13(conn, d1, d2), "Табель"
    elif kind == "plan-fact":
        buf, title = export.plan_fact(conn, d1, d2, _manager_scope()), "План-факт"
    elif kind == "utilization":
        buf, title = export.utilization(conn, d1, d2), "Загрузка"
    else:
        return ("Неизвестный отчёт", 404)
    audit("export", f"{kind} {d1}–{d2}")
    return send_file(buf, mimetype=XLSX, as_attachment=True,
                     download_name=f"{title}_{d1:%Y%m%d}-{d2:%Y%m%d}.xlsx")


@bp.route("/audit")
@role_required("admin")
def audit_log():
    rows = query("""SELECT a.*, e.full_name FROM audit_log a LEFT JOIN employees e ON e.id = a.user_id
                    ORDER BY a.id DESC LIMIT 300""")
    return render_template("audit.html", rows=rows)
