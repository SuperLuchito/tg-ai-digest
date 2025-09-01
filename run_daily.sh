#!/bin/zsh
set -euo pipefail

PROJECT_DIR="/Users/luchito/Projects/tg-ai-digest"
cd "$PROJECT_DIR"

log() { echo "$(date '+%F %T') $*"; }

# --- однопроцессная блокировка ---
LOCKDIR="$PROJECT_DIR/.runlock"
if mkdir "$LOCKDIR" 2>/dev/null; then
  trap 'rm -rf "$LOCKDIR"' EXIT
else
  log "another run is in progress, exiting"
  exit 0
fi

STATE_DIR="$PROJECT_DIR/.state"
mkdir -p "$STATE_DIR"
STAMP_FILE="$STATE_DIR/last_run_yekt.txt"

TODAY_YEKT=$(TZ=Asia/Yekaterinburg date +%Y-%m-%d)
NOW_HM=$(TZ=Asia/Yekaterinburg date +%H%M)
NOW_HM_NUM=$((10#${NOW_HM}))

# --- BYPASS: ручной форс-запуск через переменную окружения ---
if [[ "${FORCE_RUN:-0}" == "1" ]]; then
  log "FORCE_RUN=1 → ignoring time/stamp gates"
else
  # если уже запускались сегодня — выходим
  if [[ -f "$STAMP_FILE" ]] && [[ "$(cat "$STAMP_FILE")" == "$TODAY_YEKT" ]]; then
    log "already ran today ($TODAY_YEKT), skip"
    exit 0
  fi
  # если раньше 10:00 YEKT — выходим, агент запустит позже
  if (( NOW_HM_NUM < 1000 )); then
    log "before 10:00 YEKT (now ${NOW_HM}), skip"
    exit 0
  fi
fi

# --- найдём Python надёжно ---
PY=""
if [[ -x "$PROJECT_DIR/venv/bin/python" ]]; then
  PY="$PROJECT_DIR/venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  PY="$(command -v python3)"
elif [[ -x "/usr/bin/python3" ]]; then
  PY="/usr/bin/python3"
elif [[ -x "/opt/anaconda3/bin/python" ]]; then
  PY="/opt/anaconda3/bin/python"
else
  log "Python not found in PATH, abort"
  exit 127
fi

log "running digest with $PY ..."
"$PY" main.py || { rc=$?; log "main.py exited with $rc"; exit $rc; }

# --- опциональная авто-ротация трасс LLM (если папка существует) ---
# Раскомментируй блок ниже, если хочешь автоматически удалять трассы старше 7 дней:
# if [[ -d "$PROJECT_DIR/logs/lm_traces" ]]; then
#   find "$PROJECT_DIR/logs/lm_traces" -type f -name "*.json" -mtime +7 -delete || true
#   log "lm_traces rotated (kept last 7 days)"
# fi

# отметка «сегодня отработали»
echo "$TODAY_YEKT" > "$STAMP_FILE"
log "done"
