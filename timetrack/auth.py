"""Модуль аутентификации и разграничения доступа.

* пароли хранятся только в виде хеша (PBKDF2-SHA256 с солью, Werkzeug);
* после 5 неудачных попыток вход блокируется на 5 минут;
* доступ к страницам ограничивается ролями: employee, manager, admin;
* все формы защищены CSRF-токеном.
"""
import secrets
import time
from functools import wraps

from flask import (Blueprint, abort, flash, g, redirect, render_template,
                   request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from .db import audit, execute, query

bp = Blueprint("auth", __name__)

ROLE_NAMES = {"employee": "Сотрудник", "manager": "Руководитель проекта", "admin": "Администратор"}
MAX_ATTEMPTS = 5
LOCK_SECONDS = 300
_failed = {}   # {login: [кол-во попыток, время последней]}


def hash_password(password: str) -> str:
    return generate_password_hash(password, method="pbkdf2:sha256:600000")


# --------------------------------------------------------------- декораторы
def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            return redirect(url_for("auth.login", next=request.path))
        return view(*args, **kwargs)
    return wrapped


def role_required(*roles):
    """Пускает только пользователей с указанными ролями (admin пускается всегда)."""
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if g.user["role"] not in roles and g.user["role"] != "admin":
                audit("access_denied", request.path)
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


# --------------------------------------------------------------------- CSRF
def csrf_token() -> str:
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_hex(16)
    return session["_csrf"]


def check_csrf():
    if request.method == "POST":
        token = request.form.get("_csrf") or request.headers.get("X-CSRF-Token")
        if not token or token != session.get("_csrf"):
            abort(400, "Неверный CSRF-токен")


def load_user():
    uid = session.get("user_id")
    g.user = None
    if uid:
        g.user = query(
            """SELECT e.*, p.name AS position_name, d.name AS dept_name
               FROM employees e JOIN positions p ON p.id = e.position_id
               JOIN departments d ON d.id = e.department_id
               WHERE e.id = ? AND e.is_active = 1""", (uid,), one=True)
        if g.user is None:
            session.clear()


# ------------------------------------------------------------------ экраны
@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        login_ = request.form.get("login", "").strip().lower()
        password = request.form.get("password", "")
        attempts, last = _failed.get(login_, (0, 0))
        if attempts >= MAX_ATTEMPTS and time.time() - last < LOCK_SECONDS:
            flash("Слишком много неудачных попыток. Повторите через 5 минут.", "error")
            return render_template("login.html"), 429

        user = query("SELECT * FROM employees WHERE login = ? AND is_active = 1", (login_,), one=True)
        if user and check_password_hash(user["password_hash"], password):
            _failed.pop(login_, None)
            session.clear()
            session["user_id"] = user["id"]
            session.permanent = True
            audit("login", login_)
            nxt = request.args.get("next", "")
            return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("main.dashboard"))

        _failed[login_] = (attempts + 1, time.time())
        execute("INSERT INTO audit_log (user_id, action, details, ip) VALUES (NULL, 'login_failed', ?, ?)",
                (login_, request.remote_addr))
        flash("Неверный логин или пароль", "error")
    return render_template("login.html")


@bp.route("/logout", methods=["POST"])
def logout():
    audit("logout")
    session.clear()
    return redirect(url_for("auth.login"))


@bp.route("/password", methods=["GET", "POST"])
@login_required
def change_password():
    if request.method == "POST":
        old, new, new2 = (request.form.get(k, "") for k in ("old", "new", "new2"))
        if not check_password_hash(g.user["password_hash"], old):
            flash("Текущий пароль указан неверно", "error")
        elif len(new) < 8 or new.isdigit() or new.isalpha():
            flash("Новый пароль: не менее 8 символов, буквы и цифры", "error")
        elif new != new2:
            flash("Пароли не совпадают", "error")
        else:
            execute("UPDATE employees SET password_hash = ? WHERE id = ?", (hash_password(new), g.user["id"]))
            audit("password_changed")
            flash("Пароль изменён", "ok")
            return redirect(url_for("main.dashboard"))
    return render_template("password.html")
