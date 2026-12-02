#!/usr/bin/env bash
# Makine tarafını kasaya kopyalar: .makine/veri/ (gizli depoya gider).
# Sır dosyaları (kimlik bilgileri, oturum belirteçleri, sohbet kayıtları) ALINMAZ.
set -euo pipefail
KASA="$(cd "$(dirname "$0")/.." && pwd)"
V="$KASA/.makine/veri"
rs() { rsync -a --delete --exclude node_modules --exclude __pycache__ --exclude '.git/' --exclude '*.lock' "$@"; }
mkdir -p "$V"/{claude,gemini,systemd,kasa-disi}

# Claude Code: genel talimat, ayar, ajanlar, skill'ler, kancalar, zamanlı görevler, eklenti listesi, hafıza
for f in CLAUDE.md settings.json keybindings.json; do
  [ -f "$HOME/.claude/$f" ] && cp -pL "$HOME/.claude/$f" "$V/claude/$f"
done
for d in agents skills hooks scheduled-tasks; do
  [ -d "$HOME/.claude/$d" ] && rs "$HOME/.claude/$d/" "$V/claude/$d/"
done
mkdir -p "$V/claude/plugins"
for f in installed_plugins.json known_marketplaces.json; do
  [ -f "$HOME/.claude/plugins/$f" ] && cp -p "$HOME/.claude/plugins/$f" "$V/claude/plugins/$f"
done
rm -rf "$V/claude/memory"; mkdir -p "$V/claude/memory"
for d in "$HOME"/.claude/projects/*/memory; do
  [ -n "$(ls -A "$d" 2>/dev/null)" ] && rs "$d/" "$V/claude/memory/$(basename "$(dirname "$d")")/"
done

# Gemini / Antigravity: yapılandırma, kancalar, MCP, skill'ler (oturum belirteci hariç)
for f in config.json hooks.json mcp_config.json; do
  [ -f "$HOME/.gemini/config/$f" ] && cp -pL "$HOME/.gemini/config/$f" "$V/gemini/$f"
done
[ -f "$HOME/.gemini/settings.json" ] && cp -pL "$HOME/.gemini/settings.json" "$V/gemini/settings.json"
[ -d "$HOME/.gemini/config/skills" ] && rs "$HOME/.gemini/config/skills/" "$V/gemini/skills/"

# systemd kullanıcı birimleri
rm -f "$V"/systemd/*
for f in "$HOME"/.config/systemd/user/ikinci-beyin-*; do [ -f "$f" ] && cp -p "$f" "$V/systemd/"; done

# Kasada git dışı tutulan kişisel veriler (gizli depoda durabilir)
for d in "🔮 850-Companion/Veri-Cek" "📥 000-Inbox/Yakala" "📦 900-Archive/Yakala"; do
  if [ -d "$KASA/$d" ]; then mkdir -p "$V/kasa-disi/$d"; rs "$KASA/$d/" "$V/kasa-disi/$d/"; fi
done

# Proje depoları: yol, uzak adres, dal, son commit
{
  printf 'yol\tuzak\tdal\tcommit\n'
  for d in "$HOME"/Belgeler/*/ "$HOME"/Documents/*/ "$HOME"/projects/*/ "$HOME/dotfiles/"; do
    [ -d "$d/.git" ] || continue
    u=$(git -C "$d" remote get-url origin 2>/dev/null || true)
    [ -n "$u" ] || continue
    printf '%s\t%s\t%s\t%s\n' "${d%/}" "$u" "$(git -C "$d" rev-parse --abbrev-ref HEAD)" "$(git -C "$d" rev-parse HEAD)"
  done
} > "$V/projeler.tsv"

# Proje depolarındaki yarım iş: push edilmemiş commitler (bundle), commitlenmemiş değişiklik
# (binary yama) ve izlenmeyen dosyalar (tar, 20 MB üstü dosya alınmaz). Açık depolara itilmez;
# yalnız bu gizli yedekte durur.
RX='(sk-ant-[A-Za-z0-9_-]{10,}|sk-[A-Za-z0-9_-]{32,}|ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{20,}|gho_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{30,}|xox[abprs]-[A-Za-z0-9-]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY|AKIA[0-9A-Z]{16}|(API_?KEY|TOKEN|SECRET|PASSWORD)[A-Z_]*["'"'"' ]*[=:] *["'"'"']?[A-Za-z0-9_./+-]{16,}|(API_?KEY|TOKEN|SECRET)[A-Z_]* +[A-Za-z0-9_./+-]{24,})'
W="$V/proje-yarim"; rm -rf "$W"; mkdir -p "$W"
tail -n +2 "$V/projeler.tsv" | while IFS=$'\t' read -r yol _ _ _; do
  ad=$(basename "$yol"); h="$W/$ad"
  if git -C "$yol" rev-parse -q --verify '@{u}' >/dev/null 2>&1 && \
     [ "$(git -C "$yol" rev-list --count '@{u}..HEAD')" -gt 0 ]; then
    mkdir -p "$h"; git -C "$yol" bundle create "$h/itilmemis.bundle" '@{u}..HEAD' >/dev/null 2>&1 || true
  fi
  if ! git -C "$yol" diff --quiet HEAD 2>/dev/null; then
    mkdir -p "$h"
    if git -C "$yol" diff HEAD | grep -IqE "$RX"; then
      echo "commitlenmemiş değişiklikte sır şüphesi: yama alınmadı" > "$h/SIR-SUPHELI-ATLANDI.txt"
    else
      git -C "$yol" diff --binary HEAD > "$h/degisiklik.patch"
    fi
  fi
  izsiz=$(git -C "$yol" ls-files --others --exclude-standard -z | while IFS= read -r -d '' f; do
            [ -f "$yol/$f" ] && [ "$(stat -c %s "$yol/$f")" -le 20971520 ] || continue
            if grep -IqE "$RX" -- "$yol/$f" 2>/dev/null; then
              mkdir -p "$h"; printf '%s\n' "$f" >> "$h/SIR-SUPHELI-ATLANDI.txt"; continue
            fi
            printf '%s\0' "$f"; done | tr '\0' '\n')
  if [ -n "$izsiz" ]; then
    mkdir -p "$h"
    toplam=$(printf '%s\n' "$izsiz" | (cd "$yol" && xargs -d '\n' stat -c %s 2>/dev/null) | awk '{t+=$1} END{print t+0}')
    if [ "$toplam" -le 52428800 ]; then
      printf '%s\n' "$izsiz" | tar -C "$yol" -czf "$h/izlenmeyen.tar.gz" -T - 2>/dev/null || true
    else
      # 50 MB üstü (ör. mod arşivleri) GitHub'a sığmaz: yalnız liste tutulur.
      { echo "# $((toplam/1048576)) MB izlenmeyen dosya yedeğe alınmadı (50 MB sınırı)"; printf '%s\n' "$izsiz"; } > "$h/izlenmeyen-ATLANDI.txt"
    fi
  fi
  [ -d "$h" ] && git -C "$yol" rev-parse HEAD > "$h/TABAN"
done

# Proje kayıtları (agent_context için yerel checkout bağları)
python3 "$KASA/.claude/scripts/project_registry.py" list > "$V/proje-kayitlari.json" 2>/dev/null || true

# Sırları maskele (değerler okunmaz/yazdırılmaz)
find "$V/claude" "$V/gemini" -maxdepth 2 -name '*.json' -print0 | xargs -0 -r python3 "$KASA/.makine/sir-temizle.py"

printf '%s\n' "$HOME" > "$V/ESKI-HOME"
date -Is > "$V/SON-YEDEK"
echo "yedekle: $(du -sh "$V" | cut -f1) -> $V"
