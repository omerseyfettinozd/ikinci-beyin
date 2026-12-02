"""Cumle sonu sozlesmesi: flush (yazan) ve memory_maintain (okan) ayni kurayi paylasir.

Gunluk maddeleri iki tarafta ayni sozlesmeye tabidir:

* yazan taraf (`clean_sentence_boundary`) kirpma yaparken hicbir zaman kelime
  ortasinda kesmez; gercek bir cumle sonu bulamazsa ve boslukta da duramazsa
  bos metin doner, yani kayit hicb yazilmaz.
* okan taraf (`has_sentence_end`) cumle sonu olmayan bir maddeyi kayit saymaz.
  Boylece eski surumden kalma yarim-kalem maddeler de kuyruklara girmez.

Tek kopyada tutulmasi lazim: iki taraf farkli kural uygularsa yazan taraf
"gecerli" uretir, okan taraf reddeder ve sistem sessizce bos kalir.
"""

from __future__ import annotations

import re


MIN_SENTENCE_CHARS = 40
_TERMINATORS = ".!?"
_TRAILING_NOISE = re.compile(r"[#*`]")


def clean(text: str) -> str:
    """Isaretleme kirp, bosluklari daralt."""
    return _TRAILING_NOISE.sub("", text).strip()


def balanced(fragment: str) -> bool:
    return (fragment.count("(") == fragment.count(")")
            and fragment.count("[") == fragment.count("]"))


def balanced_prefix_length(text: str) -> int:
    """Parantez dengesi saglayan en uzun onek; denge kurulmuyorsa son konum."""
    depth = 0
    last_ok = 0
    for index, char in enumerate(text):
        if char in "([":
            depth += 1
        elif char in ")]":
            if depth == 0:
                break
            depth -= 1
        if depth == 0:
            last_ok = index + 1
    return last_ok


def is_decimal_point(text: str, index: int) -> bool:
    """`5.5` gercek bir cumle sonu degil, kesim noktasi olarak kullanilamaz."""
    return (index > 0 and index + 1 < len(text)
            and text[index - 1].isdigit() and text[index + 1].isdigit())


def sentence_cut(text: str, max_chars: int) -> int:
    """Pencere icinde gercek bir cumle sonunun bittiği konum, yoksa -1.

    Sondan geriye dogru arar, boylece penceredeki en son cumle secilir.
    Ondalik nokta elenir ve parantez dengesi saglanmayan bir kesim
    kabul edilmez; boylece cikti her zaman sozdizimsel olarak butun kalir.
    """
    for index in range(min(len(text), max_chars) - 1, MIN_SENTENCE_CHARS - 1, -1):
        if text[index] not in _TERMINATORS or is_decimal_point(text, index):
            continue
        if not balanced(text[:index + 1]):
            continue
        return index + 1
    return -1


def has_sentence_end(text: str) -> bool:
    """Bu metin bir cumle mi: cumle sonunda bitiyor ve parantezleri dengeli mi.

    `...` ile isaretlenmis kirpma da kabul edilir; kirpildigi belli oldugu
    icin yarim kelime sayilmaz.

    Son noktalama sinifi `score.is_intact` ile birebir ayni tutulur. Iki
    kapi ayrismazsa yazan taraf "gecerli" uretir, okan taraf reddeder ve
    sistem sessizce bos kalir; `test_sentence` bu esitligi kilitler.
    """
    stripped = text.strip()
    if not stripped:
        return False
    if stripped.endswith("..."):
        return True
    if not re.search(r"""[.!?)\]"'`]$""", stripped):
        return False
    return balanced(stripped)


def is_record_text(text: str) -> bool:
    """Bu metin kayit olabilir mi?

    Iki turlu madde vardir ve ikisi de gecerlidir:

    * **etiket** — kisa bir konu basligi (`Taslagi`, `C++20 Motor & Render
      Cekirdegi`). Cumle degildir ama kuyrukta anlamli bir madde olabilir.
    * **cumle** — uzun metin. Kirpma yoluyla uretilmis olabilir, o yuzden
      cumle sonunda bitmeli.

    Kisa olan kirpma artigi olamaz (butce 140 karakterden basliyor), bu
    yuzden esik yalnizca kirpma kalintilarini ayiklar. Esiksiz konusuldugu
    icin bu ayrim bilincli: yalnizca "cumle sonu var" demek kisa gorev
    maddelerini de silerdi; `test_memory_maintain` bunu gercek veriyle
    gosterdi.
    """
    stripped = text.strip()
    if not stripped:
        return False
    if len(stripped) < MIN_SENTENCE_CHARS:
        return True
    return has_sentence_end(stripped)


def clean_sentence_boundary(text: str, max_chars: int = 180) -> str:
    """Kayit olabilecek, hicbir zaman kelime ortasinda kesilmeyen parca.

    Butceye sigan ve zaten gecerli olan metin oldugu gibi birakilir. Geri
    kalan her durum kirpma yoluna girer: once gercek bir cumle sonu, yoksa
    son bosluk + `...`. Ikisi de yoksa bos metin doner, yani kayit yazilmaz.

    Butceye sigmak tek basina yeterli degildir: model kisa bir yarim cumle
    de yazabiliyor. Sozlesmenin tam garantisi budur — bu fonksiyonun ciktisi
    her zaman `is_record_text` kapisindan gecer (`test_sentence` kilitler).
    """
    cleaned = clean(text)
    if not cleaned:
        return ""
    if len(cleaned) <= max_chars and is_record_text(cleaned):
        return cleaned

    cut = sentence_cut(cleaned, max_chars)
    if cut > 0:
        return cleaned[:cut].strip()

    last_space = cleaned.rfind(" ", 0, max_chars - len("..."))
    if last_space > MIN_SENTENCE_CHARS:
        head = cleaned[:last_space]
        # Kesik noktadan sonra kapanmamis bir acilis kalirsa metin yine
        # sozdizimsel olarak kirik olurdu; dengeli oneke kadar kisalt.
        return head[:balanced_prefix_length(head)].strip() + "..."

    return ""
