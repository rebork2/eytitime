"""Согласование табелей руководителем проекта."""
from collections import OrderedDict

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from .. import calc
from ..auth import role_required
from ..db import audit, get_db, query

bp = Blueprint("approvals", __name__, url_prefix="/approvals")


@bp.route("/", methods=["GET", "POST"])
@role_required("manager")
def inbox():
    conn = get_db()
    # разделение обязанностей: свои записи согласовать нельзя
    scope_sql = " AND t.employee_id != ?" + ("" if g.user["role"] == "admin" else " AND p.manager_id = ?")
    scope = (g.user["id"],) if g.user["role"] == "admin" else (g.user["id"], g.user["id"])

    if request.method == "POST":
        ids = [int(i) for i in request.form.getlist("entry")]
        decision = request.form.get("decision")
        reason = request.form.get("reason", "").strip()[:300]
        if not ids:
            flash("Не выбрано ни одной записи", "error")
        elif decision == "reject" and not reason:
            flash("При отклонении укажите причину", "error")
        else:
            # проверяем, что записи относятся к проектам этого руководителя
            allowed = {r["id"] for r in query(
                f"""SELECT t.id FROM time_entries t JOIN projects p ON p.id = t.project_id
                    WHERE t.status = 'submitted' {scope_sql}""", scope)}
            ids = [i for i in ids if i in allowed]
            status = "approved" if decision == "approve" else "rejected"
            conn.executemany(
                """UPDATE time_entries SET status = ?, reviewed_by = ?, reviewed_at = datetime('now','localtime'),
                   reject_reason = ? WHERE id = ?""",
                [(status, g.user["id"], reason if status == "rejected" else None, i) for i in ids])
            conn.commit()
            audit("timesheet_" + status, f"записей: {len(ids)}")
            flash(f"{'Согласовано' if status == 'approved' else 'Отклонено'} записей: {len(ids)}", "ok")
        return redirect(url_for(".inbox"))

    rows = query(
        f"""SELECT t.*, e.full_name, p.code AS project_code, p.name AS project_name, w.name AS work_type
            FROM time_entries t JOIN employees e ON e.id = t.employee_id
            JOIN projects p ON p.id = t.project_id JOIN work_types w ON w.id = t.work_type_id
            WHERE t.status = 'submitted' {scope_sql}
            ORDER BY e.full_name, t.work_date, p.code""", scope)
    groups = OrderedDict()
    for r in rows:
        key = (r["employee_id"], str(calc.week_start(r["work_date"])))
        grp = groups.setdefault(key, {"name": r["full_name"], "week": calc.week_start(r["work_date"]),
                                      "entries": [], "total": 0.0})
        grp["entries"].append(r)
        grp["total"] += r["hours"]
    history = query(
        f"""SELECT t.work_date, t.hours, t.status, t.reviewed_at, t.reject_reason, e.full_name,
                   p.code AS project_code FROM time_entries t
            JOIN employees e ON e.id = t.employee_id JOIN projects p ON p.id = t.project_id
            WHERE t.status IN ('approved','rejected') AND t.reviewed_by = ?
            ORDER BY t.reviewed_at DESC LIMIT 15""", (g.user["id"],))
    return render_template("approvals.html", groups=list(groups.values()), history=history)
