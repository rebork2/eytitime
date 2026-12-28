"""Экран импорта фактических трудозатрат из выгрузки корпоративного Таймшита."""
from flask import Blueprint, flash, g, redirect, render_template, request, send_file, url_for

from .. import importer, today
from ..auth import role_required
from ..db import audit, get_db, query

bp = Blueprint("imports", __name__, url_prefix="/import")


@bp.route("/", methods=["GET", "POST"])
@role_required("manager")
def upload():
    errors, result = [], None
    if request.method == "POST":
        file = request.files.get("file")
        if not file or not file.filename:
            flash("Выберите файл для загрузки", "error")
            return redirect(url_for(".upload"))
        conn = get_db()
        allowed = None
        if g.user["role"] != "admin":           # руководитель загружает данные только по своим проектам
            allowed = {r["id"] for r in query("SELECT id FROM projects WHERE manager_id = ?", (g.user["id"],))}
        try:
            rows = importer.read_rows(file.filename, file.read())
            checked = importer.validate(conn, rows, allowed, today=today())
        except importer.ImportError_ as exc:
            errors = [str(exc)]
        else:
            errors = checked["errors"]
            if not errors:
                result = importer.save(conn, checked["entries"], g.user["id"], allowed, today())
                result["rows"] = len(rows)
                audit("import_timesheet", f"{file.filename}: строк {len(rows)}, добавлено {result['created']}, "
                                          f"обновлено {result['updated']}, пропущено {result['skipped']}, "
                                          f"удалено {len(result['removed'])}")
        if errors:
            audit("import_rejected", f"{file.filename}: ошибок {len(errors)}")
    history = query("""SELECT a.ts, a.details, e.full_name FROM audit_log a LEFT JOIN employees e ON e.id = a.user_id
                       WHERE a.action = 'import_timesheet' ORDER BY a.id DESC LIMIT 10""")
    return render_template("import.html", errors=errors, result=result, history=history)


@bp.route("/template.xlsx")
@role_required("manager")
def template():
    return send_file(importer.template(), as_attachment=True, download_name="Шаблон_импорта_трудозатрат.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
