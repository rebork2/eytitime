"""Заполнение базы: производственный календарь и демонстрационные данные
ООО «ЭйТи Консалтинг» (данные условные, генерируются относительно текущей даты).
"""
import random
from datetime import date, timedelta

from . import calc
from .auth import hash_password

DEMO_PASSWORD = "demo1234"

# ------------------------------------------------ производственный календарь
# Нерабочие праздничные дни (ст. 112 ТК РФ)
FIXED_HOLIDAYS = [(1, d) for d in range(1, 9)] + [(2, 23), (3, 8), (5, 1), (5, 9), (6, 12), (11, 4)]

# Переносы выходных по постановлениям Правительства РФ (известные годы)
TRANSFERS = {
    2026: {"off": ["2026-01-09", "2026-03-09", "2026-05-11", "2026-12-31"], "work": []},
}


def build_calendar(year: int) -> list:
    """Возвращает [(день, тип, часы, примечание)] на год при 40-часовой неделе."""
    off = {}
    for m, d in FIXED_HOLIDAYS:
        off[date(year, m, d)] = "праздник"
    transfers = TRANSFERS.get(year)
    if transfers:
        for s in transfers["off"]:
            off[date.fromisoformat(s)] = "перенос выходного"
    else:
        # общее правило ст. 112 ТК РФ: праздник на выходном переносится на следующий рабочий день
        for m, d in FIXED_HOLIDAYS:
            h = date(year, m, d)
            if h.weekday() >= 5 and not (m == 1 and d <= 8):
                nxt = h + timedelta(days=1)
                while nxt.weekday() >= 5 or nxt in off:
                    nxt += timedelta(days=1)
                off[nxt] = "перенос выходного"
    work_extra = {date.fromisoformat(s) for s in (transfers or {}).get("work", [])}

    days = []
    d = date(year, 1, 1)
    while d.year == year:
        if d in work_extra:
            days.append([d, "W", 8.0, "рабочая суббота"])
        elif d in off or d.weekday() >= 5:
            days.append([d, "H", 0.0, off.get(d)])
        else:
            days.append([d, "W", 8.0, None])
        d += timedelta(days=1)
    # предпраздничный день сокращается на 1 час (ст. 95 ТК РФ)
    for i in range(len(days) - 1):
        if days[i][1] == "W" and days[i + 1][0] in off and FIXED_HOLIDAYS.count(
                (days[i + 1][0].month, days[i + 1][0].day)):
            days[i][1], days[i][2], days[i][3] = "S", 7.0, "предпраздничный день"
    return [(x[0].isoformat(), x[1], x[2], x[3]) for x in days]


def seed_calendar(conn, years):
    for y in years:
        conn.executemany(
            "INSERT OR REPLACE INTO calendar_days (day, day_type, hours, note) VALUES (?, ?, ?, ?)",
            build_calendar(y))
    conn.commit()


# ------------------------------------------------------- демо-данные
DEPARTMENTS = [("РУК", "Руководство"), ("ОАК", "Отдел аналитики и консалтинга"),
               ("ОР", "Отдел разработки"), ("ОТС", "Отдел тестирования и сопровождения")]
POSITIONS = [("GD", "Генеральный директор", 3500), ("RP", "Руководитель проектов", 2200),
             ("BA", "Бизнес-аналитик", 1500), ("LD", "Ведущий разработчик", 2000),
             ("DEV", "Разработчик", 1400), ("QA", "Инженер по тестированию", 1000),
             ("CONS", "Консультант по внедрению", 1300), ("ADM", "Специалист по персоналу", 900)]
# табельный №, ФИО, подразделение, должность, логин, роль, доля ставки
EMPLOYEES = [
    ("0001", "Соколов Андрей Викторович", "РУК", "GD", "director", "manager", 1.0),
    ("0002", "Белова Ирина Сергеевна", "РУК", "ADM", "admin", "admin", 1.0),
    ("0003", "Ковалёв Дмитрий Олегович", "ОАК", "RP", "kovalev", "manager", 1.0),
    ("0004", "Морозова Елена Андреевна", "ОАК", "RP", "morozova", "manager", 1.0),
    ("0005", "Петров Артём Игоревич", "ОАК", "BA", "petrov", "employee", 1.0),
    ("0006", "Никитина Ольга Павловна", "ОАК", "CONS", "nikitina", "employee", 1.0),
    ("0007", "Васильев Максим Юрьевич", "ОР", "LD", "vasiliev", "employee", 1.0),
    ("0008", "Орлов Кирилл Сергеевич", "ОР", "DEV", "orlov", "employee", 1.0),
    ("0009", "Смирнова Анна Дмитриевна", "ОР", "DEV", "smirnova", "employee", 1.0),
    ("0010", "Фёдоров Никита Алексеевич", "ОР", "DEV", "fedorov", "employee", 0.5),
    ("0011", "Лебедева Мария Викторовна", "ОТС", "QA", "lebedeva", "employee", 1.0),
    ("0012", "Григорьев Павел Николаевич", "ОТС", "CONS", "grigoriev", "employee", 1.0),
]
CLIENTS = [("CL-01", "ООО «СеверЛесТорг»", "7801000001", "Иванов П.С."),
           ("CL-02", "АО «ТрансЛогистик»", "7702000002", "Кузнецова А.В."),
           ("CL-03", "ООО «МедиаПлюс»", "5003000003", "Захаров Е.Н."),
           ("CL-04", "ООО «АгроПромСнаб»", "3604000004", "Ершова Т.И.")]
WORK_TYPES = [("ANL", "Анализ требований", 1), ("DEV", "Разработка", 1), ("TST", "Тестирование", 1),
              ("CNS", "Консультирование и внедрение", 1), ("DOC", "Документирование", 1),
              ("SUP", "Сопровождение", 1), ("MTG", "Совещания (внутренние)", 0),
              ("EDU", "Обучение", 0), ("INT", "Внутренние работы", 0)]
# шифр, наименование, клиент, руководитель, бюджет ч, ставка ₽/ч
PROJECTS = [("PRJ-2026-011", "Внедрение 1С:ERP", "CL-01", "kovalev", 1800, 3200),
            ("PRJ-2026-014", "Портал грузоперевозок", "CL-02", "morozova", 2400, 3500),
            ("PRJ-2026-017", "Мобильное приложение лояльности", "CL-03", "morozova", 1200, 3300),
            ("PRJ-2026-019", "Интеграция WMS и 1С", "CL-04", "kovalev", 900, 3000),
            ("SUP-2026-002", "Сопровождение информационных систем", "CL-01", "kovalev", 1500, 2600),
            ("INT-2026-001", "Внутренние задачи компании", None, "director", 0, 0)]
# распределение сотрудников по проектам: логин -> {шифр: доля недели}
ASSIGN = {
    "director": {"INT-2026-001": .5, "PRJ-2026-014": .2},
    "admin":    {"INT-2026-001": .9},
    "kovalev":  {"PRJ-2026-011": .45, "PRJ-2026-019": .3, "INT-2026-001": .25},
    "morozova": {"PRJ-2026-014": .5, "PRJ-2026-017": .3, "INT-2026-001": .2},
    "petrov":   {"PRJ-2026-011": .5, "PRJ-2026-014": .4, "INT-2026-001": .1},
    "nikitina": {"PRJ-2026-011": .7, "SUP-2026-002": .3},
    "vasiliev": {"PRJ-2026-014": .7, "PRJ-2026-019": .4},             # перегружен
    "orlov":    {"PRJ-2026-014": .6, "PRJ-2026-017": .4},
    "smirnova": {"PRJ-2026-017": .6, "PRJ-2026-019": .3, "INT-2026-001": .1},
    "fedorov":  {"PRJ-2026-017": 1.0},
    "lebedeva": {"PRJ-2026-014": .4, "PRJ-2026-017": .3},             # недогружена
    "grigoriev": {"SUP-2026-002": .8, "PRJ-2026-019": .2},
}
WORK_BY_POSITION = {"RP": ["MTG", "ANL", "CNS"], "BA": ["ANL", "DOC", "MTG"], "CONS": ["CNS", "SUP", "DOC"],
                    "LD": ["DEV", "MTG", "DOC"], "DEV": ["DEV", "DEV", "TST"], "QA": ["TST", "TST", "DOC"]}


def seed_demo(conn, today: date, weeks_back: int = 12):
    rnd = random.Random(2026)
    cur = conn.cursor()
    cur.executemany("INSERT INTO departments (code, name) VALUES (?, ?)", DEPARTMENTS)
    cur.executemany("INSERT INTO positions (code, name, cost_rate) VALUES (?, ?, ?)", POSITIONS)
    dep = {r[1]: r[0] for r in cur.execute("SELECT id, code FROM departments")}
    pos = {r[1]: r[0] for r in cur.execute("SELECT id, code FROM positions")}
    pw = hash_password(DEMO_PASSWORD)
    for tab, name, d, p, login, role, share in EMPLOYEES:
        cur.execute("""INSERT INTO employees (tab_number, full_name, department_id, position_id, email, login,
                       password_hash, role, rate_share, hired_on) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (tab, name, dep[d], pos[p], f"{login}@it-consulting.example", login, pw, role, share,
                     str(date(today.year - 2, 3, 1))))
    emp = {r["login"]: r for r in cur.execute(
        "SELECT e.*, p.code AS pos_code FROM employees e JOIN positions p ON p.id = e.position_id")}
    cur.executemany("INSERT INTO clients (code, name, inn, contact) VALUES (?, ?, ?, ?)", CLIENTS)
    cl = {r[1]: r[0] for r in cur.execute("SELECT id, code FROM clients")}
    cur.executemany("INSERT INTO work_types (code, name, is_billable) VALUES (?, ?, ?)", WORK_TYPES)
    wt = {r[1]: r[0] for r in cur.execute("SELECT id, code FROM work_types")}
    start = calc.week_start(today) - timedelta(weeks=weeks_back)
    for code, name, client, mgr, budget, rate in PROJECTS:
        cur.execute("""INSERT INTO projects (code, name, client_id, manager_id, date_start, date_end,
                       budget_hours, bill_rate) VALUES (?,?,?,?,?,?,?,?)""",
                    (code, name, cl.get(client), emp[mgr]["id"], str(start),
                     str(start + timedelta(weeks=40)) if client else None, budget, rate))
    prj = {r[1]: r[0] for r in cur.execute("SELECT id, code FROM projects")}
    prj_manager = {r[0]: r[1] for r in cur.execute("SELECT id, manager_id FROM projects")}

    # отсутствия
    absences = [("nikitina", "OT", -5, 10), ("orlov", "B", -2, 4), ("smirnova", "K", -7, 3),
                ("grigoriev", "OT", 2, 14), ("lebedeva", "DO", -9, 2)]
    for login, kind, week_shift, length in absences:
        d1 = calc.week_start(today) + timedelta(weeks=week_shift, days=1)
        cur.execute("""INSERT INTO absences (employee_id, kind, date_from, date_to, created_by)
                       VALUES (?, ?, ?, ?, ?)""",
                    (emp[login]["id"], kind, str(d1), str(d1 + timedelta(days=length - 1)), emp["admin"]["id"]))
    conn.commit()

    # план и факт
    last_week = calc.week_start(today) + timedelta(weeks=4)
    w = start
    while w <= last_week:
        for login, shares in ASSIGN.items():
            e = emp[login]
            # план строится от доступного фонда недели (учёт праздников и отпусков)
            week_hours = calc.available_hours(conn, e["id"], w, w + timedelta(days=6), e["rate_share"])["available"]
            if week_hours <= 0:
                continue
            for code, share in shares.items():
                cur.execute("INSERT INTO plan_entries (employee_id, project_id, week_start, hours, created_by) "
                            "VALUES (?, ?, ?, ?, ?)", (e["id"], prj[code], str(w), round(week_hours * share),
                                                       emp["kovalev"]["id"]))
        w += timedelta(weeks=1)

    cal = calc.load_calendar(conn, start, today)
    this_week = calc.week_start(today)
    for login, shares in ASSIGN.items():
        e = emp[login]
        absent = calc.absence_map(conn, e["id"], start, today)
        intensity = {"vasiliev": 1.18, "lebedeva": 0.62, "fedorov": 1.0}.get(login, rnd.uniform(0.9, 1.04))
        for day in calc.days_between(start, today):
            key = day.isoformat()
            if cal[key] == 0 or absent.get(key) in ("OT", "B", "DO"):
                continue
            if day == today and rnd.random() < 0.5:
                continue
            total = cal[key] * e["rate_share"] * intensity * rnd.uniform(0.85, 1.12)
            for code, share in shares.items():
                hours = round(total * share / sum(shares.values()) * 2) / 2
                if hours <= 0:
                    continue
                kinds = WORK_BY_POSITION.get(e["pos_code"], ["DEV"])
                kind = "INT" if code.startswith("INT") else ("SUP" if code.startswith("SUP") else rnd.choice(kinds))
                ws = calc.week_start(day)
                status = "approved" if ws < this_week - timedelta(weeks=1) else (
                    "submitted" if ws < this_week else "draft")
                cur.execute("""INSERT OR IGNORE INTO time_entries (employee_id, project_id, work_type_id, work_date,
                               hours, status, reviewed_by, reviewed_at) VALUES (?,?,?,?,?,?,?,?)""",
                            (e["id"], prj[code], wt[kind], key, hours, status,
                             (prj_manager[prj[code]] if prj_manager[prj[code]] != e["id"] else emp["admin"]["id"])
                             if status == "approved" else None,
                             f"{ws + timedelta(days=8)} 10:00:00" if status == "approved" else None))
    # одна отклонённая запись для демонстрации
    cur.execute("""UPDATE time_entries SET status = 'rejected', reject_reason = 'Уточните вид работ',
                   reviewed_by = ? WHERE id = (SELECT id FROM time_entries WHERE employee_id = ? AND status = 'submitted'
                   ORDER BY work_date LIMIT 1)""", (emp["morozova"]["id"], emp["orlov"]["id"]))
    conn.commit()
