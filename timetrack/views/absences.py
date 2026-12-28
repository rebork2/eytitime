"""Учёт отсутствий сотрудников (отпуск, больничный, командировка, отпуск без сохранения з/п)."""
from datetime import date

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from .. import calc
from ..auth import login_required
from ..db import audit, execute, query

bp = Blueprint("absences", __name__, url_prefix="/absences")


@bp.route("/", methods=["GET", "POST"])
@login_required
def index():
    is_admin = g.user["role"] == "admin"
    if request.method == "POST":
        if request.form.get("action") == "delete":
            if not is_admin:
                flash("Удалять записи может только администратор", "error")
            else:
                execute("DELETE FROM absences WHERE id = ?", (int(request.form["id"]),))
                audit("absence_delete", request.form["id"])
                flash("Запись удалена", "ok")
            return redirect(url_for(".index"))

        emp_id = int(request.form.get("employee_id") or g.user["id"]) if is_admin else g.user["id"]
        kind = request.form.get("kind")
        try:
            d1 = date.fromisoformat(request.form.get("date_from", ""))
            d2 = date.fromisoformat(request.form.get("date_to", ""))
        except ValueError:
            flash("Укажите корректные даты", "error")
            return redirect(url_for(".index"))
        if kind not in calc.ABSENCE_NAMES:
            flash("Неизвестный вид отсутствия", "error")
        elif d2 < d1:
            flash("Дата окончания раньше даты начала", "error")
        elif query("""SELECT 1 FROM absences WHERE employee_id = ? AND date_to >= ? AND date_from <= ?""",
                   (emp_id, str(d1), str(d2)), one=True):
            flash("Период пересекается с уже внесённым отсутствием", "error")
        else:
            execute("""INSERT INTO absences (employee_id, kind, date_from, date_to, comment, created_by)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (emp_id, kind, str(d1), str(d2), request.form.get("comment", "").strip()[:300] or None,
                     g.user["id"]))
            audit("absence_add", f"сотрудник {emp_id}, {kind}, {d1}–{d2}")
            flash("Отсутствие зарегистрировано", "ok")
        return redirect(url_for(".index"))

    sql = """SELECT a.*, e.full_name FROM absences a JOIN employees e ON e.id = a.employee_id"""
    rows = query(sql + " ORDER BY a.date_from DESC") if g.user["role"] != "employee" \
        else query(sql + " WHERE a.employee_id = ? ORDER BY a.date_from DESC", (g.user["id"],))
    employees = query("SELECT id, full_name FROM employees WHERE is_active = 1 ORDER BY full_name")
    return render_template("absences.html", rows=rows, employees=employees, kinds=calc.ABSENCE_NAMES,
                           is_admin=is_admin)
