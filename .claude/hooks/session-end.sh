#!/bin/bash
[ -n "${BEYIN_INVOKED_BY:-}" ] && exit 0
# Mark relational-memory debt, then detach the automatic session flush.

BEYIN_HOOK_DIR=$(CDPATH= cd "$(dirname "$0")" 2>/dev/null && pwd)
. "$BEYIN_HOOK_DIR/lib.sh" 2>/dev/null || exit 0

BEYIN_HOOK_INPUT="$BEYIN_STATE_DIR/hookin-$$.json"
umask 077
if ! cat > "$BEYIN_HOOK_INPUT" 2>/dev/null; then
  rm -f "$BEYIN_HOOK_INPUT" 2>/dev/null || :
  BEYIN_HOOK_INPUT=""
fi

BEYIN_SESSION_KEY=""
if [ -n "$BEYIN_HOOK_INPUT" ]; then
  BEYIN_SESSION_KEY=$(beyin_session_key < "$BEYIN_HOOK_INPUT" 2>/dev/null || :)
fi

BEYIN_MEMORY_DIR="$BEYIN_PROJECT_DIR/🔮 850-Companion"
BEYIN_START=0
BEYIN_PROMPTS=0
BEYIN_SESSION_START_FILE=""
BEYIN_PROMPT_COUNT_FILE=""
BEYIN_REFLECTION_FILE=""
if [ -n "$BEYIN_SESSION_KEY" ]; then
  BEYIN_SESSION_START_FILE="$BEYIN_STATE_DIR/session_start_time.$BEYIN_SESSION_KEY"
  BEYIN_PROMPT_COUNT_FILE="$BEYIN_STATE_DIR/prompt_count.$BEYIN_SESSION_KEY"
  BEYIN_REFLECTION_FILE="$BEYIN_STATE_DIR/needs_reflection.$BEYIN_SESSION_KEY"
  [ -f "$BEYIN_SESSION_START_FILE" ] && BEYIN_START=$(sed -n '1p' "$BEYIN_SESSION_START_FILE" 2>/dev/null || :)
  [ -f "$BEYIN_PROMPT_COUNT_FILE" ] && BEYIN_PROMPTS=$(sed -n '1p' "$BEYIN_PROMPT_COUNT_FILE" 2>/dev/null || :)
fi
case "$BEYIN_START" in ''|*[!0-9]*) BEYIN_START=0 ;; esac
case "$BEYIN_PROMPTS" in ''|*[!0-9]*) BEYIN_PROMPTS=0 ;; esac

BEYIN_MODIFIED=0
if [ -f "$BEYIN_MEMORY_DIR/Last-Session.md" ]; then
  BEYIN_FILE_MTIME=$(beyin_mtime "$BEYIN_MEMORY_DIR/Last-Session.md")
  case "$BEYIN_FILE_MTIME" in ''|*[!0-9]*) BEYIN_FILE_MTIME=0 ;; esac
  [ "$BEYIN_FILE_MTIME" -gt "$BEYIN_START" ] 2>/dev/null && BEYIN_MODIFIED=1
fi

BEYIN_HEADLESS=0
beyin_headless && BEYIN_HEADLESS=1

if [ "$BEYIN_HEADLESS" -eq 0 ] && [ "$BEYIN_PROMPTS" -ge 5 ] && [ "$BEYIN_MODIFIED" -eq 0 ] && [ -n "$BEYIN_REFLECTION_FILE" ]; then
  printf 'Oturum hafıza güncellemeden bitti. Prompt: %s. %s\n' \
    "$BEYIN_PROMPTS" "$(date '+%Y-%m-%d %H:%M' 2>/dev/null)" \
    > "$BEYIN_REFLECTION_FILE" 2>/dev/null || :
fi

if [ "$BEYIN_HEADLESS" -eq 1 ] && [ -n "$BEYIN_HOOK_INPUT" ]; then
  rm -f "$BEYIN_HOOK_INPUT" 2>/dev/null || :
elif [ -n "$BEYIN_HOOK_INPUT" ]; then
  if command -v python3 >/dev/null 2>&1; then
    nohup python3 "$BEYIN_PROJECT_DIR/.claude/scripts/flush.py" \
      --hook-input "$BEYIN_HOOK_INPUT" >/dev/null 2>&1 &
  else
    beyin_mark_python_missing
    rm -f "$BEYIN_HOOK_INPUT" 2>/dev/null || :
    beyin_emit SessionEnd 'Beyin arka plan özeti başlatılamadı: python3 bulunamadı. beyin-doktor çalıştır.'
  fi
fi

# Oturum makbuzu: degisen dosyalar + geri alma onerisi (arka planda, model yok).
BEYIN_START_HEAD=""
if [ -n "$BEYIN_SESSION_KEY" ]; then
  BEYIN_START_HEAD_FILE="$BEYIN_STATE_DIR/session_start_head.$BEYIN_SESSION_KEY"
  [ -f "$BEYIN_START_HEAD_FILE" ] && BEYIN_START_HEAD=$(sed -n '1p' "$BEYIN_START_HEAD_FILE" 2>/dev/null || :)
  rm -f "$BEYIN_START_HEAD_FILE" 2>/dev/null || :
fi
if [ "$BEYIN_HEADLESS" -eq 0 ] && [ "$BEYIN_START" -gt 0 ] && command -v python3 >/dev/null 2>&1; then
  nohup python3 "$BEYIN_PROJECT_DIR/.claude/scripts/receipt.py" \
    --baslangic "$BEYIN_START" --bas "$BEYIN_START_HEAD" --anahtar "${BEYIN_SESSION_KEY:-yok}" \
    >/dev/null 2>&1 &
fi

# Günde bir kez durum klasörü temizliği (echo.py clean: TTL'li durum dosyaları,
# flock korumalı kilit süpürme). Arka planda, model yok.
BEYIN_CLEAN_STAMP="$BEYIN_STATE_DIR/last-auto-clean"
if command -v python3 >/dev/null 2>&1 && \
   { [ ! -f "$BEYIN_CLEAN_STAMP" ] || [ -n "$(find "$BEYIN_CLEAN_STAMP" -mmin +1440 2>/dev/null)" ]; }; then
  : > "$BEYIN_CLEAN_STAMP" 2>/dev/null || :
  nohup python3 "$BEYIN_PROJECT_DIR/echo.py" clean >/dev/null 2>&1 &
fi

[ -n "$BEYIN_SESSION_START_FILE" ] && rm -f "$BEYIN_SESSION_START_FILE" 2>/dev/null || :
[ -n "$BEYIN_PROMPT_COUNT_FILE" ] && rm -f "$BEYIN_PROMPT_COUNT_FILE" 2>/dev/null || :
exit 0
