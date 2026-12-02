#!/usr/bin/env python3
"""Rüya: kuyruk gürültüsünü ayıklama (dışa aktar -> ajan sınıflandırır -> uygula).

Açık görev/soru kayıtlarını (Memory-Records.json) parçalar halinde JSONL'e
yazar; ajanlar her maddeyi IC / BAGLAMSIZ / TEKRAR / GERCEK diye sınıflandırır;
`uygula` IC/BAGLAMSIZ/TEKRAR'ı emekliye ayırır (geri alınabilir:
`echo.py queue unretire "<metin>"`). Daha önce incelenen kayıtlar
`.state/ruya-incelendi.json` içinde tutulur, tekrar sorulmaz.
Model çağırmaz; sınıflandırma `ruya` skill'indeki ajanlara aittir.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import _portalock  # noqa: E402
import memory_maintain as mm  # noqa: E402

INCELENDI = SCRIPTS / ".state" / "ruya-incelendi.json"
KILIT = SCRIPTS / ".state" / "maintenance.lock"
KATEGORI = ("IC", "BAGLAMSIZ", "TEKRAR", "GERCEK")


def _incelenen(yol: Path) -> set[str]:
    try:
        return set(json.loads(yol.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return set()


def disa_aktar(kayit: Path, hedef: Path, parca_boyu: int = 450, incelendi: Path | None = None,
               yeniden: bool = False) -> list[Path]:
    d = json.loads(kayit.read_text(encoding="utf-8"))["records"]
    eski = set() if yeniden else _incelenen(incelendi or INCELENDI)
    acik = [r for r in d.values()
            if r.get("kind") in ("tasks", "loops") and not r.get("retired") and not r.get("checked")
            and r["id"] not in eski]
    acik.sort(key=lambda r: (r.get("source", ""), r["id"]))
    hedef.mkdir(parents=True, exist_ok=True)
    yollar = []
    for i in range(0, len(acik), parca_boyu):
        y = hedef / f"parca{i // parca_boyu + 1}.jsonl"
        y.write_text("".join(json.dumps({"id": r["id"], "tur": r["kind"], "tarih": r.get("source", "")[:10],
                                         "metin": (r.get("text") or "")[:300]}, ensure_ascii=False) + "\n"
                             for r in acik[i:i + parca_boyu]), encoding="utf-8")
        yollar.append(y)
    return yollar


def _sonuclari_oku(sonuclar: list[Path]) -> tuple[dict[str, str], set[str]]:
    neden: dict[str, str] = {}
    hepsi: set[str] = set()
    gun = dt.date.today().isoformat()
    for p in sonuclar:
        s = json.loads(p.read_text(encoding="utf-8"))
        for k in ("IC", "BAGLAMSIZ"):
            for x in s.get(k, []):
                neden[x] = f"rüya {gun}: " + ("ajanın kendi iç adımı" if k == "IC" else "bağlamsız/ajan kendi sorusu")
        for t in s.get("TEKRAR", []):
            neden[t["id"]] = f"rüya {gun}: tekrar (korunan: {t.get('ilk', '?')})"
        hepsi |= set(s.get("GERCEK", [])) | set(s.get("IC", [])) | set(s.get("BAGLAMSIZ", []))
        hepsi |= {t["id"] for t in s.get("TEKRAR", [])}
    return neden, hepsi


def uygula(kayit: Path, sonuclar: list[Path], kuru: bool = True, incelendi: Path | None = None,
           kilit: Path | None = None) -> int:
    incelendi = incelendi or INCELENDI
    kilit = kilit or KILIT
    neden, hepsi = _sonuclari_oku(sonuclar)
    kilit.parent.mkdir(parents=True, exist_ok=True)
    with kilit.open("a+") as h, _portalock.exclusive(h):
        d = json.loads(kayit.read_text(encoding="utf-8"))
        n = 0
        for rid, sebep in neden.items():
            r = d["records"].get(rid)
            if not r or r.get("retired") or r.get("checked"):
                continue
            n += 1
            if not kuru:
                r.update(retired=True, retired_on=dt.date.today().isoformat(), retired_reason=sebep)
        if not kuru:
            mm.atomic_write(kayit, json.dumps(d, ensure_ascii=False, indent=2) + "\n")
            mm.atomic_write(incelendi, json.dumps(sorted(_incelenen(incelendi) | hepsi)) + "\n")
    return n


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Rüya: kuyruk gürültüsünü ayıklama")
    alt = ap.add_subparsers(dest="komut", required=True)
    e = alt.add_parser("disa-aktar")
    e.add_argument("klasor", type=Path)
    e.add_argument("--boy", type=int, default=450)
    e.add_argument("--yeniden", action="store_true", help="daha önce incelenenleri atlamadan tüm açık kayıtları dışa aktar")
    u = alt.add_parser("uygula")
    u.add_argument("sonuclar", type=Path, nargs="+")
    u.add_argument("--evet", action="store_true", help="gerçekten uygula (yoksa dry-run)")
    a = ap.parse_args(argv)
    kayit = mm.COMPANION / "Memory-Records.json"
    if a.komut == "disa-aktar":
        yollar = disa_aktar(kayit, a.klasor, a.boy, yeniden=a.yeniden)
        print(f"{len(yollar)} parça:", *yollar, sep="\n")
    else:
        n = uygula(kayit, a.sonuclar, kuru=not a.evet)
        print(("emekliye ayrıldı: " if a.evet else "dry-run, ayrılacak: ") + str(n))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
