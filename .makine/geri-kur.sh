#!/usr/bin/env bash
# Yeni/temiz makinede ikinci beyni ve çalışma ortamını geri kurar.
#
#   git clone git@github.com:<kullanici>/<gizli-kasa-deposu>.git ~/second-brain
#   ~/second-brain/.makine/geri-kur.sh            # önce ne yapacağını gösterir
#   ~/second-brain/.makine/geri-kur.sh --uygula   # uygular
#
# Ön koşul (elle, parola yöneticisinden): SSH anahtarı + `gh auth login`.
# Var olan dosyanın üzerine yazmaz; farklıysa yanına .geri-kur-oncesi yedeği bırakır.
set -euo pipefail
# 1. adım bu dosyayı yedekteki sürümle değiştirebilir; bash betiği çalışırken okuduğu
# için önce geçici bir kopyaya geçilir.
if [ -z "${GERI_KUR_KASA:-}" ]; then
  GERI_KUR_KASA="$(cd "$(dirname "$0")/.." && pwd)"; export GERI_KUR_KASA
  kopya="$(mktemp)"; cp "$0" "$kopya"
  exec bash "$kopya" "$@"
fi
KASA="$GERI_KUR_KASA"
V="$KASA/.makine/veri"
UYGULA=0; PROJELER=1; EN_SON=1; OTOMASYON=1
for a in "$@"; do
  case "$a" in
    --uygula) UYGULA=1 ;;
    --projesiz) PROJELER=0 ;;
    --main) EN_SON=0 ;;
    --otomasyonsuz) OTOMASYON=0 ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "bilinmeyen argüman: $a" >&2; exit 2 ;;
  esac
done
yap() { if [ "$UYGULA" -eq 1 ]; then "$@"; else printf '  [plan] %s\n' "$*"; fi; }
kopyala() {  # kaynak hedef
  local k="$1" h="$2"
  [ -e "$k" ] || return 0
  yap mkdir -p "$(dirname "$h")"
  yap rsync -a --checksum --backup --suffix=.geri-kur-oncesi "$k" "$h"
}

echo "== 1. Kasanın en son hali"
cd "$KASA"
git fetch -q origin 2>/dev/null || true
if [ "$EN_SON" -eq 1 ] && git rev-parse -q --verify origin/yedek/otomatik >/dev/null; then
  echo "  otomatik yedek: $(git log -1 --format='%ci %s' origin/yedek/otomatik)"
  echo "  main          : $(git log -1 --format='%ci %s' origin/main)"
  # commitlenmemiş işler dahil son anlık görüntüyü çalışma ağacına getir (main dalında kalınır)
  yap git restore --source=origin/yedek/otomatik --worktree -- .
fi

if [ ! -d "$V" ]; then
  echo "  .makine/veri yok: önce 1. adım (otomatik yedek dalı) uygulanmalı; plan bu yüzden eksik görünür."
fi

echo "== 2. Claude Code ayarları, skill'ler, hafıza"
for f in CLAUDE.md settings.json keybindings.json; do kopyala "$V/claude/$f" "$HOME/.claude/$f"; done
for d in agents skills hooks scheduled-tasks plugins; do kopyala "$V/claude/$d/" "$HOME/.claude/$d/"; done
if [ -d "$V/claude/memory" ]; then
  for d in "$V"/claude/memory/*/; do
    kopyala "$d" "$HOME/.claude/projects/$(basename "$d")/memory/"
  done
fi

echo "== 3. Gemini / Antigravity"
for f in config.json mcp_config.json; do kopyala "$V/gemini/$f" "$HOME/.gemini/config/$f"; done
kopyala "$V/gemini/settings.json" "$HOME/.gemini/settings.json"
kopyala "$V/gemini/skills/" "$HOME/.gemini/config/skills/"
if grep -rlq "GIZLI: geri kurulumda doldur" "$V" 2>/dev/null; then
  echo "  DİKKAT: şu ayarlarda maskeli sır var, parola yöneticisinden doldur:"
  grep -rl "GIZLI: geri kurulumda doldur" "$V" | sed "s|$V/|    |"
fi

echo "== 4. Git dışı kişisel veriler"
if [ -d "$V/kasa-disi" ]; then
  for d in "$V"/kasa-disi/*/; do [ -d "$d" ] && kopyala "$d" "$KASA/$(basename "$d")/"; done
  for d in "$V"/kasa-disi/*/*/; do [ -d "$d" ] && kopyala "$d" "$KASA/$(basename "$(dirname "$d")")/$(basename "$d")/"; done
fi

ESKI_HOME="$(cat "$V/ESKI-HOME" 2>/dev/null || echo "$HOME")"
echo "== 5. Proje depoları"
if [ "$PROJELER" -eq 1 ] && [ -f "$V/projeler.tsv" ]; then
  tail -n +2 "$V/projeler.tsv" | while IFS=$'\t' read -r yol uzak dal _; do
    yol="$HOME${yol#"$ESKI_HOME"}"
    if [ -d "$yol/.git" ]; then echo "  var: $yol"; continue; fi
    yap git clone -q --branch "$dal" "$uzak" "$yol" || echo "  klonlanamadı: $uzak" >&2
    y="$V/proje-yarim/$(basename "$yol")"
    if [ -d "$y" ]; then
      [ -f "$y/itilmemis.bundle" ] && yap git -C "$yol" pull -q --ff-only "$y/itilmemis.bundle" HEAD
      [ -f "$y/degisiklik.patch" ] && yap git -C "$yol" apply --binary "$y/degisiklik.patch"
      [ -f "$y/izlenmeyen.tar.gz" ] && yap tar -C "$yol" -xzf "$y/izlenmeyen.tar.gz"
    fi
  done
fi

echo "== 6. Kayıtlar ve otomasyon"
if [ -f "$V/proje-kayitlari.json" ]; then
  python3 - "$V/proje-kayitlari.json" "$HOME" "$ESKI_HOME" <<'PY' | while IFS=$'\t' read -r p c s; do
import json, sys
d = json.load(open(sys.argv[1])); home = sys.argv[2]
for b in d.get("bindings", []):
    eski = sys.argv[3]
    c, s = b["checkout"].replace(eski, home, 1), b.get("source_root", b["checkout"]).replace(eski, home, 1)
    print(b["project"], c, s, sep="\t")
PY
    [ -d "$c" ] && yap python3 "$KASA/.claude/scripts/project_registry.py" register --project "$p" --checkout "$c" --source-root "$s" >/dev/null || true
  done
fi
if [ "$OTOMASYON" -eq 1 ] && [ -d /run/systemd/system ]; then yap python3 "$KASA/.claude/scripts/install_automation.py" --install; fi
[ -x "$HOME/dotfiles/src/yakala/install.sh" ] && command -v cargo >/dev/null && yap "$HOME/dotfiles/src/yakala/install.sh"

echo
if [ "$UYGULA" -eq 0 ]; then
  echo "Bu bir plandı. Uygulamak için: $0 --uygula"
else
  echo "Bitti. Elle kalanlar: Claude/agy/gh oturum açma, maskeli sırlar, dotfiles için ~/dotfiles/install.sh (masaüstü ayarlarını değiştirir; isteyerek çalıştır)."
fi
