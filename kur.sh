#!/usr/bin/env bash
# İkinci Beyin kurulumu: bu klasörü kendi kasan yapar.
#
#   ./kur.sh               ajan bağlantılarını ve proje kaydını kurar
#   ./kur.sh --otomasyon   + systemd zamanlayıcıları (bakım, yerel yedek, sabah özeti)
#   ./kur.sh --test        + test takımını koşar (~2 dk)
set -euo pipefail
KASA="$(cd "$(dirname "$0")" && pwd)"
cd "$KASA"
OTOMASYON=0; TEST=0
for a in "$@"; do
  case "$a" in
    --otomasyon) OTOMASYON=1 ;;
    --test) TEST=1 ;;
    -h|--help) sed -n '2,7p' "$0"; exit 0 ;;
    *) echo "bilinmeyen argüman: $a" >&2; exit 2 ;;
  esac
done
command -v python3 >/dev/null || { echo "python3 gerekli (3.11+)" >&2; exit 1; }
command -v git >/dev/null || { echo "git gerekli" >&2; exit 1; }

echo "== Kasa: $KASA"
[ -d .git ] || { git init -q && echo "  git deposu başlatıldı"; }

echo "== Ajan bağlantıları"
# Claude Code: .claude/settings.json kancaları $CLAUDE_PROJECT_DIR ile çalışır; ek iş yok.
sed -i "s|__KASA__|$KASA|g" .agents/mcp.json .agents/hooks.json .codex/hooks.json 2>/dev/null || true
python3 .claude/scripts/render_codex_hooks.py --vault "$KASA" >/dev/null && echo "  Codex kancaları: .codex/hooks.json"
python3 .claude/scripts/render_antigravity_hooks.py --vault "$KASA" >/dev/null && echo "  Antigravity kancaları: .agents/hooks.json"

echo "== Proje kaydı"
python3 .claude/scripts/project_registry.py register --project second-brain \
  --checkout "$KASA" --source-root "$KASA/.claude/scripts" >/dev/null && echo "  second-brain -> $KASA"

if [ "$OTOMASYON" -eq 1 ]; then
  echo "== systemd zamanlayıcıları"
  python3 .claude/scripts/install_automation.py --install
fi
if [ "$TEST" -eq 1 ]; then
  echo "== Testler"
  (cd .claude/scripts && python3 -m unittest discover -p 'test_*.py' 2>&1 | tail -3)
fi

cat <<MSG

Kuruldu. Sonraki adımlar:
  1. Claude Code'u bu klasörde aç (cd "$KASA" && claude); ilk oturumda kurallar ve devir yüklenir.
  2. Başka klasörlerde de kullanmak için ~/.claude/CLAUDE.md dosyasına şunu ekle:
       Ortak hafıza: $KASA (yönlendirici: $KASA/CLAUDE.md)
  3. Kendi projelerini .claude/config/hybrid-projects.json'a ekleyip
       python3 .claude/scripts/project_registry.py register --project <kimlik> --checkout <proje-kökü>
     ile kaydet.
  4. Kişisel yedek için README'deki "Gizli yedek" bölümüne bak.
MSG
