"""Формирование результатных документов в формате Microsoft Excel (.xlsx).

* табель учёта рабочего времени (по мотивам унифицированной формы Т-13);
* отчёт «План/факт по проектам»;
* отчёт «Загрузка сотрудников».
"""
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from . import calc

ORG = "ООО «ЭйТи Консалтинг»"
THIN = Side(style="thin", color="999999")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
HEAD_FILL = PatternFill("solid", fgColor="DDE6F0")
WEEKEND_FILL = PatternFill("solid", fgColor="F2F2F2")
ABSENCE_CODES = {"OT": "ОТ", "B": "Б", "K": "К", "DO": "ДО"}


def _header(ws, row, titles, widths=None):
    for col, title in enumerate(titles, start=1):
        c = ws.cell(row=row, column=col, value=title)
        c.font = Font(bold=True)
        c.fill = HEAD_FILL
        c.border = BORDER
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        if widths:
            ws.column_dimensions[get_column_letter(col)].width = widths[col - 1]


def _save(wb) -> BytesIO:
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def timesheet_t13(conn, d1, d2) -> BytesIO:
    """Табель учёта рабочего времени за период (обычно — месяц).

    В ячейке дня — код явки по форме Т-13 и количество часов:
    Я — явка, В — выходной, ОТ — отпуск, Б — болезнь, К — командировка,
    ДО — отпуск без сохранения заработной платы.
    """
    days = list(calc.days_between(d1, d2))
    cal = calc.load_calendar(conn, d1, d2)
    employees = conn.execute(
        """SELECT e.id, e.tab_number, e.full_name, p.name AS position FROM employees e
           JOIN positions p ON p.id = e.position_id WHERE e.is_active = 1 ORDER BY e.full_name""").fetchall()
    facts = {}
    for r in conn.execute("""SELECT employee_id, work_date, SUM(hours) AS h FROM time_entries
                             WHERE work_date BETWEEN ? AND ? AND status != 'rejected'
                             GROUP BY employee_id, work_date""", (str(d1), str(d2))):
        facts[(r["employee_id"], r["work_date"])] = r["h"]

    wb = Workbook()
    ws = wb.active
    ws.title = "Табель"
    ws["A1"] = ORG
    ws["A1"].font = Font(bold=True, size=12)
    ws["A2"] = f"ТАБЕЛЬ УЧЁТА РАБОЧЕГО ВРЕМЕНИ за период с {d1:%d.%m.%Y} по {d2:%d.%m.%Y}"
    ws["A2"].font = Font(bold=True, size=12)
    titles = ["№", "Табельный №", "ФИО", "Должность"] + [d.strftime("%d") for d in days] + \
             ["Дней явок", "Часов", "Дней отсутствия"]
    _header(ws, 4, titles, [5, 11, 30, 22] + [5.5] * len(days) + [9, 9, 11])
    for i, d in enumerate(days, start=5):
        if cal[d.isoformat()] == 0:
            ws.cell(row=4, column=i).fill = WEEKEND_FILL

    row = 5
    for n, e in enumerate(employees, start=1):
        absent = calc.absence_map(conn, e["id"], d1, d2)
        ws.cell(row=row, column=1, value=n)
        ws.cell(row=row, column=2, value=e["tab_number"])
        ws.cell(row=row, column=3, value=e["full_name"])
        ws.cell(row=row, column=4, value=e["position"])
        worked_days, hours_total, absent_days = 0, 0.0, 0
        for i, d in enumerate(days, start=5):
            key = d.isoformat()
            h = facts.get((e["id"], key), 0)
            if key in absent:
                text = ABSENCE_CODES[absent[key]]
                absent_days += cal[key] > 0
            elif h:
                text = f"Я {h:g}".replace(".", ",")
                worked_days += 1
                hours_total += h
            elif cal[key] == 0:
                text = "В"
            else:
                text = "—"
            c = ws.cell(row=row, column=i, value=text)
            c.alignment = Alignment(horizontal="center", wrap_text=True)
            if cal[key] == 0:
                c.fill = WEEKEND_FILL
        base = 5 + len(days)
        ws.cell(row=row, column=base, value=worked_days)
        ws.cell(row=row, column=base + 1, value=round(hours_total, 2))
        ws.cell(row=row, column=base + 2, value=absent_days)
        for col in range(1, base + 3):
            ws.cell(row=row, column=col).border = BORDER
        row += 1

    row += 1
    ws.cell(row=row, column=3, value="Условные обозначения: Я — явка (часы), В — выходной, ОТ — отпуск, "
                                     "Б — болезнь, К — командировка, ДО — отпуск без сохранения з/п")
    ws.cell(row=row + 2, column=3, value="Ответственное лицо ____________________")
    ws.freeze_panes = "E5"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    return _save(wb)


def plan_fact(conn, d1, d2, manager_id=None) -> BytesIO:
    rows = calc.project_stats(conn, d1, d2, manager_id=manager_id)
    wb = Workbook()
    ws = wb.active
    ws.title = "План-факт"
    ws["A1"] = f"{ORG}. Отчёт «План/факт по проектам» за {d1:%d.%m.%Y} – {d2:%d.%m.%Y}"
    ws["A1"].font = Font(bold=True, size=12)
    _header(ws, 3, ["Шифр", "Проект", "Клиент", "Руководитель", "План, ч", "Факт, ч", "Отклонение",
                    "Бюджет, ч", "Израсходовано, ч", "Освоение бюджета", "Выручка, ₽", "Себестоимость, ₽",
                    "Маржа, ₽", "Рентабельность", "Признаки риска"],
            [14, 34, 24, 24, 9, 9, 11, 10, 13, 11, 13, 14, 13, 13, 28])
    for i, r in enumerate(rows, start=4):
        vals = [r["code"], r["name"], r["client"], r["manager"], r["plan"], r["fact"], r["deviation"],
                r["budget_hours"], r["spent_total"], r["budget_used"], r["revenue"], r["cost"], r["margin"],
                r["margin_pct"], ", ".join(r["risk"])]
        for col, v in enumerate(vals, start=1):
            c = ws.cell(row=i, column=col, value=v)
            c.border = BORDER
            if col in (7, 10, 14):
                c.number_format = "0%"
            elif col in (11, 12, 13):
                c.number_format = "# ##0"
    total = len(rows) + 4
    ws.cell(row=total, column=1, value="ИТОГО").font = Font(bold=True)
    for col in (5, 6, 11, 12, 13):
        L = get_column_letter(col)
        c = ws.cell(row=total, column=col, value=f"=SUM({L}4:{L}{total - 1})")
        c.font = Font(bold=True)
        c.number_format = "# ##0"
    return _save(wb)


def utilization(conn, d1, d2) -> BytesIO:
    rows = calc.employee_stats(conn, d1, d2)
    wb = Workbook()
    ws = wb.active
    ws.title = "Загрузка"
    ws["A1"] = f"{ORG}. Отчёт «Загрузка сотрудников» за {d1:%d.%m.%Y} – {d2:%d.%m.%Y}"
    ws["A1"].font = Font(bold=True, size=12)
    _header(ws, 3, ["Таб. №", "ФИО", "Подразделение", "Норма, ч", "Отсутствия, ч", "Фонд, ч", "План, ч",
                    "Факт, ч", "Оплачиваемые, ч", "Загрузка", "Доля оплачиваемых", "Выполнение плана",
                    "Переработка, ч", "Себестоимость, ₽"],
            [9, 30, 24, 9, 12, 9, 9, 9, 13, 10, 13, 12, 12, 14])
    for i, r in enumerate(rows, start=4):
        vals = [r["tab_number"], r["full_name"], r["dept"], r["norm"], r["absent"], r["available"], r["plan"],
                r["fact"], r["billable"], r["utilization"], r["billability"], r["plan_done"], r["overtime"],
                r["cost"]]
        for col, v in enumerate(vals, start=1):
            c = ws.cell(row=i, column=col, value=v)
            c.border = BORDER
            if col in (10, 11, 12):
                c.number_format = "0%"
            if col == 14:
                c.number_format = "# ##0"
    return _save(wb)
