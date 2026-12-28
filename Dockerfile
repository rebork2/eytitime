# Docker-образ программного комплекса «ЭйТи Тайм»
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=Europe/Moscow

WORKDIR /app
COPY requirements.txt requirements-server.txt ./
RUN pip install --no-cache-dir -r requirements-server.txt

COPY run.py wsgi.py ./
COPY timetrack ./timetrack

# приложение работает от непривилегированного пользователя, писать может только в instance/
RUN useradd --system --uid 10001 ittime && mkdir instance && chown ittime instance
USER ittime

EXPOSE 5050
VOLUME ["/app/instance"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s \
    CMD ["python3", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5050/healthz', timeout=4)"]

# Один рабочий процесс: SQLite хранится в локальном файле, счётчик неудачных входов — в памяти процесса.
CMD ["sh", "-c", "python3 run.py --init-only && exec gunicorn --no-control-socket --workers 1 --threads 4 --bind 0.0.0.0:5050 --access-logfile - wsgi:app"]
