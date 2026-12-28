"""Недельный табель: ввод фактических трудозатрат сотрудником."""
import re
from datetime import timedelta

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from .. import WEEKDAYS, calc, today
from ..auth import login_required
from ..db import audit, get_db, query

bp = Blueprint("timesheet", __name__, url_prefix="/timesheet")

CELL_RE = re.compile(r"^h_(\d+)_(\d+)_(\d{4}-\d{2}-\d{2})$")
LOCKED = ("submitted", "approved")


def _week_from_request():
    raw = request.values.get("week")
    try:
        return calc.week_start(raw) if raw else calc.week_start(today())
    except ValueError:
        return calc.week_start(today())


def _parse_hours(text: str) -> float:
    text = (text or "").strip().replace(",", ".")
    if not text:
        return 0.0
    if ":" in text:                               # формат «7:30»
        hh, mm = text.split(":", 1)
        return round(int(hh) + int(mm) / 60, 2)
    return round(float(text), 2)


@bp.route("/", methods=["GET", "POST"])
@login_required
def week():
    conn = get_db()
    emp_id = g.user["id"]
    ws = _week_from_request()
    we = ws + timedelta(days=6)
    days = [ws + timedelta(days=i) for i in range(7)]

    existing = query(
        """SELECT t.*, p.code AS project_code, p.name AS project_name, w.name AS work_type_name
           FROM time_entries t JOIN projects p ON p.id = t.project_id
           JOIN work_types w ON w.id = t.work_type_id
           WHERE t.employee_id = ? AND t.work_date BETWEEN ? AND ?""", (emp_id, str(ws), str(we)))
    by_key = {(r["project_id"], r["work_type_id"], r["work_date"]): r for r in existing}

    if request.method == "POST":
        action = request.form.get("action", "save")
        cells, bad = {}, []
        for name, value in request.form.items():
            m = CELL_RE.match(name)
            if not m:
                continue
            key = (int(m.group(1)), int(m.group(2)), m.group(3))
            if key in by_key and by_key[key]["status"] in LOCKED:
                continue                       # согласованные/отправленные ячейки не меняются
            try:
                cells[key] = _parse_hours(value)
            except ValueError:
                bad.append(f"{key[2]}: «{value}» — не число")
        # для проверки суточных лимитов учитываем и заблокированные ячейки
        check = dict(cells)
        for key, r in by_key.items():
            if r["status"] in LOCKED:
                check[key] = r["hours"]
        result = calc.validate_week(conn, emp_id, ws, check, today())
        result["errors"] = bad + result["errors"]
        if result["errors"]:
            for e in result["errors"]:
                flash(e, "error")
            return redirect(url_for(".week", week=ws))

        saved = 0
        for (proj, wt, day), hours in cells.items():
            old = by_key.get((proj, wt, day))
            if hours > 0:
                conn.execute(
                    """INSERT INTO time_entries (employee_id, project_id, work_type_id, work_date, hours, status)
                       VALUES (?, ?, ?, ?, ?, 'draft')
                       ON CONFLICT (employee_id, project_id, work_type_id, work_date)
                       DO UPDATE SET hours = excluded.hours, status = 'draft', reject_reason = NULL""",
                    (emp_id, proj, wt, day, hours))
                saved += 1
            elif old is not None:
                conn.execute("DELETE FROM time_entries WHERE id = ?", (old["id"],))
        comment_rows = {k[:2] for k in cells}
        for proj, wt in comment_rows:
            comment = request.form.get(f"c_{proj}_{wt}", "").strip()[:500]
            conn.execute("""UPDATE time_entries SET comment = ? WHERE employee_id = ? AND project_id = ?
                            AND work_type_id = ? AND work_date BETWEEN ? AND ? AND status = 'draft'""",
                         (comment or None, emp_id, proj, wt, str(ws), str(we)))
        if action == "submit":
            n = conn.execute("""UPDATE time_entries SET status = 'submitted' WHERE employee_id = ?
                                AND work_date BETWEEN ? AND ? AND status = 'draft'""",
                             (emp_id, str(ws), str(we))).rowcount
            flash(f"Табель отправлен на согласование ({n} записей)", "ok")
        else:
            flash("Черновик табеля сохранён", "ok")
        conn.commit()
        audit("timesheet_" + action, f"неделя {ws}, ячеек {saved}")
        for w in result["warnings"]:
            flash(w, "warn")
        return redirect(url_for(".week", week=ws))

    # ---------- формирование строк табеля: проект × вид работ
    rows = {}
    for r in existing:
        key = (r["project_id"], r["work_type_id"])
        row = rows.setdefault(key, {"project_id": key[0], "work_type_id": key[1],
                                    "project": f'{r["project_code"]} {r["project_name"]}',
                                    "work_type": r["work_type_name"], "cells": {}, "comment": r["comment"]})
        row["cells"][r["work_date"]] = r
    plan = query("""SELECT pe.project_id, pe.hours, p.code, p.name FROM plan_entries pe
                    JOIN projects p ON p.id = pe.project_id
                    WHERE pe.employee_id = ? AND pe.week_start = ?""", (emp_id, str(ws)))
    plan_by_project = {p["project_id"]: p["hours"] for p in plan}
    default_wt = query("SELECT id, name FROM work_types WHERE code = 'DEV'", one=True) \
        or query("SELECT id, name FROM work_types ORDER BY id LIMIT 1", one=True)
    for p in plan:                       # запланированные проекты без фактов — пустые строки
        if not any(k[0] == p["project_id"] for k in rows):
            rows[(p["project_id"], default_wt["id"])] = {
                "project_id": p["project_id"], "work_type_id": default_wt["id"],
                "project": f'{p["code"]} {p["name"]}', "work_type": default_wt["name"],
                "cells": {}, "comment": None}

    calendar = calc.load_calendar(conn, ws, we)
    absences = calc.absence_map(conn, emp_id, ws, we)
    fund = calc.available_hours(conn, emp_id, ws, we, g.user["rate_share"])
    statuses = {r["status"] for r in existing}
    projects = query("SELECT id, code, name FROM projects WHERE status = 'active' ORDER BY code")
    work_types = query("SELECT id, name FROM work_types ORDER BY name")

    ordered = sorted(rows.values(), key=lambda r: (r["project"], r["work_type"]))
    seen = set()
    for r in ordered:                    # плановые часы показываем в первой строке проекта
        r["show_plan"] = r["project_id"] not in seen
        seen.add(r["project_id"])
    return render_template(
        "timesheet.html", ws=ws, days=days, weekdays=WEEKDAYS, rows=ordered,
        plan_by_project=plan_by_project, calendar=calendar, absences=absences,
        absence_names=calc.ABSENCE_NAMES, fund=fund, statuses=statuses,
        projects=projects, work_types=work_types, today=today(),
        prev_week=ws - timedelta(weeks=1), next_week=ws + timedelta(weeks=1))
