#!/usr/bin/env python3
"""Yedeklenen JSON ayarlarında sır içeren env/header değerlerini yer tutucuyla değiştirir.

Ad KEY/TOKEN/SECRET/PASSWORD/AUTH içeren her alan maskelenir; değerler okunmaz,
yazdırılmaz. Geri kurulumda bu alanlar elle (parola yöneticisinden) doldurulur.
"""
import json
import re
import sys
from pathlib import Path

GIZLI = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|AUTH|CREDENTIAL)", re.I)
YER_TUTUCU = "<GIZLI: geri kurulumda doldur>"


def maskele(nesne):
    sayi = 0
    if isinstance(nesne, dict):
        for k, v in list(nesne.items()):
            if isinstance(v, str) and GIZLI.search(k) and v and v != YER_TUTUCU:
                nesne[k] = YER_TUTUCU
                sayi += 1
            else:
                sayi += maskele(v)
    elif isinstance(nesne, list):
        for v in nesne:
            sayi += maskele(v)
    return sayi


def main(yollar):
    toplam = 0
    for yol in map(Path, yollar):
        if not yol.is_file():
            continue
        try:
            veri = json.loads(yol.read_text(encoding="utf-8"))
        except ValueError:
            continue
        n = maskele(veri)
        if n:
            yol.write_text(json.dumps(veri, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"maskelendi: {yol.name} ({n} alan)")
        toplam += n
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
