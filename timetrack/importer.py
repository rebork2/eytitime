"""Импорт фактических трудозатрат из выгрузки корпоративного Таймшита.

Поддерживаемые форматы: Microsoft Excel (.xlsx) и CSV (разделитель «;» или «,»,
кодировка UTF-8 или Windows-1251). Первая строка — заголовки столбцов.

Обязательные столбцы: «Табельный номер», «Дата», «Шифр проекта», «Часы».
Необязательные: «Вид работ» (код из справочника видов работ), «Комментарий».

Импорт выполняется по принципу «всё или ничего»: если хотя бы одна строка
содержит ошибку, ни одна запись не сохраняется, а пользователю выводится
перечень ошибок с номерами строк.

Часы за будущие дни не принимаются. Повторная выгрузка заменяет прежнюю: загруженные
ранее записи сотрудника за период файла, которых в новой выгрузке нет, удаляются.
"""
import csv
import io
from datetime import date, datetime

from openpyxl import Workbook, load_workbook

from . import calc

COLUMNS = {                       # заголовок в файле -> внутреннее имя поля
    "табельный номер": "tab", "таб. номер": "tab", "табельный №": "tab",
    "дата": "date",
    "шифр проекта": "project", "код проекта": "project", "проект": "project",
    "часы": "hours", "часов": "hours",
    "вид работ": "work_type",
    "комментарий": "comment",
}
REQUIRED = ("tab", "date", "project", "hours")
MAX_ROWS = 20000


class ImportError_(Exception):
    """Ошибка структуры файла (не удаётся прочитать заголовки или формат)."""


def _norm(text) -> str:
    return " ".join(str(text or "").strip().lower().replace("ё", "е").split())


def read_rows(filename: str, data: bytes) -> list:
    """Читает файл и возвращает список строк-словарей {поле: значение, '_line': номер строки}."""
    name = filename.lower()
    if name.endswith(".xlsx"):
        try:
            ws = load_workbook(io.BytesIO(data), read_only=True, data_only=True).active
        except Exception as exc:                       # повреждённый или не-Excel файл
            raise ImportError_(f"Не удалось открыть файл Excel: {exc}") from exc
        raw = list(ws.iter_rows(values_only=True))
    elif name.endswith(".csv"):
        for enc in ("utf-8-sig", "cp1251"):
            try:
                text = data.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            raise ImportError_("Не удалось определить кодировку CSV-файла")
        delimiter = ";" if text.split("\n", 1)[0].count(";") >= text.split("\n", 1)[0].count(",") else ","
        raw = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    else:
        raise ImportError_("Поддерживаются только файлы .xlsx и .csv")

    raw = [r for r in raw if r and any(c not in (None, "") for c in r)]
    if not raw:
        raise ImportError_("Файл пуст")
    header = [COLUMNS.get(_norm(h)) for h in raw[0]]
    missing = [f for f in REQUIRED if f not in header]
    if missing:
        names = {"tab": "Табельный номер", "date": "Дата", "project": "Шифр проекта", "hours": "Часы"}
        raise ImportError_("В файле нет обязательных столбцов: " + ", ".join(names[m] for m in missing))
    if len(raw) - 1 > MAX_ROWS:
        raise ImportError_(f"Слишком много строк (более {MAX_ROWS})")

    rows = []
    for i, values in enumerate(raw[1:], start=2):
        row = {"_line": i}
        for key, value in zip(header, values):
            if key:
                row[key] = value
        rows.append(row)
    return rows


def parse_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d.%m.%y", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"неверная дата «{text}»")


def parse_hours(value) -> float:
    if isinstance(value, (int, float)):
        return round(float(value), 2)
    text = str(value or "").strip().lower().replace(",", ".").rstrip("ч").strip()
    if ":" in text:
        hh, mm = text.split(":", 1)
        return round(int(hh) + int(mm) / 60, 2)
    return round(float(text), 2)


def validate(conn, rows: list, allowed_projects=None, default_work_type="DEV", today=None) -> dict:
    """Проверяет строки по справочникам. Возвращает {'entries': [...], 'errors': [...]}.

    allowed_projects — множество id проектов, по которым пользователю разрешён импорт
    (None — все проекты, для администратора).
    """
    today = today or date.today()
    emps = {r["tab_number"]: r["id"] for r in conn.execute("SELECT id, tab_number FROM employees")}
    projs = {r["code"].upper(): r["id"] for r in conn.execute("SELECT id, code FROM projects")}
    wts = {r["code"].upper(): r["id"] for r in conn.execute("SELECT id, code FROM work_types")}
    errors, entries, seen = [], [], {}
    for row in rows:
        line = row["_line"]
        problems = []
        raw_tab = row.get("tab")
        if isinstance(raw_tab, (int, float)):                 # Excel превращает «0007» в число 7
            tab = str(int(raw_tab))
        else:
            tab = str(raw_tab or "").strip()
        if tab.isdigit():
            tab = tab.zfill(4)
        emp_id = emps.get(tab)
        if emp_id is None:
            problems.append(f"сотрудник с табельным номером «{tab}» не найден")
        proj_code = str(row.get("project") or "").strip().upper()
        proj_id = projs.get(proj_code)
        if proj_id is None:
            problems.append(f"проект «{proj_code}» не найден")
        elif allowed_projects is not None and proj_id not in allowed_projects:
            problems.append(f"проект «{proj_code}» не относится к вашим проектам")
        wt_code = str(row.get("work_type") or default_work_type).strip().upper()
        wt_id = wts.get(wt_code)
        if wt_id is None:
            problems.append(f"вид работ «{wt_code}» не найден")
        try:
            day = parse_date(row.get("date"))
            if day > today:
                problems.append(f"дата {day:%d.%m.%Y} ещё не наступила, загружаются только отработанные дни")
        except ValueError as exc:
            problems.append(str(exc))
            day = None
        try:
            hours = parse_hours(row.get("hours"))
            if not 0 < hours <= 24:
                problems.append(f"часы должны быть больше 0 и не более 24 (указано {hours:g})")
        except (ValueError, TypeError):
            problems.append(f"неверное количество часов «{row.get('hours')}»")
            hours = None
        if not problems:
            key = (emp_id, proj_id, wt_id, day.isoformat())
            if key in seen:
                problems.append(f"повтор строки {seen[key]} (тот же сотрудник, проект, вид работ и дата)")
            seen[key] = line
        if problems:
            errors.append(f"Строка {line}: " + "; ".join(problems))
        else:
            entries.append({"tab": tab, "employee_id": emp_id, "project_id": proj_id, "work_type_id": wt_id,
                            "work_date": day.isoformat(), "hours": hours,
                            "comment": (str(row.get("comment")).strip()[:500] if row.get("comment") else None)})
    per_day = {}
    for e in entries:
        k = (e["tab"], e["work_date"])
        per_day[k] = per_day.get(k, 0) + e["hours"]
    for (tab, day), total in per_day.items():
        if total > 24:
            errors.append(f"Табельный номер {tab}, {day}: сумма часов за день {total:g} больше 24")
    return {"entries": entries, "errors": errors}


def _fmt(hours) -> str:
    return f"{hours:g}".replace(".", ",")


def _remove_missing(conn, entries: list, allowed_projects=None) -> list:
    """Удаляет ранее импортированные записи, которых нет в новой выгрузке.

    Затрагиваются только сотрудники из файла, период от первой до последней даты файла
    и проекты, доступные загружающему. Записи, введённые вручную, не удаляются.
    """
    if not entries:
        return []
    keys = {(e["employee_id"], e["project_id"], e["work_type_id"], e["work_date"]) for e in entries}
    employees = {e["employee_id"] for e in entries}
    days = [e["work_date"] for e in entries]
    rows = conn.execute("""SELECT t.id, t.employee_id, t.project_id, t.work_type_id, t.work_date, t.hours,
                                  e.full_name, p.code AS project
                           FROM time_entries t JOIN employees e ON e.id = t.employee_id
                           JOIN projects p ON p.id = t.project_id
                           WHERE t.source = 'import' AND t.work_date BETWEEN ? AND ?
                           ORDER BY e.full_name, t.work_date, p.code""", (min(days), max(days))).fetchall()
    removed = [r for r in rows if r["employee_id"] in employees
               and (allowed_projects is None or r["project_id"] in allowed_projects)
               and (r["employee_id"], r["project_id"], r["work_type_id"], r["work_date"]) not in keys]
    conn.executemany("DELETE FROM time_entries WHERE id = ?", [(r["id"],) for r in removed])
    return [f"{r['full_name']}, {calc.to_date(r['work_date']):%d.%m.%Y}, {r['project']}: {_fmt(r['hours'])} ч"
            for r in removed]


def _warnings(conn, entries: list, today) -> list:
    """Незавершённая неделя и дни, где вместе с записями не из файла часов больше нормы."""
    result = []
    if any(calc.week_start(e["work_date"]) == calc.week_start(today) for e in entries):
        result.append("В файле есть часы за текущую неделю. Когда она завершится и будет согласована, "
                      "загрузите выгрузку ещё раз")
    keys = {(e["employee_id"], e["project_id"], e["work_type_id"], e["work_date"]) for e in entries}
    for emp_id, day in sorted({(e["employee_id"], e["work_date"]) for e in entries}):
        rows = conn.execute("""SELECT project_id, work_type_id, hours FROM time_entries
                               WHERE employee_id = ? AND work_date = ? AND status != 'rejected'""",
                            (emp_id, day)).fetchall()
        other = sum(r["hours"] for r in rows if (emp_id, r["project_id"], r["work_type_id"], day) not in keys)
        total = sum(r["hours"] for r in rows)
        emp = conn.execute("SELECT full_name, rate_share FROM employees WHERE id = ?", (emp_id,)).fetchone()
        norm = calc.norm_hours(conn, day, day, emp["rate_share"])
        if other and total > norm:
            result.append(f"{emp['full_name']}, {calc.to_date(day):%d.%m.%Y}: всего {_fmt(total)} ч при норме {_fmt(norm)} ч, "
                          f"из них {_fmt(other)} ч не из этого файла. Проверьте, нет ли повтора")
    return result


def save(conn, entries: list, user_id: int, allowed_projects=None, today=None) -> dict:
    """Сохраняет проверенные записи. Импортированные записи считаются согласованными
    (они уже прошли согласование в корпоративном Таймшите). Записи, введённые вручную,
    не перезаписываются. Прежние импортированные записи, которых нет в файле, удаляются."""
    removed = _remove_missing(conn, entries, allowed_projects)
    created = updated = skipped = 0
    for e in entries:
        old = conn.execute("""SELECT id, source FROM time_entries WHERE employee_id = ? AND project_id = ?
                              AND work_type_id = ? AND work_date = ?""",
                           (e["employee_id"], e["project_id"], e["work_type_id"], e["work_date"])).fetchone()
        if old is None:
            conn.execute("""INSERT INTO time_entries (employee_id, project_id, work_type_id, work_date, hours,
                            comment, status, reviewed_by, reviewed_at, source)
                            VALUES (?, ?, ?, ?, ?, ?, 'approved', ?, datetime('now','localtime'), 'import')""",
                         (e["employee_id"], e["project_id"], e["work_type_id"], e["work_date"], e["hours"],
                          e["comment"], user_id))
            created += 1
        elif old["source"] == "import":
            conn.execute("UPDATE time_entries SET hours = ?, comment = ? WHERE id = ?",
                         (e["hours"], e["comment"], old["id"]))
            updated += 1
        else:
            skipped += 1
    conn.commit()
    return {"created": created, "updated": updated, "skipped": skipped, "removed": removed,
            "warnings": _warnings(conn, entries, today or date.today())}


def template() -> io.BytesIO:
    """Шаблон файла для импорта."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Трудозатраты"
    ws.append(["Табельный номер", "Дата", "Шифр проекта", "Часы", "Вид работ", "Комментарий"])
    ws.append(["0005", date.today().strftime("%d.%m.%Y"), "PRJ-2026-011", 8, "ANL", "Пример строки"])
    for col, width in zip("ABCDEF", (17, 12, 16, 8, 11, 40)):
        ws.column_dimensions[col].width = width
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf
