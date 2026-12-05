#!/usr/bin/env bash
# Ищет утечки секретов в коммитах и рабочем дереве.
# Запускается локально (pre-commit / вручную) и в CI — без интернета.
#   ./scripts/check_secrets.sh            # рабочее дерево + история
#   ./scripts/check_secrets.sh --staged   # только то, что в индексе
set -uo pipefail

PATTERN='(AAEACO[A-Za-z0-9_-]{10,}|ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|sk-[A-Za-z0-9]{24,}|xox[baprs]-[A-Za-z0-9-]{10,})'
fail=0

scan() {  # scan <label> <command...>
  local label="$1"; shift
  local hits
  hits="$("$@" 2>/dev/null | grep -nE "$PATTERN" || true)"
  if [[ -n "$hits" ]]; then
    echo "✗ $label: найдены похожие на секреты строки"
    echo "$hits" | sed 's/\(.\{120\}\).*/\1…/' | head -5
    fail=1
  else
    echo "✓ $label: чисто"
  fi
}

# 1) файлы, которые попадут в коммит
scan "staged" git diff --cached
# 2) отслеживаемые файлы
scan "tracked" git grep -nE "$PATTERN" -- .
# 3) история (лёгкая проверка, последние 500 коммитов)
scan "history" bash -c "git log -p -500 --no-color"

# 4) запрещённые к коммиту пути
for bad in .env data/*.db "*.sqlite3" "*.pem"; do
  if git ls-files --error-unmatch "$bad" >/dev/null 2>&1; then
    echo "✗ в индексе секретный/локальный файл: $bad"
    fail=1
  fi
done

if [[ $fail -ne 0 ]]; then
  echo
  echo "Коммит остановлен. Уберите секрет из файлов, затем:"
  echo "  git rm --cached <файл>   # если он уже в индексе"
  echo "  и перевыпустите токен, если он попал в историю"
  exit 1
fi
echo "секретов не найдено"
