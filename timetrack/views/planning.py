"""Планирование загрузки сотрудников по проектам на неделю."""
from datetime import timedelta

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from .. import calc, today
from ..auth import role_required
from ..db import audit, get_db, query

bp = Blueprint("planning", __name__, url_prefix="/planning")


def _editable_projects():
    sql = "SELECT id, code, name, manager_id FROM projects WHERE status = 'active'"
    if g.user["role"] == "admin":
        return query(sql + " ORDER BY code")
    return query(sql + " AND manager_id = ? ORDER BY code", (g.user["id"],))


@bp.route("/", methods=["GET", "POST"])
@role_required("manager")
def board():
    conn = get_db()
    raw = request.values.get("week")
    try:
        ws = calc.week_start(raw) if raw else calc.week_start(today())
    except ValueError:
        ws = calc.week_start(today())
    projects = _editable_projects()
    project_ids = {p["id"] for p in projects}
    employees = query("""SELECT e.id, e.full_name, e.rate_share, d.name AS dept FROM employees e
                         JOIN departments d ON d.id = e.department_id
                         WHERE e.is_active = 1 ORDER BY d.name, e.full_name""")

    if request.method == "POST":
        if request.form.get("action") == "copy":
            prev = ws - timedelta(weeks=1)
            n = 0
            for r in query("SELECT * FROM plan_entries WHERE week_start = ?", (str(prev),)):
                if r["project_id"] in project_ids:
                    n += conn.execute("""INSERT OR IGNORE INTO plan_entries
                                         (employee_id, project_id, week_start, hours, created_by)
                                         VALUES (?, ?, ?, ?, ?)""",
                                      (r["employee_id"], r["project_id"], str(ws), r["hours"], g.user["id"])).rowcount
            conn.commit()
            audit("plan_copy", f"{prev} -> {ws}, записей {n}")
            flash(f"Скопировано плановых записей: {n}", "ok")
            return redirect(url_for(".board", week=ws))

        changed = 0
        for name, value in request.form.items():
            if not name.startswith("p_"):
                continue
            _, emp, proj = name.split("_")
            emp, proj = int(emp), int(proj)
            if proj not in project_ids:
                continue                     # руководитель планирует только свои проекты
            try:
                hours = float(value.replace(",", ".")) if value.strip() else 0.0
            except ValueError:
                flash(f"Неверное значение «{value}»", "error")
                continue
            if not 0 <= hours <= 80:
                flash("Плановые часы должны быть в диапазоне 0–80 в неделю", "error")
                continue
            if hours > 0:
                conn.execute("""INSERT INTO plan_entries (employee_id, project_id, week_start, hours, created_by)
                                VALUES (?, ?, ?, ?, ?)
                                ON CONFLICT (employee_id, project_id, week_start)
                                DO UPDATE SET hours = excluded.hours, created_by = excluded.created_by""",
                             (emp, proj, str(ws), hours, g.user["id"]))
            else:
                conn.execute("DELETE FROM plan_entries WHERE employee_id=? AND project_id=? AND week_start=?",
                             (emp, proj, str(ws)))
            changed += 1
        conn.commit()
        audit("plan_save", f"неделя {ws}")
        flash("План сохранён", "ok")
        return redirect(url_for(".board", week=ws))

    # ---- сводная сетка загрузки на 5 недель вперёд (все проекты)
    weeks = [ws + timedelta(weeks=i) for i in range(5)]
    totals = {(r["employee_id"], r["week_start"]): r["h"] for r in query(
        """SELECT employee_id, week_start, SUM(hours) AS h FROM plan_entries
           WHERE week_start BETWEEN ? AND ? GROUP BY employee_id, week_start""",
        (str(weeks[0]), str(weeks[-1])))}
    grid = []
    for e in employees:
        cells = []
        for w in weeks:
            avail = calc.available_hours(conn, e["id"], w, w + timedelta(days=6), e["rate_share"])["available"]
            planned = totals.get((e["id"], str(w)), 0)
            load = planned / avail if avail else (1.5 if planned else 0)
            cells.append({"planned": planned, "available": avail, "status": calc.classify_load(load)
                          if planned else "empty"})
        grid.append({"emp": e, "cells": cells})

    current = {(r["employee_id"], r["project_id"]): r["hours"]
               for r in query("SELECT * FROM plan_entries WHERE week_start = ?", (str(ws),))}
    return render_template("planning.html", ws=ws, weeks=weeks, grid=grid, employees=employees,
                           projects=projects, current=current, week_end=ws + timedelta(days=6),
                           prev_week=ws - timedelta(weeks=1), next_week=ws + timedelta(weeks=1))
