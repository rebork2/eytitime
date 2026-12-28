-- =====================================================================
-- Программный комплекс «ЭйТи Тайм» — планирование и учёт рабочего времени
-- ООО «ЭйТи Консалтинг». Схема базы данных (СУБД SQLite 3).
-- 11 таблиц: 7 нормативно-справочных, 3 оперативных, 1 служебная.
-- =====================================================================
PRAGMA foreign_keys = ON;

-- 1. Справочник подразделений
CREATE TABLE IF NOT EXISTS departments (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    code        TEXT    NOT NULL UNIQUE,          -- код подразделения, напр. «ОР»
    name        TEXT    NOT NULL
);

-- 2. Справочник должностей (со ставкой себестоимости часа)
CREATE TABLE IF NOT EXISTS positions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    code        TEXT    NOT NULL UNIQUE,
    name        TEXT    NOT NULL,
    cost_rate   REAL    NOT NULL DEFAULT 0 CHECK (cost_rate >= 0)   -- руб./час
);

-- 3. Сотрудники (они же пользователи системы)
CREATE TABLE IF NOT EXISTS employees (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    tab_number     TEXT    NOT NULL UNIQUE,       -- табельный номер
    full_name      TEXT    NOT NULL,
    department_id  INTEGER NOT NULL REFERENCES departments(id),
    position_id    INTEGER NOT NULL REFERENCES positions(id),
    email          TEXT,
    login          TEXT    NOT NULL UNIQUE,
    password_hash  TEXT    NOT NULL,
    role           TEXT    NOT NULL DEFAULT 'employee'
                   CHECK (role IN ('employee', 'manager', 'admin')),
    rate_share     REAL    NOT NULL DEFAULT 1.0 CHECK (rate_share > 0 AND rate_share <= 1.5), -- доля ставки
    hired_on       TEXT    NOT NULL,              -- дата приёма (ГГГГ-ММ-ДД)
    is_active      INTEGER NOT NULL DEFAULT 1
);

-- 4. Клиенты (заказчики проектов)
CREATE TABLE IF NOT EXISTS clients (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    code        TEXT    NOT NULL UNIQUE,
    name        TEXT    NOT NULL,
    inn         TEXT,
    contact     TEXT
);

-- 5. Проекты
CREATE TABLE IF NOT EXISTS projects (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    code          TEXT    NOT NULL UNIQUE,        -- напр. «PRJ-2026-014»
    name          TEXT    NOT NULL,
    client_id     INTEGER REFERENCES clients(id), -- NULL = внутренний проект
    manager_id    INTEGER NOT NULL REFERENCES employees(id),
    date_start    TEXT    NOT NULL,
    date_end      TEXT,
    budget_hours  REAL    NOT NULL DEFAULT 0 CHECK (budget_hours >= 0),
    bill_rate     REAL    NOT NULL DEFAULT 0 CHECK (bill_rate >= 0),  -- ставка для клиента, руб./час
    status        TEXT    NOT NULL DEFAULT 'active'
                  CHECK (status IN ('active', 'paused', 'closed'))
);

-- 6. Справочник видов работ
CREATE TABLE IF NOT EXISTS work_types (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    code         TEXT    NOT NULL UNIQUE,
    name         TEXT    NOT NULL,
    is_billable  INTEGER NOT NULL DEFAULT 1        -- оплачивается ли клиентом
);

-- 7. Производственный календарь
CREATE TABLE IF NOT EXISTS calendar_days (
    day         TEXT    PRIMARY KEY,               -- ГГГГ-ММ-ДД
    day_type    TEXT    NOT NULL CHECK (day_type IN ('W', 'S', 'H')),
                                                   -- W рабочий, S сокращённый, H выходной/праздник
    hours       REAL    NOT NULL CHECK (hours >= 0 AND hours <= 24),
    note        TEXT
);

-- 8. План загрузки (сотрудник × проект × неделя)
CREATE TABLE IF NOT EXISTS plan_entries (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id  INTEGER NOT NULL REFERENCES employees(id),
    project_id   INTEGER NOT NULL REFERENCES projects(id),
    week_start   TEXT    NOT NULL,                 -- понедельник недели
    hours        REAL    NOT NULL CHECK (hours >= 0 AND hours <= 80),
    created_by   INTEGER REFERENCES employees(id),
    UNIQUE (employee_id, project_id, week_start)
);

-- 9. Фактические трудозатраты (табель)
CREATE TABLE IF NOT EXISTS time_entries (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id    INTEGER NOT NULL REFERENCES employees(id),
    project_id     INTEGER NOT NULL REFERENCES projects(id),
    work_type_id   INTEGER NOT NULL REFERENCES work_types(id),
    work_date      TEXT    NOT NULL,
    hours          REAL    NOT NULL CHECK (hours > 0 AND hours <= 24),
    comment        TEXT,
    status         TEXT    NOT NULL DEFAULT 'draft'
                   CHECK (status IN ('draft', 'submitted', 'approved', 'rejected')),
    reviewed_by    INTEGER REFERENCES employees(id),
    reviewed_at    TEXT,
    reject_reason  TEXT,
    source         TEXT    NOT NULL DEFAULT 'manual'
                   CHECK (source IN ('manual', 'import')),   -- ввод в системе или импорт из Таймшита
    UNIQUE (employee_id, project_id, work_type_id, work_date)
);

-- 10. Отсутствия (отпуска, больничные, командировки)
CREATE TABLE IF NOT EXISTS absences (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id  INTEGER NOT NULL REFERENCES employees(id),
    kind         TEXT    NOT NULL CHECK (kind IN ('OT', 'B', 'K', 'DO')),
                 -- OT ежегодный отпуск, B больничный, K командировка,
                 -- DO отпуск без сохранения з/п (буквенные коды по форме Т-13)
    date_from    TEXT    NOT NULL,
    date_to      TEXT    NOT NULL,
    comment      TEXT,
    created_by   INTEGER REFERENCES employees(id),
    CHECK (date_to >= date_from)
);

-- 11. Журнал аудита (информационная безопасность)
CREATE TABLE IF NOT EXISTS audit_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    user_id     INTEGER REFERENCES employees(id),
    action      TEXT    NOT NULL,
    details     TEXT,
    ip          TEXT
);

CREATE INDEX IF NOT EXISTS ix_time_emp_date  ON time_entries (employee_id, work_date);
CREATE INDEX IF NOT EXISTS ix_time_proj_date ON time_entries (project_id, work_date);
CREATE INDEX IF NOT EXISTS ix_plan_week      ON plan_entries (week_start);
CREATE INDEX IF NOT EXISTS ix_abs_emp        ON absences (employee_id, date_from, date_to);
