#!/usr/bin/env python3
""""Bugün ne yapmalıyım?" için deterministik durum özeti.

Model çağırmaz. Kaynaklar: git depoları (yarım değişiklik, push edilmemiş
commit, son commit), Last-Session'daki son girişler ("Sırada", "bekliyor"),
son değişen proje notları, Yakala kartları ve son 14 günün açık kuyruk
maddeleri. Çıktıyı `gunluk-triyaj` skill'i okuyup öncelik sırası çıkarır.

Depolar: TRIYAJ_KOKLER (":" ile ayrılmış; varsayılan "~/Belgeler:~/Documents:~/projects:~") altındaki
tek seviye git klasörleri ve kasanın kendisi.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

VAULT = Path(__file__).resolve().parents[2]
COMPANION = VAULT / "🔮 850-Companion"
PROJELER = VAULT / "300-Projects"
YAKALA = VAULT / "📥 000-Inbox" / "Yakala"
STATE = Path(__file__).resolve().parent / ".state"

ISARET = re.compile(r"(Sırada|sırada|bekliyor|Açık:|açık iş|denenmedi|kullanıcı(?:nın)? karar|gerekiyor|itilmedi|push yok)")
CUMLE = re.compile(r"(?<=[.!?])\s+")
BASLIK = re.compile(r"^## (.+?)\s+[—–-]\s+(\d{4}-\d{2}-\d{2})")
KAYNAK_TARIH = re.compile(r"daily/(\d{4}-\d{2}-\d{2})")


def _git(kok: Path, *args: str) -> str | None:
    try:
        r = subprocess.run(["git", "-C", str(kok), *args], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def depolar(kokler: list[Path]) -> list[Path]:
    bulunan: dict[str, Path] = {}
    for kok in kokler:
        if (kok / ".git").exists():
            bulunan[str(kok.resolve())] = kok
        try:
            alt = sorted(kok.iterdir())
        except OSError:
            continue
        for d in alt:
            if d.is_dir() and not d.name.startswith(".") and (d / ".git").exists():
                bulunan.setdefault(str(d.resolve()), d)
    bulunan.setdefault(str(VAULT.resolve()), VAULT)
    return list(bulunan.values())


def _porcelain_yol(satir: str) -> str:
    yol = satir[3:].strip()
    return yol.split(" -> ", 1)[-1].strip('"')


def _makine_mi(yol: str) -> bool:
    try:
        from receipt import MAKINE
    except ImportError:
        MAKINE = set()
    return yol in MAKINE or yol.startswith("daily/")


def depo_durumu(d: Path, simdi: float) -> dict | None:
    dal = _git(d, "rev-parse", "--abbrev-ref", "HEAD")
    if dal is None:
        return None
    kirli = _git(d, "-c", "core.quotepath=off", "status", "--porcelain") or ""
    ileri = _git(d, "rev-list", "--count", "@{u}..HEAD")
    son = _git(d, "log", "-1", "--format=%ct%x09%s")
    zaman, mesaj = 0.0, ""
    if son:
        z, _, mesaj = son.partition("\t")
        zaman = float(z or 0)
    return {
        "ad": d.name,
        "yol": str(d),
        "dal": dal,
        "kirli": len(yollar := [_porcelain_yol(s) for s in kirli.splitlines() if s.strip()]),
        # Bakım betiklerinin kendiliğinden yeniden ürettiği dosyalar yarım iş değildir.
        "makine": sum(1 for y in yollar if _makine_mi(y)),
        "itilmemis": int(ileri) if ileri and ileri.isdigit() else None,
        "son_commit_gun": round((simdi - zaman) / 86400, 1) if zaman else None,
        "son_commit": mesaj[:80],
    }


def son_oturumlar(n: int = 10) -> list[dict]:
    yol = COMPANION / "Last-Session.md"
    if not yol.is_file():
        return []
    out: list[dict] = []
    gecerli: dict | None = None
    for satir in yol.read_text(encoding="utf-8").splitlines():
        m = BASLIK.match(satir)
        if m:
            if gecerli:
                out.append(gecerli)
                if len(out) >= n:
                    break
            gecerli = {"baslik": m.group(1).strip(), "tarih": m.group(2), "isaretler": [], "baglanti": []}
            continue
        if satir.startswith("## "):
            if gecerli:
                out.append(gecerli)
                gecerli = None
                if len(out) >= n:
                    break
            continue
        if gecerli is None or not satir.strip():
            continue
        gecerli["baglanti"] += re.findall(r"\[\[([^\]|]+)", satir)
        for c in CUMLE.split(satir.strip()):
            if ISARET.search(c) and len(gecerli["isaretler"]) < 3:
                gecerli["isaretler"].append(c.strip()[:220])
    if gecerli and len(out) < n:
        out.append(gecerli)
    for o in out:
        o["bayat"] = bayat_mi(o)
    return out


def bayat_mi(o: dict) -> list[str]:
    """Giriş tarihinden sonraki bir günde güncellenmiş bağlı notlar (giriş bayat olabilir)."""
    try:
        gun = dt.date.fromisoformat(o["tarih"])
    except ValueError:
        return []
    yeni = []
    for b in dict.fromkeys(o.get("baglanti", [])):
        yol = VAULT / (b if b.endswith(".md") else b + ".md")
        try:
            t = dt.date.fromtimestamp(yol.stat().st_mtime)
        except OSError:
            continue
        if t > gun:
            yeni.append(f"{b} ({t.isoformat()})")
    return yeni


def son_notlar(simdi: float, n: int = 10) -> list[dict]:
    if not PROJELER.is_dir():
        return []
    notlar = []
    for p in PROJELER.glob("*.md"):
        try:
            notlar.append((p.stat().st_mtime, p.stem))
        except OSError:
            continue
    notlar.sort(reverse=True)
    return [{"not": ad, "gun": round((simdi - t) / 86400, 1)} for t, ad in notlar[:n]]


def kuyruk(bugun: dt.date, gun: int = 14, n: int = 5) -> dict:
    toplam, sorular, taze = 0, 0, []
    soru_yolu = COMPANION / "Open-Loops.md"
    if soru_yolu.is_file():
        sorular = sum(1 for x in soru_yolu.read_text(encoding="utf-8").splitlines() if x.startswith("- [ ]"))
    yol = COMPANION / "Action-Queue.md"
    if yol.is_file():
        for satir in yol.read_text(encoding="utf-8").splitlines():
            if not satir.startswith("- [ ]"):
                continue
            toplam += 1
            m = KAYNAK_TARIH.search(satir)
            if not m:
                continue
            try:
                t = dt.date.fromisoformat(m.group(1))
            except ValueError:
                continue
            if (bugun - t).days <= gun:
                metin = re.sub(r"\s+—\s+kaynak:.*$", "", satir[6:]).strip()
                metin = re.sub(r"\[([^\]]+)\]\(file://[^)]*\)", r"\1", metin)
                taze.append((t.isoformat(), metin if len(metin) <= 120 else metin[:117].rstrip() + "…"))
    taze.sort(reverse=True)
    return {"acik_toplam": toplam, "acik_soru": sorular,
            "son_gunler": [{"tarih": t, "madde": m} for t, m in taze[:n]]}


def yakala_bekleyen() -> int:
    if not YAKALA.is_dir():
        return 0
    n = 0
    for p in YAKALA.glob("*.md"):
        try:
            with p.open(encoding="utf-8") as h:
                bas = h.read(400)
        except OSError:
            continue
        if "\ndurum: bekliyor\n" in bas:
            n += 1
    return n


def devir_uyarilari(state: Path | None = None, n: int = 3) -> list[dict]:
    import receipt
    uyarilar: list[dict] = []
    for m in receipt.son(state if state is not None else STATE, n):
        eksik = receipt.devir_eksik(m)
        if eksik:
            uyarilar.append({
                "anahtar": str(m.get("anahtar") or "")[:8],
                "bitis": str(m.get("bitis") or ""),
                "notlar": eksik,
            })
    return uyarilar


def topla(kokler: list[Path] | None = None) -> dict:
    simdi = dt.datetime.now().timestamp()
    if kokler is None:
        ham = os.environ.get("TRIYAJ_KOKLER", "~/Belgeler:~/Documents:~/projects:~")
        kokler = [Path(os.path.expanduser(k)) for k in ham.split(":") if k]
    with ThreadPoolExecutor(max_workers=8) as ex:
        durumlar = [d for d in ex.map(lambda d: depo_durumu(d, simdi), depolar(kokler)) if d]
    durumlar.sort(key=lambda d: (d["son_commit_gun"] is None, d["son_commit_gun"] or 0))
    return {
        "zaman": dt.datetime.now().astimezone().isoformat(timespec="minutes"),
        "depolar": durumlar,
        "son_oturumlar": son_oturumlar(),
        "son_notlar": son_notlar(simdi),
        "kuyruk": kuyruk(dt.date.today()),
        "yakala_bekleyen": yakala_bekleyen(),
        "devir_eksikleri": devir_uyarilari(),
    }


def md(v: dict) -> str:
    s = [f"# Durum özeti — {v['zaman']}", ""]
    riskli = [d for d in v["depolar"] if d["kirli"] - d.get("makine", 0) > 0 or d["itilmemis"]]
    s.append("## Yarım iş / push edilmemiş")
    if riskli:
        for d in riskli:
            parca = []
            elle = d["kirli"] - d.get("makine", 0)
            if elle:
                parca.append(f"{elle} commitlenmemiş dosya")
            if d["itilmemis"]:
                parca.append(f"{d['itilmemis']} push edilmemiş commit")
            s.append(f"- **{d['ad']}** ({d['dal']}): " + ", ".join(parca))
    else:
        s.append("- yok")
    devir_eksikleri = v.get("devir_eksikleri") or []
    if devir_eksikleri:
        s += ["", "## Devir uyarıları (Last-Session eksik)"]
        for u in devir_eksikleri:
            tarih = u["bitis"][:16].replace("T", " ") if u.get("bitis") else "?"
            s.append(
                f"- DİKKAT: oturum {u.get('anahtar', '?')} ({tarih}) — "
                f"proje notu değişti ama Last-Session.md yazılmadı: {', '.join(u.get('notlar', []))}"
            )
    s += ["", "## Son hareketli depolar"]
    for d in [d for d in v["depolar"] if d["son_commit_gun"] is not None][:8]:
        s.append(f"- {d['ad']}: {d['son_commit_gun']} gün önce — {d['son_commit']}")
    s += ["", "## Son oturumlar (Last-Session)"]
    for o in v["son_oturumlar"]:
        s.append(f"- **{o['tarih']} {o['baslik']}**")
        if o.get("bayat"):
            s.append(f"  - DİKKAT: bağlı not daha yeni, giriş bayat olabilir: {', '.join(o['bayat'])}")
        for i in o["isaretler"]:
            s.append(f"  - {i}")
    s += ["", "## Son değişen proje notları"]
    s.append(", ".join(f"{n['not']} ({n['gun']}g)" for n in v["son_notlar"]) or "-")
    k = v["kuyruk"]
    s += ["", f"## Kuyruk: {k['acik_toplam']} açık görev, {k.get('acik_soru', 0)} açık soru; son 14 günden:"]
    s += [f"- {m['tarih']}: {m['madde']}" for m in k["son_gunler"]] or ["- yok"]
    s += ["", f"## Yakala: {v['yakala_bekleyen']} kart bekliyor", ""]
    return "\n".join(s)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Bugün ne yapmalıyım: durum özeti")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    v = topla()
    print(json.dumps(v, ensure_ascii=False, indent=2) if a.json else md(v))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
