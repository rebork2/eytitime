#!/bin/bash
# Запуск «ЭйТи Тайм» на macOS двойным щелчком.
cd "$(dirname "$0")" || exit 1

PY=""
for candidate in python3.13 python3.12 python3.11 python3.10 python3; do
  if command -v "$candidate" >/dev/null 2>&1; then
    if "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
      PY="$candidate"; break
    fi
  fi
done

if [ -z "$PY" ]; then
  echo "Не найден Python 3.10 или новее."
  echo "Установите его с https://www.python.org/downloads/macos/ и запустите этот файл снова."
  read -r -p "Нажмите Enter, чтобы закрыть окно…"
  exit 1
fi

echo "Используется $("$PY" --version)"
exec "$PY" run.py "$@"
