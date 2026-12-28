"""Главная панель (дашборд) — сводка по пользователю и его проектам."""
from datetime import timedelta

from flask import Blueprint, g, render_template

from .. import calc, today
from ..auth import login_required
from ..db import get_db, query

bp = Blueprint("main", __name__)


@bp.route("/")
@login_required
def dashboard():
    conn = get_db()
    now = today()
    ws = calc.week_start(now)
    m1, m2 = calc.month_bounds(now.year, now.month)

    me = calc.employee_stats(conn, m1, m2, [g.user["id"]])[0]
    week_fact = query("SELECT COALESCE(SUM(hours),0) AS h FROM time_entries "
                      "WHERE employee_id=? AND work_date BETWEEN ? AND ?",
                      (g.user["id"], str(ws), str(ws + timedelta(days=6))), one=True)["h"]
    week_norm = calc.available_hours(conn, g.user["id"], ws, ws + timedelta(days=6), g.user["rate_share"])
    drafts = query("SELECT COUNT(*) AS n FROM time_entries WHERE employee_id=? AND status='draft'",
                   (g.user["id"],), one=True)["n"]
    rejected = query("""SELECT t.work_date, t.hours, t.reject_reason, p.code
                        FROM time_entries t JOIN projects p ON p.id = t.project_id
                        WHERE t.employee_id = ? AND t.status = 'rejected'
                        ORDER BY t.work_date DESC LIMIT 5""", (g.user["id"],))

    # фактические часы по дням последних 4 недель — для графика
    start = ws - timedelta(weeks=3)
    rows = query("SELECT work_date, SUM(hours) AS h FROM time_entries WHERE employee_id=? "
                 "AND work_date BETWEEN ? AND ? GROUP BY work_date",
                 (g.user["id"], str(start), str(ws + timedelta(days=6))))
    by_day = {r["work_date"]: r["h"] for r in rows}
    weeks_chart = []
    for i in range(4):
        w = start + timedelta(weeks=i)
        fact = sum(by_day.get(str(w + timedelta(days=k)), 0) for k in range(7))
        norm = calc.available_hours(conn, g.user["id"], w, w + timedelta(days=6), g.user["rate_share"])["available"]
        weeks_chart.append({"label": w.strftime("%d.%m"), "fact": fact, "norm": norm})

    projects, pending, team = [], 0, []
    if g.user["role"] in ("manager", "admin"):
        mgr = None if g.user["role"] == "admin" else g.user["id"]
        projects = calc.project_stats(conn, m1, m2, manager_id=mgr)
        pending_sql = ("SELECT COUNT(DISTINCT t.employee_id || t.work_date) AS n FROM time_entries t "
                       "JOIN projects p ON p.id = t.project_id WHERE t.status = 'submitted' AND t.employee_id != ?")
        pending = query(pending_sql + ("" if mgr is None else " AND p.manager_id = ?"),
                        (g.user["id"],) if mgr is None else (g.user["id"], mgr), one=True)["n"]
        team = calc.employee_stats(conn, m1, m2)

    return render_template("dashboard.html", me=me, week_fact=week_fact, week_norm=week_norm,
                           drafts=drafts, rejected=rejected, weeks_chart=weeks_chart,
                           projects=projects, pending=pending, team=team, month_start=m1)
