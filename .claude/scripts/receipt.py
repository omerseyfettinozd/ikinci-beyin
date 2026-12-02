#!/usr/bin/env python3
"""Oturum makbuzu: oturum boyunca kasada ne değişti, nasıl geri alınır.

SessionEnd kancası arka planda çağırır. Model çağırmaz; yalnız dosya mtime'ı ve
git'e bakar. Geri alma planı yalnız ÖNERİDİR, hiçbir zaman otomatik uygulanmaz.

Not: aynı anda başka oturum/otomasyon da kasaya yazabilir; makbuz "bu zaman
aralığında değişenler"i gösterir, kesin sahiplik iddia etmez.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from _portalock import exclusive, lock_path_for  # noqa: E402

VAULT = SCRIPTS.parents[1]
STATE = SCRIPTS / ".state"
MAKBUZ_MD = Path("🎯 100-Command-Center") / "Oturum-Makbuzlari.md"
MAX_BLOK = 30
MAX_DOSYA_LISTE = 40

ATLA_DIZIN = {".git", "node_modules", "__pycache__", ".obsidian", ".trash"}
ATLA_ON_EK = (
    ".claude/scripts/.state",
    ".claude/worktrees",
    "📥 000-Inbox/Yakala",
    "📦 900-Archive/Yakala",
)
# Bakım/derleme betiklerinin kendiliğinden yeniden ürettiği dosyalar.
MAKINE = {
    "🔮 850-Companion/Memory-Records.json",
    "🔮 850-Companion/Memory-Records-Arsiv.json",
    "🔮 850-Companion/Action-Queue.md",
    "🔮 850-Companion/Decision-Log.md",
    "🔮 850-Companion/Open-Loops.md",
    "🔮 850-Companion/Memory-Review.md",
    "🔮 850-Companion/Score-Report.md",
    "🎯 100-Command-Center/Auto-Status.md",
    "🎯 100-Command-Center/Automation-Health.md",
    "knowledge/log.md",
    "knowledge/Concept-Queue.md",
    str(MAKBUZ_MD),
}


def _git(vault: Path, *args: str) -> str | None:
    try:
        r = subprocess.run(["git", "-C", str(vault), *args], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def degisenler(vault: Path, baslangic: float) -> list[str]:
    """Başlangıçtan sonra değişen dosyalar (kasa köküne göre, sıralı)."""
    sonuc: list[str] = []
    for kok, dizinler, dosyalar in os.walk(vault):
        rel_kok = os.path.relpath(kok, vault)
        rel_kok = "" if rel_kok == "." else rel_kok
        dizinler[:] = [
            d for d in dizinler
            if d not in ATLA_DIZIN
            and not any(os.path.join(rel_kok, d).startswith(o) for o in ATLA_ON_EK)
        ]
        for ad in dosyalar:
            if ad.endswith((".lock", ".tmp")) or ad.startswith(".") or ".bak-" in ad:
                continue
            yol = os.path.join(kok, ad)
            try:
                st = os.lstat(yol)
            except OSError:
                continue
            if st.st_mtime >= baslangic:
                sonuc.append(os.path.join(rel_kok, ad) if rel_kok else ad)
    return sorted(sonuc)


def izlenen_mi(vault: Path, bas: str | None, rel: str) -> bool:
    if not bas:
        return False
    return _git(vault, "cat-file", "-e", f"{bas}:{rel}") is not None


def olustur(vault: Path, baslangic: float, bas: str | None, anahtar: str, bitis: float | None = None) -> dict | None:
    bitis = bitis if bitis is not None else dt.datetime.now().timestamp()
    dosyalar = degisenler(vault, baslangic)
    # daily/ günlüklerini flush.py otomatik yazar.
    makine_mi = lambda f: f in MAKINE or f.startswith("daily/")  # noqa: E731
    insan = [f for f in dosyalar if not makine_mi(f)]
    makine = [f for f in dosyalar if makine_mi(f)]
    commitler: list[dict] = []
    if bas:
        cikti = _git(vault, "log", "--format=%h%x09%s", f"{bas}..HEAD") or ""
        for satir in cikti.splitlines():
            h, _, s = satir.partition("\t")
            if h:
                commitler.append({"hash": h, "mesaj": s})
    if not insan and not commitler:
        return None  # yalnız makine dosyaları değiştiyse makbuz gereksiz
    plan: list[str] = []
    for c in commitler:
        plan.append(f"git revert --no-edit {c['hash']}  # {c['mesaj'][:60]}")
    # Commitlenmis ve sonra degismemis dosyalari revert zaten geri alir.
    kirli: set[str] | None = None
    if commitler:
        durum = _git(vault, "status", "--porcelain", "-z", "--untracked-files=all")
        if durum is not None:
            kirli = {g[3:] for g in durum.split("\0") if len(g) > 3}
    for f in insan:
        if kirli is not None and f not in kirli:
            continue
        if izlenen_mi(vault, bas, f):
            plan.append(f'git restore --source={bas} -- "{f}"')
        else:
            plan.append(f'# yeni dosya, istenirse çöpe: gio trash "{f}"')
    return {
        "anahtar": anahtar[:12],
        "baslangic": dt.datetime.fromtimestamp(baslangic).astimezone().isoformat(timespec="seconds"),
        "bitis": dt.datetime.fromtimestamp(bitis).astimezone().isoformat(timespec="seconds"),
        "bas": bas,
        "commitler": commitler,
        "dosyalar": insan,
        "makine_dosyalari": makine,
        "geri_alma_plani": plan,
    }


def md_blok(m: dict) -> str:
    bas = m["baslangic"][:16].replace("T", " ")
    bit = m["bitis"][11:16]
    satirlar = [f"## {bas}–{bit} · oturum {m['anahtar'][:8]}", ""]
    if m["commitler"]:
        satirlar.append("**Commitler:** " + ", ".join(f"`{c['hash']}` {c['mesaj']}" for c in m["commitler"][:10]))
    if m["dosyalar"]:
        gosterilen = m["dosyalar"][:MAX_DOSYA_LISTE]
        satirlar.append(f"**Değişen dosyalar ({len(m['dosyalar'])}):** " + ", ".join(f"`{f}`" for f in gosterilen)
                        + (" …" if len(m["dosyalar"]) > MAX_DOSYA_LISTE else ""))
    if m["makine_dosyalari"]:
        satirlar.append(f"**Makine dosyaları:** {len(m['makine_dosyalari'])} (bakım yeniden üretir)")
    satirlar += ["", "<details><summary>Geri alma planı (otomatik uygulanmaz)</summary>", "", "```sh"]
    satirlar += m["geri_alma_plani"][:60]
    satirlar += ["```", "", "</details>", ""]
    return "\n".join(satirlar) + "\n"


BASLIK = """---
title: Oturum makbuzları
type: machine-receipts
---

# Oturum makbuzları

Her oturum sonunda kasada değişenler ve geri alma önerisi (`receipt.py`). Aynı aralıkta başka oturumların yazdıkları da görünebilir. Son {n} makbuz burada; tamamı `.claude/scripts/.state/receipts/` altında.

""".replace("{n}", str(MAX_BLOK))


def _atomik(yol: Path, metin: str) -> None:
    yol.parent.mkdir(parents=True, exist_ok=True)
    fd, ad = tempfile.mkstemp(prefix=f".{yol.name}.", dir=yol.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as h:
            h.write(metin)
        os.replace(ad, yol)
    finally:
        try:
            os.unlink(ad)
        except FileNotFoundError:
            pass


def kaydet(vault: Path, m: dict, state: Path) -> Path:
    gun = m["bitis"][:10]
    js = state / "receipts" / gun / f"{m['bitis'][11:19].replace(':', '')}-{m['anahtar'][:8]}.json"
    _atomik(js, json.dumps(m, ensure_ascii=False, indent=2) + "\n")
    md = vault / MAKBUZ_MD
    kilit = lock_path_for(md)
    kilit.parent.mkdir(parents=True, exist_ok=True)
    with kilit.open("a+b") as h, exclusive(h):
        eski = md.read_text(encoding="utf-8") if md.is_file() else ""
        govde = eski.split("\n## ", 1)
        bloklar = ("## " + govde[1]).split("\n## ") if len(govde) == 2 else []
        bloklar = [b if b.startswith("## ") else "## " + b for b in bloklar if b.strip()]
        yeni = [md_blok(m).rstrip("\n")] + [b.rstrip("\n") for b in bloklar][: MAX_BLOK - 1]
        _atomik(md, BASLIK + "\n\n".join(yeni) + "\n")
    return js


def son(state: Path, n: int) -> list[dict]:
    yollar = sorted((state / "receipts").glob("*/*.json"), reverse=True)[:n]
    out = []
    for y in yollar:
        try:
            out.append(json.loads(y.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return out


DEVIR = "🔮 850-Companion/Last-Session.md"


def devir_eksik(m: dict) -> list[str]:
    """Proje notu değişti ama Last-Session yazılmadıysa değişen proje notlarını döndür."""
    if DEVIR in m["dosyalar"]:
        return []
    return [f[len("300-Projects/"):-3] for f in m["dosyalar"]
            if f.startswith("300-Projects/") and f.endswith(".md") and f.count("/") == 1]


def devir_uyarisi_yaz(state: Path, m: dict) -> Path | None:
    """Sonraki oturum açılışında gösterilecek uyarı (session-start needs_reflection.* okur)."""
    notlar = devir_eksik(m)
    if not notlar:
        return None
    yol = state / f"needs_reflection.makbuz-{m['anahtar'][:8]}"
    metin = (f"devir notu yazılmadı; değişen proje notları: {', '.join(notlar[:6])}"
             f"{' …' if len(notlar) > 6 else ''}. Gerekiyorsa Last-Session'a kısa giriş ekle")
    _atomik(yol, metin + "\n")
    return yol


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Oturum makbuzu üret")
    ap.add_argument("--baslangic", type=float, required=True, help="oturum başlangıcı (epoch)")
    ap.add_argument("--bas", default="", help="oturum başındaki git HEAD")
    ap.add_argument("--anahtar", default="elle")
    a = ap.parse_args(argv)
    if a.baslangic <= 0:
        return 0
    m = olustur(VAULT, a.baslangic, a.bas or None, a.anahtar)
    if m is None:
        return 0
    print(kaydet(VAULT, m, STATE))
    devir_uyarisi_yaz(STATE, m)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
