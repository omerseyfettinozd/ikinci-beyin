#!/usr/bin/env bash
# Kasanın o anki TAM halini (commitlenmemiş dosyalar + .makine/veri dahil) gizli depodaki
# `yedek/otomatik` dalına iter. main dalına, HEAD'e ve çalışma ağacına dokunmaz.
# Değişen dosyalarda sır taraması yapar; şüpheli bulursa İTMEZ.
set -euo pipefail
KASA="$(cd "$(dirname "$0")/.." && pwd)"
cd "$KASA"
DAL="refs/heads/yedek/otomatik"
DURUM="$KASA/.claude/scripts/.state/uzak-yedek.json"
yaz_durum() { printf '{"zaman":"%s","durum":"%s","ayrinti":"%s"}\n' "$(date -Is)" "$1" "$2" > "$DURUM" 2>/dev/null || :; }

bash "$KASA/.makine/yedekle.sh" >/dev/null

INDEX="$(mktemp)"; trap 'rm -f "$INDEX"' EXIT
export GIT_INDEX_FILE="$INDEX"
git read-tree HEAD
git add -A -- . >/dev/null 2>&1
git add -f -- .makine/veri >/dev/null 2>&1
AGAC=$(git write-tree)
unset GIT_INDEX_FILE

git fetch -q origin "+$DAL:refs/remotes/origin/yedek/otomatik" 2>/dev/null || :
ONCEKI=$(git rev-parse -q --verify "refs/remotes/origin/yedek/otomatik" || git rev-parse -q --verify "$DAL" || true)
if [ -n "$ONCEKI" ] && [ "$(git rev-parse "$ONCEKI^{tree}")" = "$AGAC" ]; then
  yaz_durum ok "değişiklik yok"; echo "otomatik-yedek: değişiklik yok"; exit 0
fi

# Sır taraması: önceki yedeğe (yoksa HEAD'e) göre değişen metin dosyaları
TABAN=${ONCEKI:-HEAD}
RX='(sk-ant-[A-Za-z0-9_-]{10,}|sk-[A-Za-z0-9_-]{32,}|ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{20,}|gho_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{30,}|xox[abprs]-[A-Za-z0-9-]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY|AKIA[0-9A-Z]{16})'
SUPHELI=$(git diff --name-only -z "$TABAN" "$AGAC" | while IFS= read -r -d '' f; do
  [ -f "$f" ] && grep -IqE "$RX" -- "$f" 2>/dev/null && printf '%s\n' "$f"
done || true)
if [ -n "$SUPHELI" ]; then
  yaz_durum sir-supheli "$(printf '%s' "$SUPHELI" | head -3 | tr '\n' ' ')"
  echo "otomatik-yedek: sır şüphesi, itilmedi:" >&2; printf '%s\n' "$SUPHELI" >&2; exit 1
fi

EBEVEYN=(-p "$(git rev-parse HEAD)")
[ -n "$ONCEKI" ] && EBEVEYN=(-p "$ONCEKI" "${EBEVEYN[@]}")
COMMIT=$(git commit-tree "$AGAC" "${EBEVEYN[@]}" -m "Otomatik yedek $(date -Is) ($(hostname))")
git update-ref "$DAL" "$COMMIT"
if git push -q origin "$DAL:$DAL" 2>/dev/null; then
  yaz_durum ok "$COMMIT"; echo "otomatik-yedek: itildi $COMMIT"
else
  yaz_durum push-hatasi "$COMMIT"; echo "otomatik-yedek: push başarısız (yerelde $DAL hazır)" >&2; exit 1
fi
