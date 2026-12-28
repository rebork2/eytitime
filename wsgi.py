"""Точка входа для промышленного WSGI-сервера: gunicorn wsgi:app"""
from timetrack import create_app

app = create_app()
