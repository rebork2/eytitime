"""Автоматические тесты программного комплекса «ЭйТи Тайм».

Запуск:  python3 -m unittest discover -s tests -v
"""
import re
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "vendor"))
sys.path.insert(0, str(ROOT))

from timetrack import calc, create_app, db, seed  # noqa: E402

TODAY = date(2026, 10, 29)   # четверг


def make_db(path, demo=True):
    conn = db.connect(path)
    db.init_schema(conn)
    seed.seed_calendar(conn, [2025, 2026, 2027])
    if demo:
        seed.seed_demo(conn, TODAY)
    return conn


class CalcTests(unittest.TestCase):
    """Проверка расчётного модуля на эталонных значениях."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.conn = make_db(str(Path(cls.tmp.name) / "t.db"))

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()
        cls.tmp.cleanup()

    def test_norm_month(self):
        # ноябрь 2026: 20 рабочих дней, 3 ноября сокращённый → 159 ч
        self.assertEqual(calc.norm_hours(self.conn, date(2026, 11, 1), date(2026, 11, 30)), 159)
        self.assertEqual(calc.norm_hours(self.conn, date(2026, 10, 1), date(2026, 10, 31)), 176)
        self.assertEqual(calc.norm_hours(self.conn, date(2026, 11, 1), date(2026, 11, 30), 0.5), 79.5)

    def test_norm_year(self):
        self.assertEqual(calc.norm_hours(self.conn, date(2026, 1, 1), date(2026, 12, 31)), 1972)

    def test_week_start(self):
        self.assertEqual(calc.week_start(date(2026, 11, 1)), date(2026, 10, 26))
        self.assertEqual(calc.week_start("2026-10-26"), date(2026, 10, 26))

    def test_available_minus_absence(self):
        c = self.conn
        emp = c.execute("INSERT INTO employees (tab_number, full_name, department_id, position_id, login, "
                        "password_hash, hired_on) VALUES ('T1','Тест',1,1,'t1','x','2026-01-01')").lastrowid
        c.execute("INSERT INTO absences (employee_id, kind, date_from, date_to) VALUES (?, 'OT', '2026-10-05', '2026-10-09')", (emp,))
        c.execute("INSERT INTO absences (employee_id, kind, date_from, date_to) VALUES (?, 'K', '2026-10-12', '2026-10-13')", (emp,))
        fund = calc.available_hours(c, emp, date(2026, 10, 1), date(2026, 10, 31))
        self.assertEqual(fund, {"norm": 176, "absent": 40, "available": 136})   # командировка не уменьшает фонд

    def test_plan_split_between_months(self):
        c = self.conn
        emp = c.execute("INSERT INTO employees (tab_number, full_name, department_id, position_id, login, "
                        "password_hash, hired_on) VALUES ('T2','Тест2',1,1,'t2','x','2026-01-01')").lastrowid
        # неделя 26.10–01.11: 5 рабочих дней, из них 3 (26–28) в октябре и 2 (29–30) тоже в октябре
        # неделя 02.11–08.11: 3 ноября сокращённый (7 ч), 4 ноября праздник → норма 31 ч
        c.execute("INSERT INTO plan_entries (employee_id, project_id, week_start, hours) VALUES (?, 1, '2026-11-02', 31)", (emp,))
        c.execute("INSERT INTO plan_entries (employee_id, project_id, week_start, hours) VALUES (?, 1, '2026-10-26', 40)", (emp,))
        oct_ = calc.plan_in_period(c, date(2026, 10, 1), date(2026, 10, 31), employee_id=emp)
        nov = calc.plan_in_period(c, date(2026, 11, 1), date(2026, 11, 30), employee_id=emp)
        self.assertEqual(oct_[(emp, 1)], 40)
        self.assertEqual(nov[(emp, 1)], 31)
        # половина недели: 02.11–03.11 = 8 + 7 = 15 ч из 31
        part = calc.plan_in_period(c, date(2026, 11, 2), date(2026, 11, 3), employee_id=emp)
        self.assertAlmostEqual(part[(emp, 1)], 15, places=1)

    def test_classify(self):
        self.assertEqual(calc.classify_load(1.2), "overload")
        self.assertEqual(calc.classify_load(0.5), "underload")
        self.assertEqual(calc.classify_load(0.9), "normal")

    def test_validate_week(self):
        ws = date(2026, 10, 26)
        res = calc.validate_week(self.conn, 1, ws, {(1, 1, "2026-10-26"): 25}, TODAY)
        self.assertTrue(any("больше 24" in e for e in res["errors"]))
        res = calc.validate_week(self.conn, 1, ws, {(1, 1, "2026-10-30"): 8}, TODAY)
        self.assertTrue(any("будущие" in e for e in res["errors"]))
        res = calc.validate_week(self.conn, 1, ws, {(1, 1, "2026-10-26"): 13}, TODAY)
        self.assertFalse(res["errors"])
        self.assertTrue(any("переработка" in w for w in res["warnings"]))

    def test_stats_consistency(self):
        d1, d2 = date(2026, 10, 1), date(2026, 10, 31)
        emps = calc.employee_stats(self.conn, d1, d2)
        projs = calc.project_stats(self.conn, d1, d2)
        self.assertAlmostEqual(sum(e["fact"] for e in emps), sum(p["fact"] for p in projs), places=1)
        vas = next(e for e in emps if e["full_name"].startswith("Васильев"))
        leb = next(e for e in emps if e["full_name"].startswith("Лебедева"))
        self.assertEqual(vas["load_status"], "overload")
        self.assertEqual(leb["load_status"], "underload")
        for p in projs:
            self.assertAlmostEqual(p["margin"], p["revenue"] - p["cost"], places=1)


class WebCase(unittest.TestCase):
    """Общая подготовка: временная база с демо-данными и клиент для запросов."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        path = str(Path(self.tmp.name) / "w.db")
        make_db(path).close()
        self.app = create_app({"TESTING": True, "DATABASE": path, "TODAY": str(TODAY), "SECRET_KEY": "test"})
        self.c = self.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def token(self, url="/login"):
        return re.search(r'name="_csrf" value="([^"]+)"', self.c.get(url).get_data(as_text=True)).group(1)

    def login(self, user, password=seed.DEMO_PASSWORD):
        return self.c.post("/login", data={"login": user, "password": password, "_csrf": self.token()})

    def conn(self):
        return db.connect(self.app.config["DATABASE"])


class WebTests(WebCase):
    """Сквозные сценарии через веб-интерфейс."""

    def test_login_logout_and_roles(self):
        self.assertEqual(self.c.get("/").status_code, 302)
        self.assertEqual(self.login("petrov", "wrong").status_code, 200)
        self.assertEqual(self.login("petrov").status_code, 302)
        self.assertEqual(self.c.get("/").status_code, 200)
        self.assertEqual(self.c.get("/planning/").status_code, 403)
        self.c.post("/logout", data={"_csrf": self.token("/")})
        self.assertEqual(self.c.get("/").status_code, 302)

    def test_login_lockout(self):
        for _ in range(5):
            self.login("smirnova", "bad")
        self.assertEqual(self.login("smirnova").status_code, 429)

    def test_csrf_required(self):
        self.login("petrov")
        r = self.c.post("/timesheet/", data={"week": "2026-10-26", "h_1_1_2026-10-26": "8"})
        self.assertEqual(r.status_code, 400)

    def test_timesheet_submit_and_approve(self):
        self.login("petrov")
        conn = self.conn()
        petrov = conn.execute("SELECT id FROM employees WHERE login='petrov'").fetchone()[0]
        prj = conn.execute("SELECT id, manager_id FROM projects WHERE code='PRJ-2026-019'").fetchone()
        conn.execute("DELETE FROM time_entries WHERE employee_id=? AND work_date >= '2026-10-26'", (petrov,))
        conn.commit()
        tok = self.token("/timesheet/?week=2026-10-26")
        r = self.c.post("/timesheet/", data={"_csrf": tok, "week": "2026-10-26", "action": "submit",
                                             f"h_{prj[0]}_2_2026-10-26": "7:30", f"h_{prj[0]}_2_2026-10-27": "8,5"})
        self.assertEqual(r.status_code, 302)
        rows = conn.execute("SELECT hours, status FROM time_entries WHERE employee_id=? AND project_id=? "
                            "ORDER BY work_date", (petrov, prj[0])).fetchall()
        self.assertEqual([tuple(x) for x in rows if x[1] == "submitted"][-2:], [(7.5, "submitted"), (8.5, "submitted")])

        self.c.post("/logout", data={"_csrf": self.token("/")})
        self.login("kovalev")                      # руководитель проекта PRJ-2026-019
        ids = [r[0] for r in conn.execute("SELECT id FROM time_entries WHERE employee_id=? AND project_id=? "
                                          "AND work_date >= '2026-10-26'", (petrov, prj[0]))]
        self.c.post("/approvals/", data={"_csrf": self.token("/approvals/"), "decision": "approve", "entry": ids})
        st = {r[0] for r in conn.execute(f"SELECT status FROM time_entries WHERE id IN ({','.join(map(str, ids))})")}
        self.assertEqual(st, {"approved"})
        conn.close()

    def test_manager_cannot_approve_foreign_project(self):
        conn = self.conn()
        foreign = conn.execute("""SELECT t.id FROM time_entries t JOIN projects p ON p.id=t.project_id
                                  JOIN employees m ON m.id=p.manager_id
                                  WHERE t.status='submitted' AND m.login='morozova' LIMIT 1""").fetchone()[0]
        self.login("kovalev")
        self.c.post("/approvals/", data={"_csrf": self.token("/approvals/"), "decision": "approve", "entry": [foreign]})
        self.assertEqual(conn.execute("SELECT status FROM time_entries WHERE id=?", (foreign,)).fetchone()[0], "submitted")
        conn.close()

    def test_manager_cannot_approve_own_entries(self):
        conn = self.conn()
        own = conn.execute("""SELECT t.id FROM time_entries t JOIN employees e ON e.id=t.employee_id
                              WHERE t.status='submitted' AND e.login='kovalev' LIMIT 1""").fetchone()[0]
        self.login("kovalev")
        self.c.post("/approvals/", data={"_csrf": self.token("/approvals/"), "decision": "approve", "entry": [own]})
        self.assertEqual(conn.execute("SELECT status FROM time_entries WHERE id=?", (own,)).fetchone()[0], "submitted")
        conn.close()

    def test_timesheet_rejects_too_many_hours(self):
        self.login("petrov")
        tok = self.token("/timesheet/?week=2026-10-26")
        self.c.post("/timesheet/", data={"_csrf": tok, "week": "2026-10-26", "h_1_2_2026-10-28": "30"})
        conn = self.conn()
        n = conn.execute("SELECT COUNT(*) FROM time_entries WHERE hours = 30").fetchone()[0]
        self.assertEqual(n, 0)
        conn.close()

    def test_planning_save(self):
        self.login("kovalev")
        conn = self.conn()
        prj = conn.execute("SELECT id FROM projects WHERE code='PRJ-2026-011'").fetchone()[0]
        emp = conn.execute("SELECT id FROM employees WHERE login='orlov'").fetchone()[0]
        self.c.post("/planning/", data={"_csrf": self.token("/planning/"), "week": "2026-11-30", "action": "save",
                                        f"p_{emp}_{prj}": "12"})
        h = conn.execute("SELECT hours FROM plan_entries WHERE employee_id=? AND project_id=? AND week_start='2026-11-30'",
                         (emp, prj)).fetchone()
        self.assertEqual(h[0], 12)
        conn.close()

    def _upload(self, name, data):
        import io
        return self.c.post("/import/", data={"_csrf": self.token("/import/"), "file": (io.BytesIO(data), name)},
                           content_type="multipart/form-data")

    def test_import_xlsx_from_timesheet(self):
        from openpyxl import Workbook
        import io
        self.login("admin")
        wb = Workbook(); ws = wb.active
        ws.append(["Табельный номер", "Дата", "Шифр проекта", "Часы", "Вид работ"])
        ws.append([5, "06.07.2026", "PRJ-2026-011", 8, "ANL"])
        ws.append(["0005", "2026-07-07", "prj-2026-011", "7,5", None])
        buf = io.BytesIO(); wb.save(buf)
        r = self._upload("timesheet.xlsx", buf.getvalue())
        self.assertIn("Импорт выполнен", r.get_data(as_text=True))
        conn = self.conn()
        rows = conn.execute("SELECT hours, status, source FROM time_entries WHERE work_date IN ('2026-07-06','2026-07-07') "
                            "AND source='import' ORDER BY work_date").fetchall()
        self.assertEqual([tuple(x) for x in rows], [(8.0, "approved", "import"), (7.5, "approved", "import")])
        # повторная загрузка обновляет, а не дублирует
        r = self._upload("timesheet.xlsx", buf.getvalue())
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM time_entries WHERE source='import'").fetchone()[0], 2)
        conn.close()

    def test_import_rejects_file_with_errors(self):
        self.login("admin")
        csv_data = ("Табельный номер;Дата;Шифр проекта;Часы\n0005;06.07.2026;PRJ-2026-011;8\n"
                    "9999;31.02.2026;NOPE;30\n").encode("cp1251")
        r = self._upload("t.csv", csv_data)
        text = r.get_data(as_text=True)
        self.assertIn("Файл не загружен", text)
        self.assertIn("Строка 3", text)
        conn = self.conn()
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM time_entries WHERE source='import'").fetchone()[0], 0)
        conn.close()

    def test_manager_import_only_own_projects(self):
        self.login("kovalev")
        r = self._upload("t.csv", "Табельный номер;Дата;Шифр проекта;Часы\n0005;06.07.2026;PRJ-2026-014;8\n".encode())
        self.assertIn("не относится к вашим проектам", r.get_data(as_text=True))

    def _import_csv(self, *lines):
        head = "Табельный номер;Дата;Шифр проекта;Часы;Вид работ"
        return self._upload("t.csv", "\n".join((head,) + lines).encode()).get_data(as_text=True)

    def _day(self, tab, day):
        conn = self.conn()
        rows = conn.execute("""SELECT p.code, t.hours FROM time_entries t JOIN projects p ON p.id = t.project_id
                               JOIN employees e ON e.id = t.employee_id WHERE e.tab_number = ? AND t.work_date = ?
                               ORDER BY p.code""", (tab, day)).fetchall()
        conn.close()
        return [tuple(r) for r in rows]

    def test_import_project_change_replaces_old_entry(self):
        self.login("admin")
        self._import_csv("0005;06.07.2026;PRJ-2026-011;8;ANL", "0006;06.07.2026;PRJ-2026-011;8;CNS",
                         "0005;13.07.2026;PRJ-2026-011;8;ANL")
        text = self._import_csv("0005;06.07.2026;PRJ-2026-014;8;ANL")
        self.assertIn("Удалённые записи", text)
        self.assertEqual(self._day("0005", "2026-07-06"), [("PRJ-2026-014", 8.0)])
        self.assertEqual(self._day("0006", "2026-07-06"), [("PRJ-2026-011", 8.0)])     # сотрудника нет в файле
        self.assertEqual(self._day("0005", "2026-07-13"), [("PRJ-2026-011", 8.0)])     # день вне периода файла

    def test_import_hours_moved_to_another_day(self):
        self.login("admin")
        self._import_csv("0005;06.07.2026;PRJ-2026-011;8;ANL", "0005;07.07.2026;PRJ-2026-011;8;ANL",
                         "0005;08.07.2026;PRJ-2026-011;8;ANL")
        self._import_csv("0005;06.07.2026;PRJ-2026-011;8;ANL", "0005;08.07.2026;PRJ-2026-011;8;ANL")
        self.assertEqual(self._day("0005", "2026-07-07"), [])

    def test_manager_import_keeps_foreign_projects(self):
        self.login("admin")
        self._import_csv("0005;06.07.2026;PRJ-2026-014;8;ANL")
        self.c.post("/logout", data={"_csrf": self.token("/")})
        self.login("kovalev")
        text = self._import_csv("0005;06.07.2026;PRJ-2026-011;8;ANL")
        self.assertEqual(self._day("0005", "2026-07-06"), [("PRJ-2026-011", 8.0), ("PRJ-2026-014", 8.0)])
        self.assertIn("8 ч не из этого файла", text)

    def test_import_keeps_manual_entries(self):
        self.login("admin")
        conn = self.conn()
        manual = conn.execute("SELECT COUNT(*), SUM(hours) FROM time_entries WHERE source = 'manual'").fetchone()
        self._import_csv("0005;05.10.2026;PRJ-2026-019;1;TST", "0005;09.10.2026;PRJ-2026-019;1;TST")
        after = conn.execute("SELECT COUNT(*), SUM(hours) FROM time_entries WHERE source = 'manual'").fetchone()
        self.assertEqual(tuple(after), tuple(manual))
        conn.close()

    def test_import_rejects_future_dates(self):
        self.login("admin")                                # сегодня четверг, 29.10.2026
        text = self._import_csv("0005;28.10.2026;PRJ-2026-019;1;TST", "0005;30.10.2026;PRJ-2026-019;1;TST")
        self.assertIn("Файл не загружен", text)
        self.assertIn("Строка 3: дата 30.10.2026 ещё не наступила", text)
        self.assertNotIn(("PRJ-2026-019", 1.0), self._day("0005", "2026-10-28"))
        text = self._import_csv("0005;29.10.2026;PRJ-2026-019;1;TST")
        self.assertIn("Импорт выполнен", text)
        self.assertIn("часы за текущую неделю", text)

    def test_reports_and_exports(self):
        self.login("admin")
        for url in ("/reports/plan-fact", "/reports/utilization", "/reports/audit", "/directories/calendar",
                    "/import/", "/import/template.xlsx"):
            self.assertEqual(self.c.get(url).status_code, 200, url)
        r = self.c.get("/reports/export/t13.xlsx?from=2026-10-01&to=2026-10-31")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.data.startswith(b"PK"))


class ApiAndConfigTests(WebCase):
    """REST API, признак Secure, срок хранения журнала, перенос в PostgreSQL."""

    def test_api_requires_login_and_role(self):
        r = self.c.get("/api/v1/me")
        self.assertEqual((r.status_code, r.is_json), (401, True))
        self.login("petrov")
        self.assertEqual(self.c.get("/api/v1/me").json["role"], "employee")
        r = self.c.get("/api/v1/reports/utilization")
        self.assertEqual((r.status_code, r.is_json), (403, True))

    def test_api_unknown_address_is_json(self):
        r = self.c.get("/api/v1/nope")
        self.assertEqual((r.status_code, r.is_json), (404, True))

    def test_api_plan_fact_only_own_projects(self):
        self.login("kovalev")
        r = self.c.get("/api/v1/reports/plan-fact?from=2026-10-01&to=2026-10-31").json
        self.assertEqual({p["code"] for p in r["items"]}, {"PRJ-2026-011", "PRJ-2026-019", "SUP-2026-002"})
        self.assertEqual(self.c.get("/api/v1/reports/plan-fact?from=31.10.2026").status_code, 400)

    def test_api_utilization_has_no_cost(self):
        self.login("kovalev")
        items = self.c.get("/api/v1/reports/utilization").json["items"]
        self.assertEqual(len(items), 12)
        self.assertNotIn("cost", items[0])

    def test_api_timesheet_only_own(self):
        self.login("petrov")
        r = self.c.get("/api/v1/timesheet?week=2026-10-21").json
        conn = self.conn()
        total = conn.execute("""SELECT SUM(t.hours) FROM time_entries t JOIN employees e ON e.id = t.employee_id
                                WHERE e.login = 'petrov' AND t.work_date BETWEEN '2026-10-19' AND '2026-10-25'""").fetchone()[0]
        conn.close()
        self.assertEqual((r["week_start"], r["total"]), ("2026-10-19", total))

    def test_api_validate(self):
        self.login("petrov")
        body = {"week": "2026-10-26", "cells": [{"project_id": 1, "work_type_id": 1, "date": "2026-10-26", "hours": 25}]}
        url = "/api/v1/timesheet/validate"
        self.assertEqual(self.c.post(url, json=body).status_code, 400)          # без CSRF-токена
        head = {"X-CSRF-Token": self.token("/")}
        self.assertTrue(any("больше 24" in e for e in self.c.post(url, json=body, headers=head).json["errors"]))
        body["cells"][0]["hours"] = 8
        self.assertEqual(self.c.post(url, json=body, headers=head).json, {"errors": [], "warnings": []})
        self.assertEqual(self.c.post(url, json={"cells": [{}]}, headers=head).status_code, 400)

    def test_cookie_secure_flag(self):
        self.assertNotIn("Secure", self.c.get("/login").headers["Set-Cookie"])
        with mock.patch.dict("os.environ", {"COOKIE_SECURE": "1"}):
            app = create_app({"DATABASE": self.app.config["DATABASE"], "SECRET_KEY": "test"})
        cookie = app.test_client().get("/login", base_url="https://localhost").headers["Set-Cookie"]
        for flag in ("Secure", "HttpOnly", "SameSite=Lax"):
            self.assertIn(flag, cookie)

    def test_login_does_not_redirect_outside(self):
        for target in ("https://evil.example", "//evil.example", "/\\evil.example"):
            r = self.c.post("/login", query_string={"next": target},
                            data={"login": "petrov", "password": seed.DEMO_PASSWORD, "_csrf": self.token()})
            self.assertRegex(r.headers["Location"], r"^/(?![/\\])", target)
            self.c.post("/logout", data={"_csrf": self.token("/")})

    def test_healthz(self):
        self.assertEqual(self.c.get("/healthz").json, {"status": "ok"})

    def test_audit_retention(self):
        conn = self.conn()
        conn.execute("INSERT INTO audit_log (ts, action) VALUES (datetime('now', '-400 days'), 'old')")
        conn.execute("INSERT INTO audit_log (ts, action) VALUES (datetime('now', '-300 days'), 'recent')")
        self.assertEqual(db.purge_audit(conn, 365), 1)
        self.assertEqual({r[0] for r in conn.execute("SELECT action FROM audit_log")}, {"recent", "audit_purge"})
        with self.assertRaises(ValueError):
            db.purge_audit(conn, 0)
        conn.close()

    def test_postgres_dump_covers_schema(self):
        import io
        sys.path.insert(0, str(ROOT / "tools"))
        import sqlite_to_postgres
        conn = self.conn()
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
        self.assertEqual(set(sqlite_to_postgres.TABLES), tables)
        out = io.StringIO()
        sqlite_to_postgres.dump(conn, out)
        conn.close()
        self.assertEqual(out.getvalue().count("\nCOPY "), 11)


if __name__ == "__main__":
    unittest.main()
