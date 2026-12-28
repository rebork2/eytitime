"""Расчётный модуль программного комплекса.

Содержит алгоритмы:
  * расчёта нормы рабочего времени по производственному календарю;
  * расчёта доступного фонда времени сотрудника с учётом отсутствий;
  * распределения недельного плана на произвольный период;
  * расчёта показателей сотрудников (план, факт, загрузка, переработка);
  * расчёта показателей проектов (план/факт, бюджет, выручка, маржа);
  * проверки (валидации) недельного табеля перед сохранением.

Все функции принимают открытое соединение с БД (sqlite3.Connection),
поэтому модуль не зависит от веб-фреймворка и легко тестируется.
"""
from collections import defaultdict
from datetime import date, timedelta

DEFAULT_DAY_HOURS = 8.0         # продолжительность рабочего дня при 40-часовой неделе
UNDERLOAD_LIMIT = 0.60          # ниже 60 % загрузки — сотрудник недогружен
OVERLOAD_LIMIT = 1.00           # выше 100 % — перегружен
PLAN_DEVIATION_LIMIT = 0.10     # отклонение факта от плана более 10 % — риск
BUDGET_ALARM_LIMIT = 0.90       # израсходовано более 90 % бюджета часов — тревога
MAX_DAY_HOURS = 24.0
OVERTIME_DAY_WARNING = 4.0      # более 4 ч сверх нормы дня — предупреждение (ст. 99 ТК РФ)

ABSENCE_NAMES = {"OT": "Отпуск", "B": "Больничный", "K": "Командировка", "DO": "Отпуск без сохранения з/п"}


# ---------------------------------------------------------------- даты ----
def to_date(value) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def week_start(d) -> date:
    """Понедельник недели, в которую входит дата d."""
    d = to_date(d)
    return d - timedelta(days=d.weekday())


def days_between(d1, d2):
    """Генератор дат от d1 до d2 включительно."""
    d, end = to_date(d1), to_date(d2)
    while d <= end:
        yield d
        d += timedelta(days=1)


def month_bounds(year: int, month: int):
    first = date(year, month, 1)
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    return first, nxt - timedelta(days=1)


# --------------------------------------------- производственный календарь --
def load_calendar(conn, d1, d2) -> dict:
    """Возвращает {дата: часы} за период.

    Если день отсутствует в таблице calendar_days, применяется правило
    по умолчанию: пн–пт — 8 часов, сб–вс — выходной.
    """
    rows = conn.execute(
        "SELECT day, hours FROM calendar_days WHERE day BETWEEN ? AND ?",
        (str(d1), str(d2)),
    ).fetchall()
    stored = {r["day"]: r["hours"] for r in rows}
    result = {}
    for d in days_between(d1, d2):
        key = d.isoformat()
        if key in stored:
            result[key] = stored[key]
        else:
            result[key] = DEFAULT_DAY_HOURS if d.weekday() < 5 else 0.0
    return result


def norm_hours(conn, d1, d2, rate_share: float = 1.0) -> float:
    """Норма рабочего времени за период с учётом доли ставки."""
    return round(sum(load_calendar(conn, d1, d2).values()) * rate_share, 2)


def absence_map(conn, employee_id: int, d1, d2) -> dict:
    """Возвращает {дата: код отсутствия} для сотрудника за период."""
    rows = conn.execute(
        """SELECT kind, date_from, date_to FROM absences
           WHERE employee_id = ? AND date_to >= ? AND date_from <= ?""",
        (employee_id, str(d1), str(d2)),
    ).fetchall()
    result = {}
    lo, hi = to_date(d1), to_date(d2)
    for r in rows:
        for d in days_between(max(lo, to_date(r["date_from"])), min(hi, to_date(r["date_to"]))):
            result[d.isoformat()] = r["kind"]
    return result


def available_hours(conn, employee_id: int, d1, d2, rate_share: float = 1.0) -> dict:
    """Доступный фонд времени = норма − часы, приходящиеся на отсутствия."""
    cal = load_calendar(conn, d1, d2)
    absent = absence_map(conn, employee_id, d1, d2)
    norm = sum(cal.values())
    absent_hours = sum(h for day, h in cal.items() if day in absent and absent[day] != "K")
    # командировка (K) — рабочее время, поэтому из фонда не вычитается
    return {
        "norm": round(norm * rate_share, 2),
        "absent": round(absent_hours * rate_share, 2),
        "available": round((norm - absent_hours) * rate_share, 2),
    }


# ----------------------------------------------- распределение плана -------
def plan_in_period(conn, d1, d2, employee_id=None, project_id=None) -> dict:
    """Пересчитывает недельный план в план за период [d1; d2].

    Алгоритм: для каждой недели, пересекающейся с периодом, плановые часы
    умножаются на коэффициент = (норма часов недели внутри периода) /
    (норма часов всей недели). Это корректно обрабатывает месяцы, которые
    начинаются или заканчиваются в середине недели, и праздничные дни.

    Возвращает {(employee_id, project_id): часы}.
    """
    d1, d2 = to_date(d1), to_date(d2)
    sql = "SELECT employee_id, project_id, week_start, hours FROM plan_entries WHERE week_start BETWEEN ? AND ?"
    params = [str(week_start(d1)), str(d2)]
    if employee_id is not None:
        sql += " AND employee_id = ?"
        params.append(employee_id)
    if project_id is not None:
        sql += " AND project_id = ?"
        params.append(project_id)
    rows = conn.execute(sql, params).fetchall()

    cal = load_calendar(conn, week_start(d1), week_start(d2) + timedelta(days=6))
    ratio_cache = {}
    result = defaultdict(float)
    for r in rows:
        ws = to_date(r["week_start"])
        if ws not in ratio_cache:
            week_days = [ws + timedelta(days=i) for i in range(7)]
            total = sum(cal.get(d.isoformat(), 0) for d in week_days)
            inside = sum(cal.get(d.isoformat(), 0) for d in week_days if d1 <= d <= d2)
            ratio_cache[ws] = inside / total if total else 0.0
        result[(r["employee_id"], r["project_id"])] += r["hours"] * ratio_cache[ws]
    return {k: round(v, 2) for k, v in result.items()}


# ------------------------------------------------ показатели сотрудников ---
def classify_load(utilization: float) -> str:
    if utilization > OVERLOAD_LIMIT:
        return "overload"
    if utilization < UNDERLOAD_LIMIT:
        return "underload"
    return "normal"


def employee_stats(conn, d1, d2, employee_ids=None, include_drafts=True) -> list:
    """Показатели загрузки сотрудников за период.

    Для каждого сотрудника рассчитываются:
      norm        — норма часов по производственному календарю;
      available   — доступный фонд (норма − отсутствия);
      plan        — плановые часы (по plan_in_period);
      fact        — фактические часы по табелю;
      billable    — часы, оплачиваемые клиентом;
      utilization — загрузка = fact / available;
      billability — доля оплачиваемых часов = billable / fact;
      plan_done   — выполнение плана = fact / plan;
      overtime    — переработка = max(0, fact − available);
      cost        — себестоимость = fact × ставка должности;
      load_status — overload / normal / underload.
    """
    sql = """SELECT e.id, e.full_name, e.tab_number, e.rate_share, d.name AS dept,
                    p.name AS position, p.cost_rate
             FROM employees e
             JOIN departments d ON d.id = e.department_id
             JOIN positions  p ON p.id = e.position_id
             WHERE e.is_active = 1"""
    params = []
    if employee_ids:
        sql += f" AND e.id IN ({','.join('?' * len(employee_ids))})"
        params += list(employee_ids)
    sql += " ORDER BY d.name, e.full_name"
    employees = conn.execute(sql, params).fetchall()

    status_filter = "" if include_drafts else " AND t.status IN ('submitted','approved')"
    fact_rows = conn.execute(
        f"""SELECT t.employee_id, SUM(t.hours) AS fact,
                   SUM(CASE WHEN w.is_billable = 1 AND pr.client_id IS NOT NULL
                            THEN t.hours ELSE 0 END) AS billable
            FROM time_entries t
            JOIN work_types w ON w.id = t.work_type_id
            JOIN projects  pr ON pr.id = t.project_id
            WHERE t.work_date BETWEEN ? AND ? AND t.status != 'rejected' {status_filter}
            GROUP BY t.employee_id""",
        (str(d1), str(d2)),
    ).fetchall()
    facts = {r["employee_id"]: r for r in fact_rows}

    plan = defaultdict(float)
    for (emp_id, _proj), hours in plan_in_period(conn, d1, d2).items():
        plan[emp_id] += hours

    result = []
    for e in employees:
        fund = available_hours(conn, e["id"], d1, d2, e["rate_share"])
        fact = facts[e["id"]]["fact"] if e["id"] in facts else 0.0
        billable = facts[e["id"]]["billable"] if e["id"] in facts else 0.0
        available = fund["available"]
        utilization = fact / available if available else 0.0
        result.append({
            "id": e["id"],
            "full_name": e["full_name"],
            "tab_number": e["tab_number"],
            "dept": e["dept"],
            "position": e["position"],
            "norm": fund["norm"],
            "absent": fund["absent"],
            "available": available,
            "plan": round(plan[e["id"]], 2),
            "fact": round(fact, 2),
            "billable": round(billable, 2),
            "utilization": round(utilization, 4),
            "billability": round(billable / fact, 4) if fact else 0.0,
            "plan_done": round(fact / plan[e["id"]], 4) if plan[e["id"]] else 0.0,
            "overtime": round(max(0.0, fact - available), 2),
            "cost": round(fact * e["cost_rate"], 2),
            "load_status": classify_load(utilization),
        })
    return result


# --------------------------------------------------- показатели проектов ---
def project_stats(conn, d1, d2, project_ids=None, manager_id=None) -> list:
    """Показатели проектов за период: план/факт, бюджет, выручка, маржа.

      plan, fact     — плановые и фактические часы за период;
      deviation      — относительное отклонение (fact − plan) / plan;
      spent_total    — израсходовано часов с начала проекта;
      budget_used    — spent_total / budget_hours;
      revenue        — выручка = оплачиваемые часы × ставка проекта;
      cost           — себестоимость = Σ (часы × ставка должности);
      margin         — маржа = revenue − cost;  margin_pct = margin / revenue;
      risk           — список признаков риска (перерасход плана, бюджета).
    """
    sql = """SELECT pr.*, c.name AS client_name, e.full_name AS manager_name
             FROM projects pr
             LEFT JOIN clients c ON c.id = pr.client_id
             JOIN employees e ON e.id = pr.manager_id
             WHERE pr.status != 'closed'"""
    params = []
    if project_ids:
        sql += f" AND pr.id IN ({','.join('?' * len(project_ids))})"
        params += list(project_ids)
    if manager_id:
        sql += " AND pr.manager_id = ?"
        params.append(manager_id)
    sql += " ORDER BY pr.code"
    projects = conn.execute(sql, params).fetchall()

    period = {r["project_id"]: r for r in conn.execute(
        """SELECT t.project_id,
                  SUM(t.hours) AS fact,
                  SUM(CASE WHEN w.is_billable = 1 THEN t.hours ELSE 0 END) AS billable,
                  SUM(t.hours * p.cost_rate) AS cost
           FROM time_entries t
           JOIN work_types w ON w.id = t.work_type_id
           JOIN employees  e ON e.id = t.employee_id
           JOIN positions  p ON p.id = e.position_id
           WHERE t.work_date BETWEEN ? AND ? AND t.status != 'rejected'
           GROUP BY t.project_id""", (str(d1), str(d2))).fetchall()}
    totals = {r["project_id"]: r["spent"] for r in conn.execute(
        """SELECT project_id, SUM(hours) AS spent FROM time_entries
           WHERE status != 'rejected' AND work_date <= ? GROUP BY project_id""", (str(d2),)).fetchall()}

    plan = defaultdict(float)
    for (_emp, proj_id), hours in plan_in_period(conn, d1, d2).items():
        plan[proj_id] += hours

    result = []
    for p in projects:
        row = period.get(p["id"])
        fact = row["fact"] if row else 0.0
        billable = (row["billable"] if row else 0.0) if p["client_id"] else 0.0
        cost = row["cost"] if row else 0.0
        revenue = billable * p["bill_rate"]
        spent = totals.get(p["id"], 0.0)
        pl = plan[p["id"]]
        deviation = (fact - pl) / pl if pl else 0.0
        budget_used = spent / p["budget_hours"] if p["budget_hours"] else 0.0
        risk = []
        if pl and abs(deviation) > PLAN_DEVIATION_LIMIT:
            risk.append("перерасход плана" if deviation > 0 else "недовыполнение плана")
        if budget_used > BUDGET_ALARM_LIMIT:
            risk.append("бюджет часов исчерпан" if budget_used >= 1 else "бюджет на исходе")
        result.append({
            "id": p["id"], "code": p["code"], "name": p["name"],
            "client": p["client_name"] or "Внутренний", "manager": p["manager_name"],
            "budget_hours": p["budget_hours"], "bill_rate": p["bill_rate"],
            "plan": round(pl, 2), "fact": round(fact, 2),
            "deviation": round(deviation, 4),
            "spent_total": round(spent, 2), "budget_used": round(budget_used, 4),
            "revenue": round(revenue, 2), "cost": round(cost, 2),
            "margin": round(revenue - cost, 2),
            "margin_pct": round((revenue - cost) / revenue, 4) if revenue else 0.0,
            "risk": risk,
        })
    return result


# ------------------------------------------------- проверка табеля ---------
def validate_week(conn, employee_id: int, ws, cells: dict, today=None) -> dict:
    """Проверяет недельный табель перед сохранением.

    cells — {(project_id, work_type_id, 'ГГГГ-ММ-ДД'): часы}.
    Возвращает {"errors": [...], "warnings": [...]}; при наличии ошибок
    табель не сохраняется, предупреждения только показываются.
    """
    today = to_date(today) if today else date.today()
    ws = week_start(ws)
    we = ws + timedelta(days=6)
    errors, warnings = [], []

    per_day = defaultdict(float)
    for (_p, _w, day), hours in cells.items():
        if hours < 0:
            errors.append(f"{day}: количество часов не может быть отрицательным")
            continue
        d = to_date(day)
        if not ws <= d <= we:
            errors.append(f"{day}: дата вне выбранной недели")
        if d > today and hours > 0:
            errors.append(f"{day}: нельзя вносить часы за будущие дни")
        per_day[day] += hours

    cal = load_calendar(conn, ws, we)
    absent = absence_map(conn, employee_id, ws, we)
    for day, total in sorted(per_day.items()):
        if total > MAX_DAY_HOURS:
            errors.append(f"{day}: за день указано {total:g} ч — больше 24 часов")
        elif total > cal.get(day, 0) + OVERTIME_DAY_WARNING:
            warnings.append(f"{day}: {total:g} ч — переработка более {OVERTIME_DAY_WARNING:g} ч сверх нормы")
        if total > 0 and absent.get(day) in ("OT", "B"):
            warnings.append(f"{day}: часы внесены в день отсутствия ({ABSENCE_NAMES[absent[day]].lower()})")
        if total > 0 and cal.get(day, 0) == 0:
            warnings.append(f"{day}: работа в выходной или праздничный день")

    week_total = sum(per_day.values())
    week_norm = sum(cal.values())
    if week_total > week_norm * 1.25 and week_norm:
        warnings.append(f"За неделю {week_total:g} ч при норме {week_norm:g} ч")

    return {"errors": errors, "warnings": warnings}
