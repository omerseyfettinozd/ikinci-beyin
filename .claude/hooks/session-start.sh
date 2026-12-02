#!/bin/bash
[ -n "${BEYIN_INVOKED_BY:-}" ] && exit 0
# Inject relational memory, rules, recent journal context, and the knowledge index.

BEYIN_HOOK_DIR=$(CDPATH= cd "$(dirname "$0")" 2>/dev/null && pwd)
. "$BEYIN_HOOK_DIR/lib.sh" 2>/dev/null || exit 0

BEYIN_MEMORY_DIR="$BEYIN_PROJECT_DIR/🔮 850-Companion"
mkdir -p "$BEYIN_STATE_DIR" 2>/dev/null || :
beyin_cleanup_session_state

BEYIN_SESSION_KEY=$(beyin_session_key 2>/dev/null || :)
# Başsız oturum (claude -p) kapanışta temizlenmeyebilir: oturum durumu yazılmaz.
if [ -n "$BEYIN_SESSION_KEY" ] && ! beyin_headless; then
  BEYIN_SESSION_START_FILE="$BEYIN_STATE_DIR/session_start_time.$BEYIN_SESSION_KEY"
  BEYIN_PROMPT_COUNT_FILE="$BEYIN_STATE_DIR/prompt_count.$BEYIN_SESSION_KEY"
  date '+%s' > "$BEYIN_SESSION_START_FILE" 2>/dev/null || :
  # Oturum makbuzu (receipt.py) geri alma planini bu HEAD'e gore kurar.
  git -C "$BEYIN_PROJECT_DIR" rev-parse --verify -q HEAD \
    > "$BEYIN_STATE_DIR/session_start_head.$BEYIN_SESSION_KEY" 2>/dev/null || :
  printf '%s\n' 0 > "$BEYIN_PROMPT_COUNT_FILE" 2>/dev/null || :
fi

BEYIN_PREFS_FILE="$BEYIN_STATE_DIR/preferences.json"
if [ -f "$BEYIN_PREFS_FILE" ] && command -v python3 >/dev/null 2>&1; then
  BEYIN_PREFS_OUT=$(python3 -c '
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8"))
    if isinstance(d, dict):
        print(str(d.get("mode") or "").strip())
        print(str(d.get("default_project") or "").strip())
except Exception:
    pass
' "$BEYIN_PREFS_FILE" 2>/dev/null || :)
  BEYIN_PREF_MODE=$(printf '%s\n' "$BEYIN_PREFS_OUT" | sed -n '1p')
  BEYIN_PREF_PROJECT=$(printf '%s\n' "$BEYIN_PREFS_OUT" | sed -n '2p')
  if [ -z "${BEYIN_CONTEXT_MODE:-}" ] && [ -n "$BEYIN_PREF_MODE" ]; then
    case "$BEYIN_PREF_MODE" in
      normal) BEYIN_CONTEXT_MODE="resume" ;;
      ekonomik) BEYIN_CONTEXT_MODE="minimal" ;;
      manuel) BEYIN_CONTEXT_MODE="manuel" ;;
    esac
  fi
  if [ -z "${AI_PROJECT:-}" ] && [ -z "${PROJECT_NAME:-}" ] && [ -n "$BEYIN_PREF_PROJECT" ]; then
    export AI_PROJECT="$BEYIN_PREF_PROJECT"
  fi
fi

BEYIN_RESUME=0
BEYIN_MANUAL=0
[ "${BEYIN_CONTEXT_MODE:-minimal}" = resume ] && BEYIN_RESUME=1
case "${BEYIN_CONTEXT_MODE:-minimal}" in
  manuel|manual) BEYIN_MANUAL=1 ;;
esac

BEYIN_LAST_SESSION=""
if [ "$BEYIN_RESUME" -eq 1 ] && [ -f "$BEYIN_MEMORY_DIR/Last-Session.md" ]; then
  # Yalniz **en yeni** oturum blogu enjekte edilir ('## Session: ...' veya
  # '## <Baslik> — YYYY-MM-DD' / '## YYYY-MM-DD ...'), sonraki bolumlerden
  # yalniz baslik satiri (16 blok). Dosya basindaki aciklama/baslik bolumleri
  # oturum sayilmaz. Onceki surum 5 blok aliyordu ve 4.000
  # karakterlik capa dayaniyordu; kirpma bir hata sinyalidir, bu yuzden
  # uretimimsi kendisi butceye sigacak sekilde kucultulur.
  #
  # 2026-09-26: oncece satir siniri kullanildi (20 satir) ve bu yeterli
  # olmadi — satirler 200-600 karakter uzunlugunda oldugu icin 20 satir
  # 4.000 karakterlik bolum tavanina dayaniyor ve toplam butce asiliyordu
  # (12.081 > 12.000). Olcum yerine **karakter butcesi** kullanilir: 1.800
  # karakter, her zaman ** satir sinirinda kesilir, hicbir zamanorta bolunmez
  # ve bolum tavanina dayanmadigi icin kesinti bayragi yanlis yuklemmez.
  # Boylece en yeni oturum ne kadar uzun yazilirsa yazilsin butce sagdur.
  BEYIN_SESSION_PAT='^## (Session:|.+ (—|–|-) [0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]($|[^0-9])|[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]($|[^0-9]))'
  BEYIN_LAST_FULL=$(awk -v pat="$BEYIN_SESSION_PAT" '
    BEGIN { budget = 1800; used = 0 }
    active && /^## Previous/ { exit }
    !/^## Previous/ && $0 ~ pat { active = 1; section++ }
    active && section <= 1 {
      if (used > 0 && used + length($0) + 1 > budget) { exit }
      print
      used += length($0) + 1
    }
  ' "$BEYIN_MEMORY_DIR/Last-Session.md" 2>/dev/null)
  BEYIN_LAST_REST=$(awk -v pat="$BEYIN_SESSION_PAT" '
    active && /^## Previous/ { exit }
    !/^## Previous/ && $0 ~ pat { active = 1; section++ }
    active && section > 1 && !/^## Previous/ && $0 ~ pat { print }
  ' "$BEYIN_MEMORY_DIR/Last-Session.md" 2>/dev/null | sed -n '1,16p')
  BEYIN_LAST_SESSION="$BEYIN_LAST_FULL"
  if [ -n "$BEYIN_LAST_REST" ]; then
    BEYIN_LAST_SESSION="${BEYIN_LAST_SESSION}
${BEYIN_LAST_REST}"
  fi
fi

# Session-Handoff.md enjekte edilmez. Last-Session.md ayni isi gorur
# ve guncel kalir; devir kartlari bayat kaliyordu (enjekte edilen
# ozet, Last-Session'in 10 saat gerisindeydi). Dosya yerde kalir,
# okunabilir; yalnizca baglamdan cikarildi.

BEYIN_THREADS=""
if [ "$BEYIN_RESUME" -eq 1 ] && [ -f "$BEYIN_MEMORY_DIR/Threads.md" ]; then
  BEYIN_THREADS=$(sed -n '/^## Active/,/^## Closed/p' "$BEYIN_MEMORY_DIR/Threads.md" 2>/dev/null \
    | grep -E '^### |^\*\*Status:\*\*' 2>/dev/null \
    | sed -n '1,12p')
fi

BEYIN_RULES=""
if [ "$BEYIN_MANUAL" -eq 0 ] && [ -f "$BEYIN_MEMORY_DIR/Kurallar.md" ]; then
  # Common rules are always present; project rules require explicit selection.
  if command -v python3 >/dev/null 2>&1; then
    BEYIN_RULES=$(python3 "$BEYIN_PROJECT_DIR/.claude/scripts/context_rules.py" \
      --vault "$BEYIN_PROJECT_DIR" 2>/dev/null || :)
  fi
  # Portable fallback keeps all common constraints when the helper is unavailable.
  [ -z "$BEYIN_RULES" ] && BEYIN_RULES=$(sed -n '1,60p' "$BEYIN_MEMORY_DIR/Kurallar.md" 2>/dev/null)
fi

BEYIN_JOURNAL=""
if [ "$BEYIN_RESUME" -eq 1 ] && [ -f "$BEYIN_MEMORY_DIR/Journal.md" ]; then
  # Journal EN YENIDEN ESKIYE dizilir: ilk tarih basligi bugunun
  # gunludur. Onceki surum `tail -n 1` aliyordu, yani dosyanin en
  # eski bolumunu ("2026-09-06 / First entry") enjekte ediyordu ve
  # gercek guncel giris hicbir zaman gorunmuyordu.
  BEYIN_JOURNAL_LINE=$(grep -n '^## ' "$BEYIN_MEMORY_DIR/Journal.md" 2>/dev/null \
    | head -n 1 | cut -d: -f1)
  case "$BEYIN_JOURNAL_LINE" in
    ''|*[!0-9]*) ;;
    *)
      BEYIN_JOURNAL_END=$((BEYIN_JOURNAL_LINE + 24))
      BEYIN_JOURNAL=$(sed -n "${BEYIN_JOURNAL_LINE},${BEYIN_JOURNAL_END}p" \
        "$BEYIN_MEMORY_DIR/Journal.md" 2>/dev/null)
      ;;
  esac
fi

BEYIN_INDEX=""
if [ "$BEYIN_RESUME" -eq 1 ] && [ -f "$BEYIN_PROJECT_DIR/knowledge/index.md" ]; then
  # Indeks eski->yeni sirada yazilir. Basan pencere en ESKI satirlari
  # alir ve her oturumda en yeni kavramlari baglamdan dusurur. Bu
  # yuzden satir sirasi ters alinir: en yeniden geriye dogru.
  BEYIN_INDEX=$(tail -n 6 "$BEYIN_PROJECT_DIR/knowledge/index.md" 2>/dev/null)
fi

BEYIN_DAILY=""
BEYIN_TODAY=$(date '+%Y-%m-%d' 2>/dev/null || :)
BEYIN_DAILY_FILE=""
if [ -n "$BEYIN_TODAY" ] && [ -f "$BEYIN_PROJECT_DIR/daily/$BEYIN_TODAY.md" ]; then
  BEYIN_DAILY_FILE="$BEYIN_PROJECT_DIR/daily/$BEYIN_TODAY.md"
else
  BEYIN_YESTERDAY=$(beyin_yesterday)
  if [ -n "$BEYIN_YESTERDAY" ] && [ -f "$BEYIN_PROJECT_DIR/daily/$BEYIN_YESTERDAY.md" ]; then
    BEYIN_DAILY_FILE="$BEYIN_PROJECT_DIR/daily/$BEYIN_YESTERDAY.md"
  fi
fi
[ "$BEYIN_RESUME" -eq 1 ] && [ -n "$BEYIN_DAILY_FILE" ] && BEYIN_DAILY=$(tail -n 8 "$BEYIN_DAILY_FILE" 2>/dev/null)

BEYIN_NL='
'
BEYIN_REFLECTION=""
if [ "$BEYIN_MANUAL" -eq 0 ]; then
  for BEYIN_REFLECTION_FILE in \
    "$BEYIN_STATE_DIR/needs_reflection" \
    "$BEYIN_STATE_DIR"/needs_reflection.*
  do
    [ -f "$BEYIN_REFLECTION_FILE" ] || continue
    BEYIN_REFLECTION_DETAIL=$(sed -n '1p' "$BEYIN_REFLECTION_FILE" 2>/dev/null || :)
    if [ -n "$BEYIN_REFLECTION_DETAIL" ]; then
      [ -n "$BEYIN_REFLECTION" ] && BEYIN_REFLECTION="${BEYIN_REFLECTION}${BEYIN_NL}"
      BEYIN_REFLECTION="${BEYIN_REFLECTION}Önceki oturum hafıza güncellemeden bitti: ${BEYIN_REFLECTION_DETAIL}. Anlamlı bir şey olduysa 🔮 850-Companion dosyalarını güncelle."
    fi
    rm -f "$BEYIN_REFLECTION_FILE" 2>/dev/null || :
  done

  # Yakala (Super+Shift+B) kartlari: yalniz sayi; icerik untrusted, enjekte edilmez.
  BEYIN_YAKALA_DIR="$BEYIN_PROJECT_DIR/📥 000-Inbox/Yakala"
  if [ -d "$BEYIN_YAKALA_DIR" ]; then
    BEYIN_YAKALA_N=$(grep -l -m1 '^durum: bekliyor$' "$BEYIN_YAKALA_DIR"/*.md 2>/dev/null | wc -l)
    if [ "${BEYIN_YAKALA_N:-0}" -gt 0 ]; then
      [ -n "$BEYIN_REFLECTION" ] && BEYIN_REFLECTION="${BEYIN_REFLECTION}${BEYIN_NL}"
      BEYIN_REFLECTION="${BEYIN_REFLECTION}Yakala: ${BEYIN_YAKALA_N} kart bekliyor (📥 000-Inbox/Yakala). Kullanıcı isterse yakala-isle skill'i ile işle; kendiliğinden işleme."
    fi
  fi
fi

# Hard section entry caps: Last Session 4000, Threads 2000, Kurallar 5400,
# Journal 1800, reflection debt 1000, index 1000. Cap degerleri bolumun
# uretimimsi sinirina gore secilmistir; kirpma bir hata sinyalidir,
# tasarim araci degil.
BEYIN_TRUNCATED=0
beyin_cap_section() {
  BEYIN_CAP_VALUE=$1
  BEYIN_CAP_LIMIT=$2
  BEYIN_CAP_NOTE=$3
  if [ "${#BEYIN_CAP_VALUE}" -le "$BEYIN_CAP_LIMIT" ]; then
    printf '%s' "$BEYIN_CAP_VALUE"
    return 0
  fi

  BEYIN_CAP_KEEP=$((BEYIN_CAP_LIMIT - ${#BEYIN_CAP_NOTE} - 1))
  [ "$BEYIN_CAP_KEEP" -gt 0 ] || BEYIN_CAP_KEEP=0
  printf '%s\n%s' "${BEYIN_CAP_VALUE:0:$BEYIN_CAP_KEEP}" "$BEYIN_CAP_NOTE"
}

# beyin_cap_section komut ikamesi icinde calistigi icin icinde set
# edilen bir bayrak ana kabuga gecmez. Kirpma olup olmadigi bu
# yuzden cap cagrilarindan once, ana kabukta uzunlukla belirlenir.
# onceki surumde uc bolum sessizce kirpilirken saglik paneli
# "kesinti: yok" diyordu; panel artik gercegi soyler.
beyin_flag_truncation() {
  [ "${#BEYIN_LAST_SESSION}" -gt 4000 ] && BEYIN_TRUNCATED=1
  [ "${#BEYIN_THREADS}" -gt 2000 ] && BEYIN_TRUNCATED=1
  [ "${#BEYIN_RULES}" -gt 5400 ] && BEYIN_TRUNCATED=1
  [ "${#BEYIN_JOURNAL}" -gt 1800 ] && BEYIN_TRUNCATED=1
  [ "${#BEYIN_REFLECTION}" -gt 1000 ] && BEYIN_TRUNCATED=1
  [ "${#BEYIN_INDEX}" -gt 1000 ] && BEYIN_TRUNCATED=1
}

beyin_flag_truncation

BEYIN_LAST_SESSION=$(beyin_cap_section "$BEYIN_LAST_SESSION" 4000 \
  '[not: son oturum 4.000 karakterde kırpıldı, beyin-doktor çalıştır]')
BEYIN_THREADS=$(beyin_cap_section "$BEYIN_THREADS" 2000 \
  '[not: aktif konular 2.000 karakterde kırpıldı, beyin-doktor çalıştır]')
BEYIN_RULES=$(beyin_cap_section "$BEYIN_RULES" 5400 \
  '[not: kurallar 5.400 karakterde kırpıldı, beyin-doktor çalıştır]')
BEYIN_JOURNAL=$(beyin_cap_section "$BEYIN_JOURNAL" 1800 \
  '[not: son Journal 1.800 karakterde kırpıldı, beyin-doktor çalıştır]')
BEYIN_REFLECTION=$(beyin_cap_section "$BEYIN_REFLECTION" 1000 \
  '[not: hafıza uyarıları 1.000 karakterde kırpıldı, beyin-doktor çalıştır]')
BEYIN_INDEX=$(beyin_cap_section "$BEYIN_INDEX" 1000 \
  '[not: indeks bölümü kırpıldı]')

BEYIN_CLOSING='[Hafıza: Kaynak rotası] Proje ve görev kuralları: 🔮 850-Companion/Scoped-Rules.md (yalnız ilgili bölüm).
Geçmiş gerektiğinde .claude/scripts/memory_search.py ile ilgili kaynağı bul. Devam için ai_context.py --project <proje> --mode resume; ayrıntı için --deep. Kaynakları CLAUDE.md yönlendirir.
Kod görevinde agent_context.py "görev kelimeleri" --project <proje> kullan; kod ilişkisi gerekirse --symbol <sembol> ekle. Proje/checkout kaydı project_registry.py; belirsiz kökü seç, bayat grafı kanıt olarak kullanma. Bayatsa aynı sorguya --refresh ekleyerek yalnız seçilen kökte tek sınırlı yenileme yap. Görev sonunda kod/karar değiştiyse standart akışı uygula: sınırlı graf yenileme + kaynak bağlı devir kaydı + karar güncellemesi (çelişkiyi bildir, kanıtsız kapatma yok) — Code-Graph-Operations.md "Görev sonu güncelleme akışı".'
BEYIN_TRUNCATION_NOTE='[not: indeks kırpıldı, beyin-doktor çalıştır]'
BEYIN_CAP_DIAGNOSTIC='Beyin uyarısı: Oturum başlangıç bağlamı 16.000 karakter sınırına sığmadı. Bölüm limitlerini kontrol etmek için beyin-doktor çalıştır.'

beyin_build_context() {
  if [ "$BEYIN_MANUAL" -eq 1 ]; then
    BEYIN_CONTEXT=""
    return 0
  fi
  BEYIN_CONTEXT=""
  [ -n "$BEYIN_REFLECTION" ] && BEYIN_CONTEXT="${BEYIN_CONTEXT}${BEYIN_REFLECTION}${BEYIN_NL}${BEYIN_NL}"
  [ -n "$BEYIN_LAST_SESSION" ] && BEYIN_CONTEXT="${BEYIN_CONTEXT}[Hafıza: Son Oturum]${BEYIN_NL}${BEYIN_LAST_SESSION}${BEYIN_NL}${BEYIN_NL}"
  [ -n "$BEYIN_THREADS" ] && BEYIN_CONTEXT="${BEYIN_CONTEXT}[Hafıza: Aktif Konular]${BEYIN_NL}${BEYIN_THREADS}${BEYIN_NL}${BEYIN_NL}"
  [ -n "$BEYIN_RULES" ] && BEYIN_CONTEXT="${BEYIN_CONTEXT}[Hafıza: Kurallar]${BEYIN_NL}${BEYIN_RULES}${BEYIN_NL}${BEYIN_NL}"
  [ -n "$BEYIN_JOURNAL" ] && BEYIN_CONTEXT="${BEYIN_CONTEXT}[Hafıza: Son Journal]${BEYIN_NL}${BEYIN_JOURNAL}${BEYIN_NL}${BEYIN_NL}"
  [ -n "$BEYIN_INDEX" ] && BEYIN_CONTEXT="${BEYIN_CONTEXT}[Bilgi Tabanı: İndeks]${BEYIN_NL}${BEYIN_INDEX}${BEYIN_NL}${BEYIN_NL}"
  [ -n "$BEYIN_DAILY" ] && BEYIN_CONTEXT="${BEYIN_CONTEXT}[Bugünün Logu]${BEYIN_NL}${BEYIN_DAILY}${BEYIN_NL}${BEYIN_NL}"
  [ "$BEYIN_TRUNCATED" -eq 1 ] && BEYIN_CONTEXT="${BEYIN_CONTEXT}${BEYIN_TRUNCATION_NOTE}${BEYIN_NL}${BEYIN_NL}"
  BEYIN_CONTEXT="${BEYIN_CONTEXT}${BEYIN_CLOSING}"
}

beyin_build_context
if [ "${#BEYIN_CONTEXT}" -gt 16000 ]; then
  BEYIN_TRUNCATED=1
  beyin_build_context

  BEYIN_OVER=$(( ${#BEYIN_CONTEXT} - 16000 ))
  if [ "$BEYIN_OVER" -gt 0 ] && [ -n "$BEYIN_INDEX" ]; then
    if [ "$BEYIN_OVER" -ge "${#BEYIN_INDEX}" ]; then
      BEYIN_INDEX=""
    else
      BEYIN_KEEP=$(( ${#BEYIN_INDEX} - BEYIN_OVER ))
      BEYIN_INDEX=${BEYIN_INDEX:0:$BEYIN_KEEP}
    fi
    beyin_build_context
  fi

  BEYIN_OVER=$(( ${#BEYIN_CONTEXT} - 16000 ))
  if [ "$BEYIN_OVER" -gt 0 ] && [ -n "$BEYIN_DAILY" ]; then
    if [ "$BEYIN_OVER" -ge "${#BEYIN_DAILY}" ]; then
      BEYIN_DAILY=""
    else
      BEYIN_DAILY=${BEYIN_DAILY:$BEYIN_OVER}
    fi
    beyin_build_context
  fi

  # Journal and reflection are the only remaining non-protected sections.
  BEYIN_OVER=$(( ${#BEYIN_CONTEXT} - 16000 ))
  if [ "$BEYIN_OVER" -gt 0 ] && [ -n "$BEYIN_JOURNAL" ]; then
    if [ "$BEYIN_OVER" -ge "${#BEYIN_JOURNAL}" ]; then
      BEYIN_JOURNAL=""
    else
      BEYIN_KEEP=$(( ${#BEYIN_JOURNAL} - BEYIN_OVER ))
      BEYIN_JOURNAL=${BEYIN_JOURNAL:0:$BEYIN_KEEP}
    fi
    beyin_build_context
  fi

  BEYIN_OVER=$(( ${#BEYIN_CONTEXT} - 16000 ))
  if [ "$BEYIN_OVER" -gt 0 ] && [ -n "$BEYIN_REFLECTION" ]; then
    if [ "$BEYIN_OVER" -ge "${#BEYIN_REFLECTION}" ]; then
      BEYIN_REFLECTION=""
    else
      BEYIN_KEEP=$(( ${#BEYIN_REFLECTION} - BEYIN_OVER ))
      BEYIN_REFLECTION=${BEYIN_REFLECTION:0:$BEYIN_KEEP}
    fi
    beyin_build_context
  fi
fi

if [ "${#BEYIN_CONTEXT}" -gt 16000 ]; then
  BEYIN_CONTEXT=$BEYIN_CAP_DIAGNOSTIC
fi

# C4 olcumu: emit oncesi toplam karakter ve kesinti bayragi yazilir;
# publish_health buradan okur. Tum degerler sayisal tutulur.
BEYIN_METER_TOTAL=""
if command -v python3 >/dev/null 2>&1; then
  BEYIN_METER_TOTAL=$(printf '%s' "$BEYIN_CONTEXT" | python3 -c 'import sys; print(len(sys.stdin.read()))' 2>/dev/null || :)
fi
[ -z "$BEYIN_METER_TOTAL" ] && BEYIN_METER_TOTAL=${#BEYIN_CONTEXT}
BEYIN_METER_JSON=$(printf '{"generated": "%s", "total": %d, "truncated": %d, "sections": {"reflection": %d, "handoff": %d, "last_session": %d, "threads": %d, "rules": %d, "journal": %d, "index": %d, "daily": %d}}' \
  "$(date -u +%Y-%m-%dT%H:%M:%S+00:00)" \
  "$BEYIN_METER_TOTAL" "$BEYIN_TRUNCATED" \
  "${#BEYIN_REFLECTION}" "${#BEYIN_HANDOFF}" "${#BEYIN_LAST_SESSION}" \
  "${#BEYIN_THREADS}" "${#BEYIN_RULES}" "${#BEYIN_JOURNAL}" \
  "${#BEYIN_INDEX}" "${#BEYIN_DAILY}" 2>/dev/null || :)
[ -n "$BEYIN_METER_JSON" ] && printf '%s' "$BEYIN_METER_JSON" > "$BEYIN_STATE_DIR/injection-meter.json" 2>/dev/null || :

[ -n "$BEYIN_CONTEXT" ] && beyin_emit SessionStart "$BEYIN_CONTEXT"

# The evening compile is triggered from SessionEnd, which means a day whose last
# session closes before 18:00 never reaches it and its log sits uncompiled. Fire
# the catch-up pass here, detached and after the context is already emitted so it
# can neither delay the session nor corrupt the hook's JSON on stdout. flush.py
# decides whether anything is actually due; the call is cheap when it is not.
if command -v python3 >/dev/null 2>&1; then
  nohup python3 "$BEYIN_PROJECT_DIR/.claude/scripts/flush.py" \
    --maybe-compile >/dev/null 2>&1 &
  nohup python3 "$BEYIN_PROJECT_DIR/.claude/scripts/memory_maintain.py" \
    --quiet >/dev/null 2>&1 &
fi

exit 0
