#!/usr/bin/env python3
"""Route daily summaries into a small, machine-managed action layer."""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import hashlib
import io
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path
import _portalock
import _redact
from _verification import acceptance


VAULT = Path(__file__).resolve().parents[2]
DAILY = VAULT / "daily"
COMPANION = VAULT / "🔮 850-Companion"
DASHBOARD = VAULT / "🎯 100-Command-Center" / "Auto-Status.md"
SCORE_STATE_PATH = VAULT / ".claude" / "scripts" / ".state" / "score-state.json"

SECTIONS = {
    "alınan kararlar": "decisions",
    "kararlar": "decisions",
    "decisions": "decisions",
    "architectural decisions": "decisions",
    "yapılacaklar": "tasks",
    "açık işler": "tasks",
    "tasks": "tasks",
    "action items": "tasks",
    "todo": "tasks",
    "to-do": "tasks",
    "open tasks": "tasks",
    "açık sorular": "loops",
    "bekleyen sorular": "loops",
    "open questions": "loops",
    "questions": "loops",
    "loops": "loops",
    "open loops": "loops",
}
HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
BULLET = re.compile(r"^\s*[-*+]\s+(?:\[([ xX])\]\s+)?(.+?)\s*$")


def clean(value: str) -> str:
    return _redact.clean(value)


def is_noise_record(text: str) -> bool:
    if not text:
        return True
    lowered = text.lower()
    noise_patterns = [
        "<user_request",
        "<additional_metadata",
        "<original_task",
        "<subagent_reminder",
        "<identity",
        "<think",
        "<thought",
        "<antml:thinking",
        "<!--",
        "relevant context from earlier user messages",
        "ana ajana iletildi",
        "rapor ana ajana",
        "bu söylediğin her şeyi değiştirdi",
        "kafamdaki resim şu an tam olarak oturdu",
        "tam olarak aradığımız ve hak ettiğiniz",
        "aşağıdaki metni olduğu gibi kopyalayıp",
        "chatgpt'ye gönderebilirsin",
        "hedef eksiksiz olarak tamamlandı",
        "tüm değişiklikler başarıyla derlendi",
        "biri yanına gelip",
        "diye sorarsa",
        "sorarsa, hem teknik hem",
        "obsidian artık senin için sadece pasif",
        "bu sorun hangi platform/teknolojide",
        "rowl engine mimari yol haritasında",
    ]
    if any(tag in lowered for tag in noise_patterns):
        return True
    if text.startswith("Task:") or text.startswith("**Task**:"):
        return True

    if text.startswith("http") or "youtu.be" in lowered or "youtube.com" in lowered:
        return True

    chat_dialogue_prefixes = (
        "evet,", "evet ", "hayır,", "hayır ", "kısa ve net cevap", "işlem tamamlandı",
        "dürüst olayım", "laptop uykudan", "cihazını kontrol ettim", "verdiğiniz token",
        "haklısın;", "istediğin kontrolü", "işte tam olarak", "markdown 1.",
        "terminal çıktınız", "git yapılandırmanızı", "seçtiğin 3,", "seviye 2'nin",
        "videodaki", "bu video,", "kesinlikle evet", "kafamdaki mimari",
        "en pratik yöntem", "bu oturum boyunca", "yeniliklerden önce",
        "uygulama planı,", "denetim tamamlandı", "denetimde bulunan",
        "second-brain kasanızı", "1. rowl engine", "1. seçenek",
        "yol haritasındaki", "derleme devam ediyor", "github'a push",
        "tüm işlemler başarıyla", "sen dünyanın", "çok haklısın",
        "harika,", "paylaştığın link", "chatgpt'nin hiçbir",
    )
    if any(lowered.startswith(p) for p in chat_dialogue_prefixes):
        return True

    if lowered.startswith("hedef ") and "tamamlandı" in lowered:
        return True
    if "başarıyla derlendi" in lowered or "commit edil" in lowered:
        return True
    return False




_APPROVAL_QUESTION = re.compile(
    r"\b(?:onay\w*|kabul\s+\w+|doğrula\w*|beklenti\w*\s+(?:karşılıyor|uygun))\s+m[ıiuü]\b"
    r"|kullanıcı\s+tarafından\s+(?:onay|kabul|doğrula)"
    r"|\b(?:kabul\s+(?:ediyor|edilmesi)|karar\s+verilmemiş|kullanıcı\s+onayına\s+bağlı|onay\s+verirse)\b"
    r"|(?:kullanıcı(?:\s*,|\s+tarafından|\s+onay\w*|nın\s+beklenti\w*)|ajanın\s+öner\w*|\b(?:onay\w*|kabul\s+ed\w*|doğrula\w*)\b)[^\n]*(?:\.{3}|…)\s*$",
    re.IGNORECASE)


def is_approval_question(text: str) -> bool:
    """Ajan ciktisinin/onerisinin onaylanip onaylanmadigini soran madde mi?

    2026-12-02: kalan 83 acik sorunun cogu bu turdendi ("Kullanici ... onayliyor
    mu?", "... kabul edildi mi?"). Kullanici bunu bir sonraki mesajiyla yanitlar;
    kalici acik soru degildir. Yalniz soru (loops) turune uygulanir.
    """
    return bool(_APPROVAL_QUESTION.search(text or ''))


def key(value: str) -> str:
    return re.sub(r"[^a-z0-9çğıöşü]+", " ", value.casefold()).strip()


def daily_items(daily: Path | None = None) -> dict[str, list[tuple[str, str, bool]]]:
    result = {"tasks": [], "decisions": [], "loops": []}
    daily = DAILY if daily is None else daily
    if not daily.is_dir():
        return result
    for path in sorted(daily.glob("*.md")):
        if path.is_symlink():
            continue
        active: str | None = None
        fence = None
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            marker = re.match(r"^\s*(`{3,}|~{3,})", raw)
            if marker:
                token = marker.group(1)
                if fence is None:
                    fence = token
                elif token[0] == fence[0] and len(token) >= len(fence):
                    fence = None
                continue
            if fence:
                continue
            heading = HEADING.match(raw)
            if heading:
                title = clean(heading.group(2)).casefold().strip("# ")
                active = SECTIONS.get(title)
                continue
            if active is None:
                continue
            bullet = BULLET.match(raw)
            if not bullet:
                continue
            text = clean(bullet.group(2))
            if not text or key(text) in {'yok', 'yoktur', 'belirtilmedi', 'none'} or is_noise_record(text):
                continue
            kind = active
            if active == 'tasks' and text.casefold().startswith('[soru] '):
                kind = 'loops'
                text = text[7:].strip()
                if not text:
                    continue
            if kind == 'loops' and is_approval_question(text):
                continue
            checked = (bullet.group(1) or "").casefold() == "x"
            if not checked and text.startswith("~~"):
                checked = True
            result[kind].append((text, path.name, checked))
    return result


def dedupe(items: list[tuple[str, str, bool]]) -> list[tuple[str, str, bool]]:
    output: dict[str, tuple[str, str, bool]] = {}
    for item in items:
        item_key = key(item[0])
        if not item_key:
            continue
        output[item_key] = item
    return list(output.values())


MIN_REWRITE_WORDS = 3
MAX_SOURCE_REVISIONS = 10


def _canonical_item(candidates: list[tuple[str, str, bool]]) -> tuple[str, str, bool]:
    """Ayni kimlige dusen adaylar arasindan deterministik tek oge sec.

    Metin en uzun (en bilgili) hal; kaynak ve isaret durumu ise en yeni
    gunlukten gelir ki bayatlik ve tamamlanma sinyali geriye kaymasin.
    """
    best_text = min(candidates, key=lambda item: (-len(item[0]), item[0], item[1]))[0]
    newest = max(candidates, key=lambda item: (item[1], item[0]))
    return best_text, newest[1], newest[2]


def compact_source_revisions(revisions: list, max_revisions: int = MAX_SOURCE_REVISIONS) -> list:
    """Tekrarlanan metinleri temizleyip son `max_revisions` revizyonu koru."""
    if not revisions or max_revisions <= 0:
        return []
    seen: set[str] = set()
    deduped: list = []
    for entry in reversed(revisions):
        if isinstance(entry, dict) and isinstance(entry.get('previous_text'), str):
            prev_text = entry['previous_text']
            if prev_text in seen:
                continue
            seen.add(prev_text)
        deduped.append(entry)
    deduped.reverse()
    if len(deduped) > max_revisions:
        deduped = deduped[-max_revisions:]
    return deduped


def _append_source_revision(
    record: dict,
    previous_text: str,
    previous_source: str | None,
    max_revisions: int = MAX_SOURCE_REVISIONS,
) -> None:
    """Gorulmemis kaynak metin degisikligini sinirli revizyon gecmisine ekle."""
    revisions = record.get('source_revisions')
    if not isinstance(revisions, list):
        revisions = []
    seen = {
        entry.get('previous_text')
        for entry in revisions
        if isinstance(entry, dict) and isinstance(entry.get('previous_text'), str)
    }
    if previous_text not in seen:
        revisions = list(revisions)
        revisions.append({
            'at': dt.datetime.now().astimezone().isoformat(),
            'previous_text': previous_text,
            'previous_source': previous_source,
            'reason': 'Unique source rewrite observed; semantic equivalence unverified',
        })
    compacted = compact_source_revisions(revisions, max_revisions=max_revisions)
    if compacted:
        record['source_revisions'] = compacted
    elif 'source_revisions' in record:
        record['source_revisions'] = []


def find_rewritten_identity(records: dict, kind: str, text: str) -> str | None:
    """Gunluk maddesinin yeniden yazilmis hali olan mevcut kaydin kimligi.

    Ayni gorevin yeni hali eskisine ek not tasidiginda metin degisiyor ve tam
    metin karmasi **yeni** kayit acmaya devam ediyor; eski kayit günlükte
    olmadigi icin hayalete donusuyor ama kayit defterinde sonsuza dek kaliyor.
    2026-09-26'da MS-4/5/6 ve Rowl 1.0 gecis maddeleri bu yuzden kuyrukta iki
    kez gorunuyordu.

    Olcut Jaccard degil **icerme**: kisa metnin kelime kumesi uzun metnin
    kumesinin alt kumesiyse ayni gorev yeniden yazilmistir. Jaccard ek notu
    ceza sayar ve hicbir esige yaklasmaz (10 kelime + 15 kelimelik ek notu
    -> 10/25 = 0.4, esik 0.65). Icereme 10/10 = 1.0 verir.

    **Esik neden 1.0 ve neden daha dusuk degil.** Gercek 66 kayitlik kuyruk
    govdesinde esik esikli sayida birlestirecegi cift sayildi: 0.80 -> 19
    cift, 0.85 -> 10, 0.90 -> 6, 1.00 -> 5. 0.80 "Faz 3 / Dilim 4
    tamamlanmasi"yi "Faz 4 / Dilim 3" ile, "Faz 5 / Dilim 3"u "Faz 5 /
    Dilim 4" ile birlestiriyor. 0.90'da bile **MS-5 ve MS-6 birleseyor**
    (0.94): metinler tek bir rakamda ayriliyor, 17 kelimenin 16'si ortak.
    Tek rakam farki icerme olcutuyle ayirt edilemez; bu yuzden esik 1.0'da
    kalir ve yalniz tam alt kume eslesir.

    Bu esigin bir sonucu: "Rowl Engine 1.0 sürüm adimlarina gecis plani."
    (0.88, "plani" -> "plan notu" yeniden yazimi) birlestirilemez ve kuyrukta
    hayalet olarak kalir. Bu kabul edilen bir kayiptir; esigi dusurerek
    kapatmak 19 ciftlik yanlis birlestirmeyle degil, 3 hayaletle degil
    onlarca yanlis birlestirmeyle takas ederdi.

    Yalniz **tek** aday varsa eslesme kabul edilir. Birden fazla aday varsa
    karar verilemez ve yeni kayit acilir; belirsizlikte birlestirme yapmak
    iki farkli gorevi tek maddeye katlamak demektir.

    Yalniz `tasks` icin cagrilir: `decisions` degismez karar arsividir ve
    yeni bir kayit acmak dogru davranistir, `loops` ise bu kural disinda
    birakilir.
    """
    words = set(re.findall(r"\w+", key(text)))
    if len(words) < MIN_REWRITE_WORDS:
        return None
    matches: list[str] = []
    for identity, record in records.items():
        if record.get("kind") != kind or record.get('retired'):
            continue
        other = set(re.findall(r"\w+", key(record.get("text") or "")))
        if len(other) < MIN_REWRITE_WORDS:
            continue
        smaller, larger = (words, other) if len(words) <= len(other) else (other, words)
        if smaller <= larger:
            matches.append(identity)
    return matches[0] if len(matches) == 1 else None


def prune_superseded_tasks(records: dict) -> list[str]:
    """Tek canli karsiligi olan eski gorevi silmeden kuyruktan cikar."""
    live = [r for r in records.values()
            if r.get('kind') == 'tasks' and r.get('source_present')
            and not r.get('retired')]
    retired = []
    for identity, record in records.items():
        if (record.get('kind') != 'tasks' or record.get('checked')
                or record.get('retired') or record.get('source_present')):
            continue
        words = set(re.findall(r"\w+", key(record.get('text') or '')))
        if len(words) < MIN_REWRITE_WORDS:
            continue
        matches = [other for other in live if other['id'] != identity
                   and words <= set(re.findall(r"\w+", key(other.get('text') or '')))]
        if len(matches) == 1:
            record.update(retired=True, superseded_by=matches[0]['id'],
                          retired_on=dt.date.today().isoformat(),
                          retired_reason='Kaynakta yok; tek canli gorev eski metni kapsiyor.')
            retired.append(identity)
    return retired


def existing_annotations(path: Path) -> dict[str, tuple[bool, str]]:
    """Mevcut kuyruktan metin -> (kapali mi, gorunen metin).

    Kapatilan madde **uc** bicimde olabilir:

    1. duz kutu (`- [x] metin`),
    2. kanit notlu kapanis (`- [x] ~~metin~~ → kapandi (kanit: X).`),
    3. duz kutu + kanit notu (`- [x] metin → kapandi (kanit: X)`).

    2. bicim onceki surumde taninmiyordu; metni degistirdigi icin yeniden
    uretimde kutu acilip isi canlaniyordu. 3. bicim 2026-09-26'da ayni
    sey yapti: 13 maddeye kanit notu yazildi, bir sonraki bakimda **hepsi
    sessizce silindi**. Kapanis, kapatilan **OZGUN** metin uzerinden
    saklanir ve gorunen metin de kaydedilir; boylece kanit notu sonraki
    uretimlerde de korunur.

    Okunmayan bir bicim **hata degil, sessiz veri kaybi** demektir: yeni
    bir kapanis bicimi ekleniyorsa once buraya eklenmelidir.
    """
    if not path.exists():
        return {}
    found: dict[str, tuple[bool, str]] = {}
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        bullet = BULLET.match(raw)
        if not bullet:
            continue
        text = re.sub(r" — kaynak: `daily/[^`]+`$", "", bullet.group(2))
        checked = (bullet.group(1) or "").casefold() == "x"
        struck = re.match(r"^~~(.+?)~~", text)
        if struck:
            found[key(struck.group(1))] = (True, text)
            continue
        # Duz kutu + kanit notu: ok okunmadan onceki metin anahtardir.
        annotated = re.match(r"^(.*?)\s*→\s*(?:kapandı|kapandi)\b.*$", text)
        if annotated and annotated.group(1).strip():
            found[key(annotated.group(1))] = (True, text)
            continue
        found[key(text)] = (checked, text)
    return found


def existing_checks(path: Path) -> dict[str, bool]:
    """Yalniz kapatma durumu. Geriye donuk uyum icin korunur."""
    return {k: v[0] for k, v in existing_annotations(path).items()}


def _atomic_write_bytes(path: Path, payload: bytes, mode: int | None = None) -> None:
    if path.is_symlink():
        raise ValueError(f"unsafe-output-symlink:{path.name}")
    path.parent.mkdir(parents=True, exist_ok=True)
    target_mode = (path.stat().st_mode & 0o777 if path.exists() else 0o600) if mode is None else mode
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(name, target_mode)
        os.replace(name, path)
    finally:
        try:
            os.unlink(name)
        except FileNotFoundError:
            pass


def atomic_write(path: Path, text: str) -> None:
    if path.is_symlink():
        raise ValueError(f"unsafe-output-symlink:{path.name}")
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return
    _atomic_write_bytes(path, text.encode("utf-8"))


def compact_revisions(
    registry_path: Path | None = None,
    *,
    apply: bool = False,
    max_revisions: int = MAX_SOURCE_REVISIONS,
) -> dict:
    """Memory-Records.json icindeki sisik source_revisions gecmisini sikistir."""
    path = (COMPANION / 'Memory-Records.json') if registry_path is None else Path(registry_path)
    if path.is_symlink():
        raise ValueError('unsafe-record-store')
    if not path.is_file():
        raise FileNotFoundError(path)
    before_bytes = path.read_bytes()
    registry = json.loads(before_bytes.decode('utf-8'))
    if (
        not isinstance(registry, dict)
        or ('version' in registry and registry.get('version') != 1)
        or not isinstance(registry.get('records'), dict)
    ):
        raise ValueError('invalid-record-store')

    containers: list[dict] = [
        rec for rec in registry['records'].values() if isinstance(rec, dict)
    ]
    retained = registry.get('retained_noise_records')
    if isinstance(retained, dict):
        for entry in retained.values():
            if isinstance(entry, dict) and isinstance(entry.get('record'), dict):
                containers.append(entry['record'])

    affected_records = 0
    revisions_before = 0
    revisions_after = 0
    for record in containers:
        revs = record.get('source_revisions')
        if not isinstance(revs, list):
            continue
        revisions_before += len(revs)
        compacted = compact_source_revisions(revs, max_revisions=max_revisions)
        revisions_after += len(compacted)
        if compacted != revs:
            affected_records += 1
            record['source_revisions'] = compacted

    bytes_before = len(before_bytes)
    backup_path: Path | None = None
    if affected_records > 0:
        serialized = json.dumps(registry, ensure_ascii=False, indent=2) + '\n'
        after_bytes = serialized.encode('utf-8')
        bytes_after = len(after_bytes)
        if apply:
            mode = path.stat().st_mode & 0o777
            # Var olan yedegi asla ezme: ilk (orijinal) hal her zaman korunur.
            stamp = dt.datetime.now().strftime('%Y%m%d-%H%M%S')
            backup_path = path.with_name(f'{path.name}.bak-{stamp}')
            n = 1
            while backup_path.exists():
                backup_path = path.with_name(f'{path.name}.bak-{stamp}-{n}')
                n += 1
            _atomic_write_bytes(backup_path, before_bytes, mode=mode)
            _atomic_write_bytes(path, after_bytes, mode=mode)
    else:
        bytes_after = bytes_before

    return {
        'path': str(path),
        'apply': apply,
        'backup_path': str(backup_path) if backup_path is not None else None,
        'total_records': len(containers),
        'affected_records': affected_records,
        'revisions_before': revisions_before,
        'revisions_after': revisions_after,
        'revisions_removed': revisions_before - revisions_after,
        'bytes_before': bytes_before,
        'bytes_after': bytes_after,
        'bytes_saved': bytes_before - bytes_after,
    }


RECORD_ARCHIVE_NAME = 'Memory-Records-Arsiv.json'


def record_archive_path(registry_path: Path) -> Path:
    return Path(registry_path).with_name(RECORD_ARCHIVE_NAME)


def load_registry_with_archive(registry_path: Path) -> dict:
    """Canli kayit defterini emekli arsivle birlestirerek yukle.

    2026-12-02: 4914 kaydin 2779'u emekliydi; her bakimda ve her okuyucuda
    tasiniyordu. Emekliler `Memory-Records-Arsiv.json`'da durur; bakim ikisini
    birlestirip calisir, yazarken yeniden boler. Ayni kimlik iki dosyada
    varsa canli defterdeki (daha yeni) kazanir.
    """
    registry = json.loads(Path(registry_path).read_text(encoding='utf-8'))
    archive = record_archive_path(registry_path)
    if archive.is_file() and not archive.is_symlink():
        archived = json.loads(archive.read_text(encoding='utf-8')).get('records', {})
        if isinstance(archived, dict) and isinstance(registry.get('records'), dict):
            registry['records'] = {**archived, **registry['records']}
    return registry


def write_registry_split(registry_path: Path, registry: dict) -> None:
    """Emeklileri arsive, digerlerini canli deftere yaz (once arsiv)."""
    records = registry.get('records', {})
    retired = {k: v for k, v in records.items() if v.get('retired')}
    live = {k: v for k, v in records.items() if not v.get('retired')}
    atomic_write(record_archive_path(registry_path),
                 json.dumps({'version': 1, 'records': retired}, ensure_ascii=False, indent=2) + '\n')
    atomic_write(Path(registry_path), json.dumps({**registry, 'records': live}, ensure_ascii=False, indent=2) + '\n')


AGE_LIMIT_DAYS = {'loops': 14, 'tasks': 30}
_SOURCE_DATE_RE = re.compile(r'(\d{4}-\d{2}-\d{2})')


def _newest_source_date(records: dict) -> dt.date | None:
    newest = None
    for record in records.values():
        match = _SOURCE_DATE_RE.search(str(record.get('source') or ''))
        if not match:
            continue
        try:
            day = dt.date.fromisoformat(match.group(1))
        except ValueError:
            continue
        if newest is None or day > newest:
            newest = day
    return newest


def retire_approval_questions(records: dict) -> list[str]:
    """Kayit defterindeki acik onay sorularini emekliye ayir (silmeden)."""
    hit: list[str] = []
    for identity, record in records.items():
        if (record.get('kind') != 'loops' or record.get('retired') or record.get('checked')
                or record.get('keep')):
            continue
        if is_approval_question(record.get('text') or ''):
            record.update(retired=True, retired_on=dt.date.today().isoformat(),
                          retired_reason='Onay sorusu: kullanıcı bir sonraki mesajıyla yanıtlar; kalıcı açık soru değil.')
            hit.append(identity)
    return hit


def age_out_records(records: dict, kind: str, today: dt.date | None = None,
                    limits: dict | None = None) -> list[str]:
    """Kaynagi esikten eski acik maddeleri emekliye ayir (silmeden).

    Kuyruk 2026-12-02'de 560 acik maddeye ulasti; cogu konusma icinde
    sorulmus "onaylanacak mi?" sorulariydi ve konusma bitince anlamini
    yitirdi. Madde yeni bir gunlukte yeniden gecerse kaynagi tazelenir ve
    kuyrukta kalir. Isaretli, zaten emekli, ya da elle geri alinmis
    (`keep`) kayitlara dokunulmaz. Geri alma: `echo.py queue unretire`.

    Yas bugune gore degil, kayitlardaki **en yeni kaynak gunluge** gore
    olculur: kullanici bir ay ara verirse kuyruk kendiliginden bosalmaz.
    """
    day = today or _newest_source_date(records) or dt.date.today()
    limit = (limits or AGE_LIMIT_DAYS).get(kind)
    if limit is None:
        return []
    hit: list[str] = []
    for identity, record in records.items():
        if record.get('kind') != kind:
            continue
        match = _SOURCE_DATE_RE.search(str(record.get('source') or ''))
        if not match:
            continue
        try:
            age = (day - dt.date.fromisoformat(match.group(1))).days
        except ValueError:
            continue
        if record.get('aged_out') and record.get('retired') and age <= limit:
            # Madde yeni bir gunlukte yeniden gecti: yeniden canli.
            for field in ('retired', 'retired_reason', 'retired_on', 'aged_out'):
                record.pop(field, None)
            continue
        if (record.get('retired') or record.get('checked') or record.get('keep')
                or record.get('completion_candidate')):
            continue
        if age > limit:
            record.update(retired=True, aged_out=True, retired_on=day.isoformat(),
                          retired_reason=f'Yaşlandı: {age} gün (eşik {limit}); otomatik.')
            hit.append(identity)
    return hit


def retire_records(registry_path: Path, needle: str, reason: str) -> list[str]:
    """Maddenin kuyruktan cikmasini iste, kaydi silmeden.

    Bazi maddeler gorev degildir: "kullanici tanimli bir sonraki elit seviye
    motor gelistirmeleri" gibi soyut yer tutucular, veya kapsami bir karara
    baglanmis taslaklar. Bunlari kuyrukta birakmak iki yanlis uretir: gercek
    olmayan bir acik gorev sayilir ve yas sorusu en yasli **anlatimi** gorev
    sanar.

    `retired` isareti kaydi **silmez**, yalniz kuyruktan cikarir. Kayit defteri
    denetlenebilir kalir, gerekce yazilir ve `Memory-Review.md` her bakimda
    emekli maddeleri listeler. Geri almak isaretin kaldirilmasiyla olur.

    Doner: emekliye ayrilan kayit kimlikleri.
    """
    registry = load_registry_with_archive(registry_path)
    records = registry.get('records', {})
    wanted = key(needle)
    hit: list[str] = []
    for identity, record in records.items():
        if wanted not in key(record.get('text') or ''):
            continue
        record['retired'] = True
        record['retired_reason'] = reason
        record['retired_on'] = dt.date.today().isoformat()
        hit.append(identity)
    if hit:
        registry['records'] = records
        write_registry_split(registry_path, registry)
    return hit


def unretire_records(registry_path: Path, needle: str) -> list[str]:
    """Emekliye ayrilan kayitlari kuyruga geri al."""
    registry = load_registry_with_archive(registry_path)
    records = registry.get('records', {})
    wanted = key(needle)
    hit: list[str] = []
    for identity, record in records.items():
        if wanted not in key(record.get('text') or ''):
            continue
        if not record.get('retired'):
            continue
        # superseded_by kalirsa prune_superseded_tasks kaydi bir sonraki
        # bakimda yeniden emekli eder; geri alma kalici olsun.
        for field in ('retired', 'retired_reason', 'retired_on', 'superseded_by', 'aged_out'):
            record.pop(field, None)
        # Elle geri alinan madde yas esigiyle hemen yeniden emekli olmasin.
        record['keep'] = True
        hit.append(identity)
    if hit:
        registry['records'] = records
        write_registry_split(registry_path, registry)
    return hit


def render_queue(title: str, kind: str, items: list[tuple[str, str, bool]], path: Path) -> str:
    lines = [
        "---",
        f"title: {title}",
        f"updated: {dt.date.today().isoformat()}",
        "type: machine-memory-queue",
        "status: active",
        "tags: [memory, automation, queue]",
        "---",
        "",
        f"# {title}",
        "",
        "> Bu dosya günlük özetlerden otomatik üretilir. Tamamlanan kutuları korur; kaynak günlük dosyasını değiştirmez.",
        "",
    ]
    if not items:
        lines.append("Şu anda kayıt yok.")
    for text, source, checked in dedupe(items):
        if kind == "decisions":
            lines.append(f"- {text} — kaynak: `daily/{source}`")
        else:
            mark = "x" if checked else " "
            lines.append(f"- [{mark}] {text} — kaynak: `daily/{source}`")
    lines.append("")
    return "\n".join(lines)


def render_status(data: dict[str, list[tuple[str, str, bool]]]) -> str:
    latest = sorted(DAILY.glob("*.md"))[-1].name if list(DAILY.glob("*.md")) else "yok"
    tasks = dedupe(data["tasks"])
    decisions = dedupe(data["decisions"])
    loops = dedupe(data["loops"])
    lines = [
        "---",
        "title: Otomatik Beyin Durumu",
        f"updated: {dt.date.today().isoformat()}",
        "type: generated-dashboard",
        "status: active",
        "tags: [dashboard, generated, memory]",
        "---",
        "",
        "# Otomatik Beyin Durumu",
        "",
        "> Bu sayfa günlük hafıza özetlerinden otomatik üretilir.",
        "",
        f"- Son günlük kaynak: `{latest}`",
        f"- Açık görev: **{sum(not item[2] for item in tasks)}**",
        f"- Karar: **{len(decisions)}**",
        f"- Açık soru/döngü: **{len(loops)}**",
        "",
        "## Hızlı erişim",
        "",
        "- [[🎯 100-Command-Center/Goals|Aktif ve Tamamlanan Hedefler]]",
        "- [[🔮 850-Companion/Action-Queue|Açık Görevler]]",
        "- [[🔮 850-Companion/Decision-Log|Karar Günlüğü]]",
        "- [[🔮 850-Companion/Open-Loops|Açık Sorular]]",
        "- [[🔮 850-Companion/Memory-Review|Kaynak değişikliklerini incele]]",
        "- [[🔮 850-Companion/System-Roadmap|Sistem Yol Haritası]]",
        "",
    ]
    return "\n".join(lines)


def _read_briefing_mirror() -> str:
    """Auto-Status.md icindeki ## Brifing aynası bolumunu koru.

    desktop_briefing.py aynayi dosya sonuna ekler, render_status bastan
    yazar; bu okuma olmadan yazma kaybi olur. Once oku, sonra ekle.
    """
    try:
        content = DASHBOARD.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    lines = content.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip() == "## Brifing aynası"), None)
    if start is None:
        return ""
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    return "\n" + "\n".join(lines[start:end]).rstrip() + "\n"


def scoped_reopened(record: dict) -> bool:
    return record.get('status') == 'reopened' and record.get('acceptance_status') == 'unverified'


def annotation_checked(record: dict, annotated: tuple | None) -> bool:
    """Preserve closure history; a newly checked queue item is only a candidate."""
    previous = bool(record.get('checked', False))
    if scoped_reopened(record):
        return False
    if not annotated:
        return previous
    if record.get('kind') == 'tasks' and annotated[0] and not previous:
        record['completion_candidate'] = True
        record['completion_notice'] = 'Queue checkbox suggests done; scoped evidence and reason required before closure.'
        return False
    return bool(annotated[0])


def _maintain_locked() -> None:
    # Alt-adim hatalari. Once yalnizca log'a dusuyordu; `except` yakaladigi
    # icin bakim 'ok' sayiliyor ve saglik paneli yesil kaliyordu. Inbox ya
    # da kural ogrenme sessizce coktugunde panelde hicbir iz kalmiyordu.
    # Bunlar state'e yazilir, `publish_health` bir satir olarak okur.
    step_errors: dict[str, str] = {}
    try:
        import inbox_processor
        inbox_processor.process_inbox(VAULT)
    except Exception as e:
        step_errors['inbox'] = f"{type(e).__name__}: {e}"
        logging.error(f"Failed to process inbox: {e}", exc_info=True)
    try:
        import rule_learner
        if DAILY.is_dir():
            for d_file in sorted(DAILY.glob("*.md")):
                content = d_file.read_text(encoding="utf-8", errors="replace")
                rule_lines = [line for line in content.splitlines() if "[kural]" in line.lower() or "[öğrenilen]" in line.lower()]
                if rule_lines:
                    for r in rule_learner.extract_rules_from_text("\n".join(rule_lines)):
                        rule_learner.propose_rule(
                            r, reason_text=f"daily/{d_file.name} adayı; kapsamı incelenmedi",
                            path=COMPANION / "Rule-Candidates.md")
    except Exception as e:
        step_errors['rule_learner'] = f"{type(e).__name__}: {e}"
        logging.error(f"Failed to extract rules: {e}", exc_info=True)
    try:
        atomic_write(VAULT / ".claude/scripts/.state" / 'pipeline-steps.json',
                     json.dumps(step_errors, ensure_ascii=False, indent=2) + '\n')
    except OSError:
        logging.error("Failed to write pipeline step errors", exc_info=True)
    data = daily_items()
    registry_path = COMPANION / 'Memory-Records.json'
    if registry_path.is_symlink():
        raise ValueError('unsafe-record-store')
    registry = load_registry_with_archive(registry_path) if registry_path.exists() else {'version': 1, 'records': {}}
    if registry.get('version') != 1 or not isinstance(registry.get('records'), dict):
        raise ValueError('invalid-record-store')
    # Exclude noise from active queues without deleting the original record.
    retained = registry.setdefault('retained_noise_records', {})
    if not isinstance(retained, dict):
        raise ValueError('invalid-retained-record-store')
    records = {}
    for identity, record in registry['records'].items():
        if is_noise_record(record.get('text', '')):
            retained.setdefault(identity, {'record':record,
                'reason':'Excluded from active queues by deterministic noise pattern; semantic verdict not inferred'})
        else:
            records[identity] = record
    registry['records'] = records
    for record in records.values():
        record['source_present'] = False
        record['source_item_present'] = False
        source = VAULT / 'daily' / str(record.get('source', ''))
        record['source_file_exists'] = source.is_file() and not source.is_symlink()
        record['source_present_definition'] = 'item observed in parsed daily input this maintenance; not mere file existence'
    retired: list[dict] = []
    for kind, name in (("tasks", "Action-Queue.md"), ("decisions", "Decision-Log.md"), ("loops", "Open-Loops.md")):
        previous = existing_annotations(COMPANION / name)
        # Ayni calismada ayni kayda (identity) dusen farkli ham metinleri tek
        # kanonik metinde topla; aksi halde ardisik maddeler A->B->A salinimi
        # uretip source_revisions listesini sisirir.
        grouped: dict[str, list[tuple[str, str, bool]]] = {}
        lookup_records = dict(records)
        for text, source, checked in dedupe(data[kind]):
            identity = hashlib.sha256((kind + ':' + key(text)).encode()).hexdigest()[:24]
            if identity not in lookup_records and kind == 'tasks':
                # Yeniden yazilmis madde yeni kayit acmasin; mevcut kaydi
                # yerinde guncelle. Bosta kalan eski kimlik hayalet olurdu.
                rewritten = find_rewritten_identity(lookup_records, kind, text)
                if rewritten is not None:
                    identity = rewritten
                    # Ayni turda ikinci bir yeniden yazim ayni eski kayda
                    # yapismasin: eslesen kaydin metnini lookup icinde guncelle.
                    lookup_records[identity] = {**lookup_records[identity], 'text': text}
            if identity not in lookup_records:
                lookup_records[identity] = {'id': identity, 'kind': kind, 'text': text}
            grouped.setdefault(identity, []).append((text, source, checked))
        for identity, candidates in grouped.items():
            text, source, checked = _canonical_item(candidates)
            new_record = identity not in records
            completion_candidate = kind == 'tasks' and checked and new_record
            if completion_candidate:
                checked = False  # A summary checkbox is not completion evidence.
            record = records.setdefault(identity, {'id': identity, 'kind': kind,
                'first_seen': dt.date.today().isoformat(), 'sources': []})
            for _, cand_source, _ in candidates:
                if cand_source not in record['sources']:
                    record['sources'].append(cand_source)
            annotated = previous.get(key(text))
            if annotated is None:
                for cand_text, _, _ in candidates:
                    annotated = previous.get(key(cand_text))
                    if annotated is not None:
                        break
            if 'text' in record and record['text'] != text:
                _append_source_revision(record, record['text'], record.get('source'))
            record.update(text=text, source=source, source_present=True, source_item_present=True, source_file_exists=True,
                          checked=annotation_checked(record, annotated))
            if completion_candidate:
                record['completion_candidate'] = True
                record['completion_notice'] = 'Source summary suggests done; scoped evidence required before closure.'
            # Kuyrukta kapatilan madde kendi kanit notunu tasir; uretim
            # yeniden yazildiginda bu not korunmazsa is neden kapandigi
            # bilgisi kaybolur.
            if annotated and annotated[1] != text and not scoped_reopened(record):
                record['display_text'] = annotated[1]
        if kind == 'tasks':
            prune_superseded_tasks(records)
        age_out_records(records, kind)
        if kind == 'loops':
            retire_approval_questions(records)
        data[kind] = []
        for record in records.values():
            if record['kind'] == kind:
                if record.get('retired'):
                    # Kuyruktan cikarildi ama kayit defterinde durur; bakim
                    # raporu her seferinde emekli listesini gosterir.
                    retired.append(record)
                    continue
                annotated = previous.get(key(record['text']))
                if annotated and annotated[1] != record['text'] and not scoped_reopened(record):
                    # Kanit notu, kaydin metni gunluklerde **kaybolmus** olsa
                    # bile korunur. 2026-09-26'da 6 madde bu yuzden kanitini
                    # kaybetti: notu yazan dall yalnizca gunlukten gelen
                    # maddelerde calistigi icin, `source_present` False olan
                    # kayitlar notu hic okumadanOgundan metne donuyordu.
                    record['display_text'] = annotated[1]
                display = record.get('display_text', record['text'])
                annotated = previous.get(key(display))
                record['checked'] = bool(record.pop(
                    'pending_checked',
                    annotation_checked(record, annotated)))
                data[kind].append((display, record['source'], record['checked']))
    write_registry_split(registry_path, registry)
    atomic_write(COMPANION / "Action-Queue.md", render_queue("Açık Görevler", "tasks", data["tasks"], COMPANION / "Action-Queue.md"))
    atomic_write(COMPANION / "Decision-Log.md", render_queue("Karar Günlüğü", "decisions", data["decisions"], COMPANION / "Decision-Log.md"))
    atomic_write(COMPANION / "Open-Loops.md", render_queue("Açık Sorular ve Döngüler", "loops", data["loops"], COMPANION / "Open-Loops.md"))
    atomic_write(DASHBOARD, render_status(data) + _read_briefing_mirror())
    missing = [record for record in records.values() if not record['source_present']]
    stale = detect_stale_records(records, threshold_days=14)
    similar = detect_similar_records(records, similarity_threshold=0.65)
    contradictions = detect_contradictions(records)

    state_dir = VAULT / ".claude/scripts/.state"
    try:
        curation_state = json.loads((state_dir / 'curation-state.json').read_text(encoding='utf-8'))
        if not isinstance(curation_state, dict):
            curation_state = {}
    except (OSError, ValueError):
        curation_state = {}
    gate_open, gate_reason = should_curate(dt.date.today(), curation_state.get('last_curation'))
    if gate_open:
        curation = curate_queues(records)
        curation_state['last_curation'] = dt.date.today().isoformat()
        try:
            atomic_write(state_dir / 'curation-state.json', json.dumps(curation_state, ensure_ascii=False, indent=2) + '\n')
        except OSError:
            logging.error("Failed to write curation state", exc_info=True)
    else:
        curation = {'karantina': [], 'arsivlenen': [], 'birlestirme_onerisi': [],
                    'bayat_kuyruk': {'bayat': [], 'tarihsiz': [], 'acik': 0, 'esik_gun': 14}}
    # Haftalik kurasyon kapali olsa da gunluk kuyruk gercekten taranir.
    curation['bayat_kuyruk'] = sweep_stale_queue(COMPANION / 'Action-Queue.md')

    # Puanlama haftalik kurasyon kapisiyla ayni ritimde calisir: 15
    # dakikada bir calisan bakim isi pahaliya mal olmamalidir. Puan
    # bozulursa sadece rapor guncellenir; kuyruk veya kayit dosyalarina
    # dokunulmaz.
    #
    # Durum semasi burada KURULMAZ. `score.write_state` tek yazicidir ve
    # `score.py` ile ayni semayi uretir. Burada elle payload kurmak iki
    # yazici ayrismasiydi: bu blok `caps` ve `metrics` anahtarlarini
    # dusuruyor, `layers`'i duz sayiya yaziyordu; `score.py` ise
    # `blocking`/`failing` yazmiyordu, panelin okudugu `blocking` bu
    # yuzden dosyada hic bulunmuyor ve kirmizi dal olu koddu. Artik tek
    # sema var, dolayisiyla ayrisma yeniden uretilemez.
    if should_score(state_dir):
        try:
            import score
            from project_health import collect as project_health
            result = score.score(score.collect(), project_health(VAULT))
            stamp = dt.datetime.now().astimezone().isoformat(timespec='seconds')
            atomic_write(COMPANION / 'Score-Report.md', score.render_report(result, stamp))
            score.write_state(result, stamp, state_dir)
        except Exception:
            logging.error("Score pass failed", exc_info=True)

    decision_records = [r for r in records.values() if r.get('kind') == 'decisions']
    candidates = detect_concept_candidates(decision_records)
    save_concept_queue(state_dir, candidates)
    atomic_write(VAULT / 'knowledge' / 'Concept-Queue.md', render_concept_queue(candidates))

    if should_refresh_restore_proof(state_dir, backup_dir=VAULT.parent / 'second-brain-backups'):
        try:
            import memory_backup
            memory_backup.dry_run_restore(backup_dir=VAULT.parent / 'second-brain-backups', state_dir=state_dir)
        except Exception:
            logging.error("Auto dry-run-restore failed", exc_info=True)

    atomic_write(COMPANION / 'Memory-Review.md',
                 build_review(missing, stale, similar, contradictions, curation, gate_open, gate_reason,
                              concept_audit=audit_concept_links(VAULT), retired=retired))


def should_curate(today: dt.date, last_iso: str | None) -> tuple[bool, str]:
    """Tam kurasyon kapisi: Pazartesi acik, 7 gun dolunca acik, yoksa kapali."""
    if today.weekday() == 0:
        return True, 'Pazartesi'
    if not last_iso:
        return True, 'ilk calisma'
    try:
        last = dt.date.fromisoformat(last_iso)
    except ValueError:
        return True, 'bozuk tarih'
    if (today - last).days >= 7:
        return True, '7 gun doldu'
    return False, '7 gun dolmadi'


def should_score(state: Path, max_age_days: int = 7) -> bool:
    """Puanlama zamani doldu mu: ilk calisma, 7 gunden eski, hatali veya yeni test kabulu."""
    try:
        data = json.loads((state / 'score-state.json').read_text(encoding='utf-8'))
        stamp = dt.datetime.fromisoformat(str(data.get('generated', '')))
    except (OSError, ValueError, TypeError):
        return True
    if stamp.tzinfo is None:
        stamp = stamp.astimezone()
    try:
        acceptance_path = state / 'test-acceptance.json'
        if acceptance_path.is_file() and not acceptance_path.is_symlink():
            acc_data = json.loads(acceptance_path.read_text(encoding='utf-8'))
            acc_stamp = dt.datetime.fromisoformat(str(acc_data.get('generated', '')))
            if acc_stamp.tzinfo is None:
                acc_stamp = acc_stamp.astimezone()
            if acc_stamp > stamp:
                return True
    except (OSError, ValueError, TypeError):
        pass
    return (dt.datetime.now().astimezone() - stamp).days >= max_age_days


def should_refresh_restore_proof(
    state: Path,
    max_age_days: int = 30,
    backup_dir: Path | None = None,
) -> bool:
    try:
        proof = json.loads((state / 'restore-test.json').read_text(encoding='utf-8'))
        ts = dt.datetime.fromisoformat(str(proof.get('ts', '')))
    except (OSError, ValueError, TypeError):
        return True
    if not proof.get('ok'):
        return True
    now = dt.datetime.now().astimezone()
    age_days = (now - ts).days if ts.tzinfo else (dt.datetime.now() - ts).days
    if age_days >= max_age_days:
        return True

    resolved_backup_dir = backup_dir
    if resolved_backup_dir is None:
        if state.name == '.state' and state.parent.name == 'scripts' and state.parent.parent.name == '.claude':
            resolved_backup_dir = state.parent.parent.parent.parent / 'second-brain-backups'
        elif state == VAULT / '.claude/scripts/.state':
            resolved_backup_dir = VAULT.parent / 'second-brain-backups'

    if resolved_backup_dir is not None and resolved_backup_dir.is_dir():
        try:
            backups = sorted(resolved_backup_dir.glob('brain-*.zip'), key=lambda path: path.stat().st_mtime)
        except OSError:
            return True
        if backups:
            latest = backups[-1]
            if latest.is_symlink():
                return True
            if proof.get('archive') != latest.name or not proof.get('archive_sha256'):
                return True
            try:
                digest = hashlib.sha256()
                with latest.open('rb') as stream:
                    for block in iter(lambda: stream.read(1024 * 1024), b''):
                        digest.update(block)
                if proof['archive_sha256'] != digest.hexdigest():
                    return True
            except OSError:
                return True
    return False


def curate_queues(records: dict) -> dict:
    """Supheli kayitlari karantinaya oner, kayit silmez, rapor dondurur.

    Yanlis-sinif ornekleri: gorev/karar metni soru isaretiyle biterse,
    dongu metninde soru izi yoksa, metin bossa ya da yer tutucuysa.
    """
    quarantine: list[tuple[str, str, str]] = []
    for record in records.values():
        text = str(record.get('display_text', record.get('text', ''))).strip()
        kind = record.get('kind', '')
        identity = record.get('id', '')
        if not text or key(text) in ('yok', 'yoktur', 'belirtilmedi', 'none'):
            quarantine.append((identity, kind, 'bos veya yer tutucu metin'))
        elif kind in ('tasks', 'decisions') and text.endswith('?'):
            quarantine.append((identity, kind, 'soru cumlesi yanlis sinifta'))
        elif kind == 'loops' and '?' not in text and not any(w in key(text) for w in ('nedir', 'niye', 'neden', 'nasıl', 'nasil', 'mi ')):
            quarantine.append((identity, kind, 'dongude soru izi yok'))
    return {'karantina': quarantine, 'arsivlenen': [], 'birlestirme_onerisi': []}


_QUEUE_SOURCE_RE = re.compile(r'kaynak:\s*`daily/(\d{4}-\d{2}-\d{2})\.md`')


def sweep_stale_queue(queue_path: Path, today: dt.date | None = None, max_age_days: int = 14) -> dict:
    """Acik kuyruk maddelerinden kaynagi bayat olanlari listele; dosya degismez.

    Kaynak tarihi satirdaki kaynak-etiketinden (daily/YYYY-MM-DD.md) okunur.
    Isaretli (`- [x]`) satirlar sayilmaz. Tarihi okunamayan acik madde
    `tarihsiz`e duser, bayat sayilmaz.
    """
    day = today or dt.date.today()
    sweep: dict = {'bayat': [], 'tarihsiz': [], 'acik': 0, 'esik_gun': max_age_days}
    try:
        lines = Path(queue_path).read_text(encoding='utf-8').splitlines()
    except OSError:
        return sweep
    for line in lines:
        if not line.startswith('- [ ]'):
            continue
        sweep['acik'] += 1
        text = line[5:].strip()
        match = _QUEUE_SOURCE_RE.search(line)
        if not match:
            sweep['tarihsiz'].append(text)
            continue
        try:
            age = (day - dt.date.fromisoformat(match.group(1))).days
        except ValueError:
            sweep['tarihsiz'].append(text)
            continue
        if age > max_age_days:
            sweep['bayat'].append({'metin': text, 'yas_gun': age, 'kaynak': match.group(1)})
    return sweep


def audit_concept_links(vault_root: Path, today: dt.date | None = None) -> dict:
    """Kavramlarin gelen baglantisini denetle; dosyaya dokunmaz.

    Giden baglantisi olmayan kavram zaten derleyici sablonuyla engellenir;
    burada kimsenin refere etmedigi (yalitilmis) kavramlar bulunur.
    14 gunden genc yalitilmis kavram derleyiciye sure taninir (`yeni`),
    yaslisi elle kurasyon adayidir (`kronik`).
    """
    day = today or dt.date.today()
    audit: dict = {'toplam': 0, 'baglanti_dosyasi': 0, 'yalitilmis': [], 'yeni': [], 'kronik': []}
    concepts_dir = Path(vault_root) / 'knowledge' / 'concepts'
    connections_dir = Path(vault_root) / 'knowledge' / 'connections'
    try:
        concept_files = sorted(concepts_dir.glob('*.md'))
    except OSError:
        return audit
    bodies: dict[str, str] = {}
    created: dict[str, dt.date] = {}
    for path in concept_files:
        try:
            text = path.read_text(encoding='utf-8')
        except OSError:
            continue
        bodies[path.stem] = text
        match = re.search(r'^created:\s*"?(\d{4}-\d{2}-\d{2})"?', text, re.MULTILINE)
        try:
            created[path.stem] = dt.date.fromisoformat(match.group(1)) if match else None
        except ValueError:
            created[path.stem] = None
        if created[path.stem] is None:
            try:
                created[path.stem] = dt.date.fromtimestamp(path.stat().st_mtime)
            except OSError:
                created[path.stem] = day
    audit['toplam'] = len(bodies)
    try:
        connection_texts = [p.read_text(encoding='utf-8') for p in connections_dir.glob('*.md')]
    except OSError:
        connection_texts = []
    audit['baglanti_dosyasi'] = len(connection_texts)
    corpus = '\n'.join(bodies.values()) + '\n' + '\n'.join(connection_texts)
    for stem, body in bodies.items():
        incoming = corpus.count(stem) - body.count(stem)
        if incoming <= 0:
            audit['yalitilmis'].append(stem)
            age = (day - created[stem]).days
            (audit['yeni'] if age <= 14 else audit['kronik']).append(stem)
    return audit


def build_review(missing: list, stale: list, similar: list, contradictions: list,
                 curation: dict, gate_open: bool, gate_reason: str,
                 concept_audit: dict | None = None,
                 retired: list | None = None) -> str:
    review = [
        '---',
        'title: Hafıza İnceleme ve Çelişki Kuyruğu',
        f'updated: {dt.date.today().isoformat()}',
        'type: generated-memory-review',
        'status: active',
        'tags: [memory, review, contradictions, stale]',
        '---',
        '',
        '# Hafıza İnceleme ve Çelişki Kuyruğu',
        '',
        '> Bu sayfa hafızadaki eskiyen görevleri, olası çelişkileri ve kaynak değişikliklerini otomatik analiz eder.',
        '',
        '## 🔍 Kaynakta Değişen veya Silinen Maddeler',
        '',
        'Kaynak günlükte artık aynı metinle bulunmayan kayıtlar korunur. Kaynak silinmiş veya ifade değişmiş olabilir.',
        ''
    ]
    if missing:
        for record in missing:
            review.append(f"- `{record['id']}`: {record.get('display_text', record['text'])} — önceki kaynak: `daily/{record['source']}`")
    else:
        review.append('- İncelenecek kaynak değişikliği yok.')
    review.append('')

    review.append('## 🚧 Kuyruk Dışına Alınan Maddeler')
    review.append('')
    review.append('Bunlar silinmedi; `retired` işaretiyle kuyruktan çıkarıldı. '
                  'Görev olmayan veya yeni sürümüyle değiştirilmiş kayıtlar burada korunur. '
                  'Geri almak için `echo.py queue unretire "<metin>"`.')
    review.append('')
    if retired:
        for record in retired:
            review.append(f"- `{record['id']}`: {record.get('display_text', record['text'])}"
                          f" — gerekçe: {record.get('retired_reason', 'yok')}"
                          f" ({record.get('retired_on', '?')})"
                          + (f" — yeni kayıt: `{record['superseded_by']}`" if record.get('superseded_by') else ''))
    else:
        review.append('- Kuyruk dışına alınmış madde yok.')
    review.append('')

    review.append('## ⏳ Uzun Süredir Açık Görevler (> 14 Gün)')
    review.append('')
    review.append('Yaş ilk görülme tarihidir; bilginin yanlış veya işin geçersiz olduğunu kanıtlamaz.')
    review.append('')
    if stale:
        for record, age in stale:
            review.append(f"- `{record['id']}`: **[{age} gün önce]** {record.get('display_text', record['text'])} — kaynak: `daily/{record['source']}`")
    else:
        review.append('- 14 günden eski bekleyen açık görev yok.')
    review.append('')

    review.append('## 👥 Yinelenen veya Benzer Maddeler')
    review.append('')
    if similar:
        for r1, r2, score in similar:
            review.append(f"- Benzerlik: %{int(score*100)}:")
            review.append(f"  - `{r1['id']}`: {r1.get('display_text', r1['text'])} (`daily/{r1['source']}`)")
            review.append(f"  - `{r2['id']}`: {r2.get('display_text', r2['text'])} (`daily/{r2['source']}`)")
    else:
        review.append('- Çakışan veya yinelenen açık görev tespit edilmedi.')
    review.append('')

    review.append('## ⚠️ Olası Karar Çelişkileri ve Zıtlık İpuçları')
    review.append('')
    if contradictions:
        for r1, r2, reason in contradictions:
            review.append(f"- **{reason}**:")
            review.append(f"  - `{r1['id']}` ({r1['kind']}): {r1.get('display_text', r1['text'])} (`daily/{r1['source']}`)")
            review.append(f"  - `{r2['id']}` ({r2['kind']}): {r2.get('display_text', r2['text'])} (`daily/{r2['source']}`)")
    else:
        review.append('- Tespit edilen belirgin bir karar çelişkisi yok.')
    review.append('')

    review.append('## Kurasyon')
    review.append('')
    review.append(f"- Çalışma tarihi: {dt.date.today().isoformat()}")
    review.append(f"- Tam geçiş: {'açık' if gate_open else 'kapalı'} (neden: {gate_reason})")
    quarantined = curation.get('karantina', [])
    if quarantined:
        review.append(f"- Karantinaya alınan kayıt: **{len(quarantined)}**")
        for identity, kind, reason in quarantined:
            review.append(f"  - `{identity}` ({kind}): {reason}")
    else:
        review.append('- Karantinaya alınan kayıt yok.')
    review.append('')

    review.append('## 🧹 Kaynak Tarihine Göre Açık Görevler')
    review.append('')
    sweep = curation.get('bayat_kuyruk') or {}
    stale_items = sweep.get('bayat', [])
    dateless = sweep.get('tarihsiz', [])
    review.append(f"- Tarama: {sweep.get('acik', 0)} açık madde, eşik {sweep.get('esik_gun', 14)} gün.")
    if stale_items:
        review.append(f"- Kaynak tarihi 14 günü aşan madde: **{len(stale_items)}**")
        for item in stale_items:
            review.append(f"  - **[{item['yas_gun']} gün]** {item['metin']}")
    else:
        review.append('- Kaynak tarihi eşiğini aşan açık görev yok.')
    if dateless:
        review.append(f"- Tarihsiz madde (yaş hesaplanamaz): **{len(dateless)}**")
    review.append('')

    review.append('## 🔗 Kavram Bağlantı Denetimi')
    review.append('')
    if concept_audit is None:
        review.append('- Denetim verisi yok.')
    else:
        isolated = concept_audit.get('yalitilmis', [])
        review.append(f"- Kavram: {concept_audit.get('toplam', 0)}, bağlantı dosyası: {concept_audit.get('baglanti_dosyasi', 0)}, yalıtılmış: **{len(isolated)}**")
        fresh = concept_audit.get('yeni', [])
        chronic = concept_audit.get('kronik', [])
        if fresh:
            review.append(f"  - Yeni (derleyiciye süre): {', '.join(f'`{s}`' for s in fresh)}")
        if chronic:
            review.append(f"  - Kronik (elle kürasyon adayı): {', '.join(f'`{s}`' for s in chronic)}")
        if not isolated:
            review.append('- Yalıtılmış kavram yok.')
    review.append('')

    return '\n'.join(review) + '\n'


def _wordset(text: str) -> set[str] | None:
    words = set(re.findall(r'\w+', key(text or '')))
    return words if len(words) >= 2 else None


def detect_concept_candidates(decisions: list, threshold: float = 0.65) -> list[dict]:
    """Karar kayitlarini benzerlikle kumele, 3+ uyeli kumeleri aday say."""
    items = [r for r in decisions if _wordset(r.get('display_text') or r.get('text')) is not None]
    sets = [_wordset(r.get('display_text') or r.get('text')) for r in items]
    sizes = [len(s) for s in sets]
    # Ayni kayipsiz on filtre: Jaccard = I/(a+b-I), I <= min(a,b), esik `t`
    # icin b <= a/t gerekir. Ayrica birlestirme kumesi **kurmak** yerine
    # boyutu `a + b - I` ile hesaplanir; ayni sonuc, yarisi kadar is.
    max_ratio = 1.0 / threshold if threshold else 0.0
    parent = list(range(len(items)))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    for i in range(len(items)):
        a = sizes[i]
        for j in range(i + 1, len(items)):
            b = sizes[j]
            if max(a, b) > min(a, b) * max_ratio:
                continue
            intersection = len(sets[i] & sets[j])
            union_size = a + b - intersection
            if union_size and intersection / union_size >= threshold:
                union(i, j)
    clusters: dict[int, list[int]] = {}
    for i in range(len(items)):
        clusters.setdefault(find(i), []).append(i)
    candidates = []
    for members in clusters.values():
        if len(members) >= 3:
            texts = [(items[i].get('display_text') or items[i].get('text')) for i in members]
            candidates.append({
                'members': [items[i]['id'] for i in members],
                'ornek': max(texts, key=len),
                'uye_sayisi': len(members),
            })
    return candidates


def load_concept_queue(state_dir: Path) -> dict:
    try:
        queue = json.loads((state_dir / 'concept-queue.json').read_text(encoding='utf-8'))
        if isinstance(queue, dict) and isinstance(queue.get('queue'), list):
            return queue
    except (OSError, ValueError):
        pass
    return {'queue': [], 'updated': None, 'candidates': 0}


def save_concept_queue(state_dir: Path, candidates: list) -> dict:
    queue = {
        'queue': candidates,
        'updated': dt.date.today().isoformat(),
        'candidates': len(candidates),
    }
    state_dir.mkdir(parents=True, exist_ok=True)
    atomic_write(state_dir / 'concept-queue.json', json.dumps(queue, ensure_ascii=False, indent=2) + '\n')
    return queue


def render_concept_queue(candidates: list) -> str:
    lines = [
        '---',
        'title: Kavram Aday Kuyrugu',
        f'updated: {dt.date.today().isoformat()}',
        'type: generated-concept-queue',
        'status: active',
        'tags: [concepts, queue, generated]',
        '---',
        '',
        '# Kavram Aday Kuyrugu',
        '',
        '> Ayni temada 3+ karar birikince kavram adayi olur. Derleyici bu listeyi okur.',
        '',
    ]
    if not candidates:
        lines.append('- Bekleyen kavram adayi yok.')
    for candidate in candidates:
        lines.append(f"- **{candidate['uye_sayisi']} karar**: {candidate['ornek']}")
        lines.append(f"  - kayitlar: {', '.join('`' + m + '`' for m in candidate['members'])}")
    return '\n'.join(lines) + '\n'


def detect_stale_records(records: dict, threshold_days: int = 14) -> list[tuple[dict, int]]:
    today = dt.date.today()
    stale = []
    for record in records.values():
        if (record.get('kind') == 'tasks' and not record.get('checked', False)
                and not record.get('retired')):
            try:
                first_date = dt.date.fromisoformat(record.get('first_seen', ''))
                age_days = (today - first_date).days
                if age_days > threshold_days:
                    stale.append((record, age_days))
            except (ValueError, TypeError):
                continue
    stale.sort(key=lambda x: x[1], reverse=True)
    return stale


def detect_similar_records(records: dict, similarity_threshold: float = 0.65, max_pairs: int = 50) -> list[tuple[dict, dict, float]]:
    # Yalniz acik gorev/soru: mukerrer orada is uretir. 1836 canli karar
    # kaydi taramayi O(N^2) buyutuyor ve onerileri kimse uygulamiyordu.
    candidates = [r for r in records.values()
                  if r.get('kind') in ('tasks', 'loops')
                  and not r.get('checked', False) and not r.get('retired')]
    if len(candidates) > 500:
        import logging
        logging.warning("detect_similar_records: %d records exceeds 500 — performance may degrade", len(candidates))
    # Pre-compute word sets to avoid O(N²) re-computation
    # key() ve isaretler de kayit basina bir kez: ic dongude her cift icin yeniden
    # hesaplaniyordu (2026-11-14: ~2M key() cagrisi, calisma basina ~21 sn CPU).
    word_cache: list[set[str] | None] = []
    size_cache: list[int] = []
    text_cache: list[str] = []
    marker_cache: list[set[str]] = []
    for r in candidates:
        t = key(r.get('display_text') or r.get('text') or '')
        w = set(re.findall(r'\w+', t))
        word_cache.append(w if len(w) >= 2 else None)
        size_cache.append(len(w))
        text_cache.append(t)
        marker_cache.append(set(re.findall(r'\b(?:[0-9]+|[a-f0-9]{7,40})\b', t)))
    # Kayipsiz on filtre. Jaccard = I/(a+b-I) ve I <= min(a,b). Esik `t`
    # icin: a >= t(a+b)/(1+t), yani b <= a/t. Bu nedenle **ciftin daha
    # uzun kumesi daha kisa olanin 1/t katindan buyukse eslige ulasamaz**
    # ve hicbir kume islemi yapmadan atlanabilir. Sonuc degismez; yalnizca
    # karsilastirilacak cift sayisi azalir. 437 kayitta kume islemleri
    # 95k -> birkac yuz.
    max_ratio = 1.0 / similarity_threshold if similarity_threshold else 0.0
    duplicates = []
    seen_pairs = set()
    for i in range(len(candidates)):
        if word_cache[i] is None:
            continue
        w1 = word_cache[i]
        r1 = candidates[i]
        a = size_cache[i]
        for j in range(i + 1, len(candidates)):
            if word_cache[j] is None:
                continue
            b = size_cache[j]
            # Uzunluk orani esigi tutturamaz; kume islemine gerek yok.
            if max(a, b) > min(a, b) * max_ratio:
                continue
            r2 = candidates[j]
            # Kararlar olay tarihcesidir. Turler arasi yalniz birebir metin
            # siniflandirma tekrari adayi; farkli MS/commit kimlikleri farkli islerdir.
            kind1, kind2 = r1.get('kind'), r2.get('kind')
            if kind1 == kind2:
                if kind1 not in ('tasks', 'loops'):
                    continue
                if marker_cache[i] != marker_cache[j]:
                    continue
            elif text_cache[i] != text_cache[j] or not ({kind1, kind2} & {'tasks', 'loops'}):
                continue
            if r1['id'] == r2['id']:
                continue
            pair_key = tuple(sorted([r1['id'], r2['id']]))
            if pair_key in seen_pairs:
                continue
            w2 = word_cache[j]
            intersection = len(w1 & w2)
            union = a + b - intersection
            jaccard = intersection / union if union else 0.0
            if jaccard >= similarity_threshold:
                seen_pairs.add(pair_key)
                duplicates.append((r1, r2, jaccard))
                # Early exit once enough pairs found
                if len(duplicates) >= max_pairs:
                    duplicates.sort(key=lambda x: x[2], reverse=True)
                    return duplicates
    duplicates.sort(key=lambda x: x[2], reverse=True)
    return duplicates


TURKISH_STOPWORDS = {
    "acaba", "altı", "ama", "ancak", "arada", "artık", "asla", "ayrıca", "az",
    "bana", "bazen", "bazı", "belki", "ben", "benden", "beni", "benim", "beri",
    "bile", "bin", "bir", "biri", "birkaç", "birkez", "birçok", "biri", "birisi",
    "biz", "bizden", "bize", "bizi", "bizim", "böyle", "böylece", "bu", "buna",
    "bunda", "bundan", "bunlar", "bunları", "bunların", "bunu", "bunun", "burada",
    "çok", "çünkü", "da", "daha", "dahi", "de", "defa", "değil", "diğer", "diye",
    "doksan", "dokuz", "dolayı", "dolayısıyla", "dört", "edecek", "eden", "ederek",
    "edilecek", "ediliyor", "edilmesi", "ediyor", "eğer", "elli", "en", "etmesi",
    "etti", "ettiği", "ettiğini", "fakat", "gibi", "göre", "halen", "hangi",
    "hatta", "hem", "henüz", "hep", "hepsi", "her", "herhangi", "herkesin", "hiç",
    "hiçbir", "için", "iki", "ile", "ilgili", "ise", "işte", "itibaren", "itibariyle",
    "kadar", "karşın", "katrilyon", "kendi", "kendine", "kendini", "kesin",
    "kesinlikle", "ki", "kim", "kimden", "kime", "kimi", "kimse", "kırk", "milyar",
    "milyon", "mu", "mü", "mı", "nasıl", "ne", "neden", "nedenle", "nerde",
    "nerede", "nereye", "nitekim", "o", "olan", "olarak", "oldu", "olduğu",
    "olduğunu", "olduklarını", "olmadı", "olmadığı", "olmak", "olması", "olmayan",
    "olmaz", "olsa", "olsun", "olup", "olur", "olursa", "oluyor", "on", "ona",
    "ondan", "onlar", "onlardan", "onları", "onların", "onu", "onun", "otuz",
    "öyle", "oysa", "pek", "rağmen", "sadece", "sanki", "sekiz", "seksen", "sen",
    "senden", "sana", "seni", "senin", "siz", "sizden", "size", "sizi", "sizin",
    "sonra", "şayet", "şey", "şeyden", "şeye", "şeyi", "şeyler", "şimdi", "şöyle",
    "şu", "şuna", "şunda", "şundan", "şunları", "şunu", "tabii", "tam", "tamam",
    "tamamen", "tarafından", "trilyon", "tüm", "üç", "üzere", "var", "vardı",
    "ve", "veya", "veyahut", "ya", "yani", "yedi", "yetmiş", "yine", "yirmi",
    "yok", "yoksa", "yüz", "zaten", "zaman", "1", "2", "3", "4", "5", "6", "7", "8", "9", "0",
}


def detect_contradictions(records: dict) -> list[tuple[dict, dict, str]]:
    positives = {'kullanılacak', 'aktif', 'açık', 'etkin', 'yapılacak', 'eklendi', 'var', 'başarılı'}
    negatives = {'kullanılmayacak', 'pasif', 'kapalı', 'devre dışı', 'yapılmayacak', 'kaldırıldı', 'yok', 'başarısız', 'iptal'}
    items = [r for r in records.values() if not r.get('retired')]
    content: dict[str, set[str]] = {}
    polarity: dict[str, tuple[bool, bool]] = {}
    for record in items:
        text = record.get('display_text') or record.get('text') or ''
        words = set(re.findall(r'\w+', key(text)))
        polarity[record['id']] = (bool(words & positives), bool(words & negatives))
        content[record['id']] = {w for w in (words - positives - negatives - TURKISH_STOPWORDS) if len(w) >= 4}
    # Belge sıklığı: sık geçen kelime (engine df=44, commit df=20) ayırt etmez.
    # Eşik mutlak tutulur: 3+ kayıtta geçen terim konu sözcüğüdür, kanıt değil.
    doc_freq: dict[str, int] = {}
    for words in content.values():
        for word in words:
            doc_freq[word] = doc_freq.get(word, 0) + 1
    rarity_cap = 3
    contradictions = []
    seen = set()
    for i in range(len(items)):
        r1 = items[i]
        has_pos1, has_neg1 = polarity[r1['id']]
        if not (has_pos1 ^ has_neg1):
            continue
        for j in range(i + 1, len(items)):
            r2 = items[j]
            pair_key = tuple(sorted([r1['id'], r2['id']]))
            if pair_key in seen:
                continue
            has_pos2, has_neg2 = polarity[r2['id']]
            if not (has_pos2 ^ has_neg2):
                continue
            if (has_pos1 and has_neg2) or (has_neg1 and has_pos2):
                overlap = content[r1['id']] & content[r2['id']]
                distinctive = {w for w in overlap if doc_freq.get(w, 0) <= rarity_cap}
                if len(distinctive) >= 2:
                    seen.add(pair_key)
                    reason = f"Zıt kutup tespiti (ayırt edici terimler: {', '.join(sorted(distinctive))})"
                    contradictions.append((r1, r2, reason))
    return contradictions


def check_remote_sync(vault_root: Path) -> dict:
    """origin gerisindeki commit + izlenmeyen dosya sayisi (itme-kaniti).

    git status zaten .gitignore'a saygi duyar; .state icerigi ve gizli
    dosyalar bu yuzden sayiya girmez, gizli-dize taramasi ayri yapilir.
    """
    result: dict = {'unpushed': 0, 'untracked': 0, 'modified': 0, 'behind': 0, 'error': None}
    try:
        rev = subprocess.run(
            ['git', 'rev-list', '--count', '@{u}..HEAD'],
            cwd=vault_root, capture_output=True, text=True, timeout=15)
        if rev.returncode == 0:
            result['unpushed'] = int((rev.stdout or '').strip() or 0)
            behind = subprocess.run(
                ['git', 'rev-list', '--count', 'HEAD..@{u}'],
                cwd=vault_root, capture_output=True, text=True, timeout=15)
            if behind.returncode == 0:
                result['behind'] = int((behind.stdout or '').strip() or 0)
            else:
                result['error'] = 'upstream-okunamadi'
        else:
            result['error'] = 'upstream-yok'
    except (OSError, subprocess.TimeoutExpired, ValueError):
        result['error'] = 'git-erisilemedi'
    try:
        status = subprocess.run(
            ['git', 'status', '--porcelain', '-z', '--untracked-files=all'],
            cwd=vault_root, capture_output=True, text=True, timeout=15)
        if status.returncode == 0:
            entries = iter((status.stdout or '').split('\0'))
            for entry in entries:
                if not entry:
                    continue
                code = entry[:2]
                if code == '??':
                    result['untracked'] += 1
                else:
                    result['modified'] += 1
                    if 'R' in code or 'C' in code:
                        next(entries, None)  # -z rename/copy eski yol girdisi
        elif result['error'] is None:
            result['error'] = 'git-erisilemedi'
    except (OSError, subprocess.TimeoutExpired):
        if result['error'] is None:
            result['error'] = 'git-erisilemedi'
    return result


def remote_sync_row(result: dict) -> tuple[str, str]:
    if result.get('error'):
        return '🟡', f"uzak durum okunamadi: {result['error']}"
    unpushed = int(result.get('unpushed', 0))
    untracked = int(result.get('untracked', 0))
    modified = int(result.get('modified', 0))
    behind = int(result.get('behind', 0))
    if not any((unpushed, untracked, modified, behind)):
        return '🟢', 'yerel upstream ile esit; calisma agaci temiz (canli uzak kontrol yok)'
    return '🟡', (f"{unpushed} itilmemis commit; {behind} geride commit; "
                  f"{untracked} izlenmeyen; {modified} degismis dosya "
                  '(yerel upstream; canli uzak kontrol yok)')


def _latest_local_backup_info(vault: Path) -> tuple[Path, float] | None:
    """Return the newest non-symlink local backup archive and its conservative age in hours."""
    backup_dir = vault.parent / 'second-brain-backups'
    if not backup_dir.is_dir():
        return None
    try:
        backups = sorted(backup_dir.glob('brain-*.zip'), key=lambda path: path.stat().st_mtime)
    except OSError:
        return None
    if not backups:
        return None
    latest = backups[-1]
    if latest.is_symlink():
        return None
    try:
        age_hours = (dt.datetime.now(dt.timezone.utc).timestamp() - latest.stat().st_mtime) / 3600
        import memory_backup
        named_date = memory_backup.parse_archive_date(latest.name)
        if named_date is not None:
            named_age = (dt.datetime.now() - named_date).total_seconds() / 3600
            if named_age < 0:
                age_hours = named_age
            elif age_hours >= 0:
                age_hours = max(age_hours, named_age)
        return latest, age_hours
    except (OSError, ValueError):
        return None


def backup_service_health(vault: Path) -> tuple[str, str]:
    """Read the last systemd attempt only for this exact vault; never run it."""
    executable = shutil.which('systemctl')
    if not executable:
        return '🟡', 'bilinmiyor; systemd kullanılamıyor'
    properties = ('LoadState', 'WorkingDirectory', 'ActiveState', 'Result',
                  'ExecMainStatus', 'ExecMainStartTimestampMonotonic')
    try:
        result = subprocess.run(
            [executable, '--user', 'show', 'ikinci-beyin-backup.service',
             '--no-pager', '--property=' + ','.join(properties)],
            capture_output=True, text=True, timeout=3, check=False)
        if result.returncode:
            return '🟡', 'bilinmiyor; servis sorgulanamadı'
        values = dict(line.split('=', 1) for line in result.stdout.splitlines() if '=' in line)
        if values.get('LoadState') != 'loaded':
            return '🟡', 'bilinmiyor; yedek servisi yüklü değil'
        directory = values.get('WorkingDirectory', '')
        if not directory or not Path(directory).is_absolute() or Path(directory).resolve() != vault.resolve():
            return '🟡', 'bilinmiyor; servis bu kasaya bağlı değil'
        active = values.get('ActiveState')
        if active in {'active', 'activating', 'deactivating', 'reloading'}:
            return '🟡', 'yedek servisi çalışıyor; son deneme henüz tamamlanmadı'
        if active == 'failed':
            return '🔴', 'son yedek denemesi başarısız; mevcut arşiv yeni snapshot kanıtı değildir'
        if active != 'inactive':
            return '🟡', 'bilinmiyor; servis durumu tanınmıyor'
        started = int(values.get('ExecMainStartTimestampMonotonic', '0'))
        status = int(values.get('ExecMainStatus', '-1'))
        outcome = values.get('Result', '')
        failures = {'exit-code', 'signal', 'core-dump', 'timeout', 'watchdog',
                    'start-limit-hit', 'resources', 'protocol', 'oom-kill'}
        if outcome in failures or status > 0:
            return '🔴', 'son yedek denemesi başarısız; mevcut arşiv yeni snapshot kanıtı değildir'
        if outcome == 'success' and status == 0:
            if started > 0:
                return '🟢', 'son servis denemesi başarılı; arşiv bütünlüğü ve yaşı ayrı ölçülür'
            latest_info = _latest_local_backup_info(vault)
            if latest_info is not None:
                latest, age_hours = latest_info
                return '🟢', f"bu boot'ta çalışmadı (Result=success); son arşiv {latest.name} ({age_hours:.1f} saat)"
            return '🟢', "son servis denemesi başarılı (Result=success); bu boot'ta henüz çalışmadı"
        if started <= 0 or status < 0:
            if outcome == '' and status <= 0:
                latest_info = _latest_local_backup_info(vault)
                if latest_info is not None and 0 <= latest_info[1] <= 36:
                    latest, age_hours = latest_info
                    return '🟢', f"bu boot'ta çalışmadı; son arşiv taze: {latest.name} ({age_hours:.1f} saat)"
            return '🟡', 'bilinmiyor; tamamlanmış yedek denemesi kanıtı yok'
        return '🟡', 'bilinmiyor; son deneme sonucu tanınmıyor'
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return '🟡', 'bilinmiyor; servis kontrolü tamamlanamadı'


def publish_health(state: Path, health: dict) -> None:
    atomic_write(state / 'maintenance-health.json', json.dumps(health, indent=2) + '\n')
    rows = []
    maintenance_status = '🔴' if health['status'] == 'failed' else ('🟢' if health['status'] == 'ok' else '🟡')
    rows.append(('Bakım', maintenance_status,
                 (f"{health.get('error')}; son başarılı: {health.get('last_success', 'bilinmiyor')}"
                  if health.get('error') else f"başarılı: {health.get('last_success', 'bilinmiyor')}")))
    # Bakımın alt adımları. `maintain()` yalnız `_maintain_locked` bir
    # istisna FIŞIRIRSA 'failed' yazar; inbox ve kural öğrenme hataları
    # yakalandığı için 'ok' sayılıyor ve panelde görünmüyordu.
    steps_path = state / 'pipeline-steps.json'
    try:
        steps = json.loads(steps_path.read_text(encoding='utf-8'))
        if not isinstance(steps, dict):
            steps = None
    except (OSError, ValueError):
        steps = None
    if steps is None:
        rows.append(('Bakım alt adımları', '🟡', 'alt adım kaydı yok'))
    elif steps:
        step_detail = '; '.join(f"{step}: {msg}" for step, msg in sorted(steps.items()))[:200]
        rows.append(('Bakım alt adımları', '🔴', step_detail))
    else:
        rows.append(('Bakım alt adımları', '🟢', 'inbox ve kural öğrenme temiz'))
    flush_path = state / 'last-flush.json'
    flush_state = {}
    try:
        flush_state = json.loads(flush_path.read_text(encoding="utf-8"))
        if not isinstance(flush_state, dict):
            raise ValueError("invalid-flush-state")
        from flush_health import classify
        flush_status, flush_detail = classify(flush_state)
    except (OSError, ValueError):
        flush_status, flush_detail = '🟡', 'henüz gerçek oturum kapanışı kanıtı yok'
    rows.append(('Sohbet özeti', flush_status, flush_detail))
    provenance = str(flush_state.get('provenance', '') or '')
    if provenance in ('claude', 'antigravity'):
        rows.append(('Özet kaynağı', '🟢', f"özet kaynağı: model ({provenance})"))
    elif provenance == 'offline':
        rows.append(('Özet kaynağı', '🟡', 'özet kaynağı: çevrimdışı yedek'))
    else:
        rows.append(('Özet kaynağı', '🟡', 'özet kaynağı: bilinmiyor'))
    compile_path = state / 'compile-state.json'
    try:
        compile_state = json.loads(compile_path.read_text(encoding="utf-8"))
        compile_status = '🟢' if compile_state.get('last_status') in ('ok', 'no-changes') else '🔴'
        compile_detail = f"{compile_state.get('last_status', 'durum yok')}; {compile_state.get('last_run', 'zaman yok')}"
    except (OSError, ValueError):
        compile_status, compile_detail = '🟡', 'henüz knowledge derleme kanıtı yok'
    rows.append(('Knowledge derleyicisi', compile_status, compile_detail))
    daily_files = sorted(DAILY.glob('*.md')) if DAILY.is_dir() else []
    # Yeni kurulumda henüz oturum olmaması arıza değildir.
    rows.append(('Günlük log', '🟢' if daily_files else '🟡',
                 daily_files[-1].name if daily_files else 'henüz günlük yok'))
    backup_dir = VAULT.parent / 'second-brain-backups'
    backups = []
    backup_status, backup_detail = ('🟡', 'henüz doğrulanmış yedek kanıtı yok')
    try:
        backups = sorted(backup_dir.glob('brain-*.zip'), key=lambda path: path.stat().st_mtime) if backup_dir.is_dir() else []
    except OSError:
        backup_status, backup_detail = '🔴', 'yerel arşivler okunamadı'
    if backups:
        try:
            import memory_backup
            if backups[-1].is_symlink():
                raise ValueError('unsafe-backup-link')
            count = len(memory_backup.verify(backups[-1])['files'])
            age_hours = (dt.datetime.now(dt.timezone.utc).timestamp() - backups[-1].stat().st_mtime) / 3600
            named_date = memory_backup.parse_archive_date(backups[-1].name)
            if named_date is not None:
                # Archive names use the creator's local wall time. A copied or
                # touched archive must not become younger than its named date.
                named_age = (dt.datetime.now() - named_date).total_seconds() / 3600
                if named_age < 0:
                    age_hours = named_age
                elif age_hours >= 0:
                    age_hours = max(age_hours, named_age)
            backup_status = '🟡' if age_hours > 48 or age_hours < 0 else '🟢'
            backup_detail = f"{backups[-1].name}; {count} dosya arşiv bütünlüğü doğrulandı; yaş {age_hours:.1f} saat"
            if age_hours > 48:
                backup_detail += '; bayat (48 saat sınırı)'
            elif age_hours < 0:
                backup_detail += '; arşiv zamanı gelecekte'
            backup_detail += '; son snapshot denemesi sonucu değildir'
        except (OSError, ValueError, zipfile.BadZipFile, KeyError):
            backup_status, backup_detail = '🔴', f"bozuk veya doğrulanamadı: {backups[-1].name}"
    rows.append(('Yerel yedek', backup_status, backup_detail))
    service_status, service_detail = backup_service_health(VAULT)
    rows.append(('Yedek servisi', service_status, service_detail))

    try:
        restore_test = json.loads((state / 'restore-test.json').read_text(encoding='utf-8'))
        ts = dt.datetime.fromisoformat(str(restore_test.get('ts', '')))
        now = dt.datetime.now().astimezone()
        age_days = (now - ts).days if ts.tzinfo else (dt.datetime.now() - ts).days
        current_archive_sha = None
        if backups and not backups[-1].is_symlink():
            digest = hashlib.sha256()
            with backups[-1].open('rb') as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b''):
                    digest.update(block)
            current_archive_sha = digest.hexdigest()
        if not restore_test.get('ok') or not 0 <= age_days < 31:
            restore_status, restore_detail = '🟡', 'kuru-restore kaniti bayat veya basarisiz'
        elif not backups:
            restore_status, restore_detail = '🟡', 'tarihsel kuru-restore kaydı var; güncel arşiv yok'
        elif restore_test.get('archive') != backups[-1].name:
            restore_status, restore_detail = '🟡', 'kuru-restore kanıtı eski veya başka arşive ait; son arşiv için kabul yok'
        elif not restore_test.get('archive_sha256'):
            restore_status, restore_detail = '🟡', 'kuru-restore arşiv SHA kanıtı yok; kabul bilinmiyor'
        elif restore_test['archive_sha256'] != current_archive_sha:
            restore_status, restore_detail = '🟡', 'kuru-restore başka arşiv baytlarına ait; güncel SHA eşleşmiyor'
        else:
            restore_status = '🟢'
            restore_detail = f"{restore_test.get('archive', 'arsiv')}; {restore_test.get('files', 0)} dosya kuru-restore {age_days} gun once"
    except (OSError, ValueError, TypeError):
        restore_status, restore_detail = '🟡', 'henuz kuru-restore kaniti yok'
    rows.append(('Kuru-restore', restore_status, restore_detail))

    # Commit esligi calisma agacinin veya yerel ZIP yedeginin esligi degildir.
    sync_status, sync_detail = remote_sync_row(check_remote_sync(VAULT))
    rows.append(('Uzak eşitleme', sync_status, sync_detail))

    remote_backup_path = state / 'uzak-yedek.json'
    if remote_backup_path.exists() or remote_backup_path.is_symlink():
        try:
            if remote_backup_path.is_symlink():
                raise ValueError('unsafe-remote-backup-link')
            remote_data = json.loads(remote_backup_path.read_text(encoding='utf-8'))
            if not isinstance(remote_data, dict):
                raise ValueError('invalid-remote-backup')
            remote_state = str(remote_data.get('durum') or remote_data.get('status') or '')
            remote_time_raw = str(remote_data.get('zaman') or remote_data.get('ts') or '')
            remote_detail_text = str(remote_data.get('ayrinti') or remote_data.get('detail') or '')
            remote_stamp = dt.datetime.fromisoformat(remote_time_raw)
            if remote_stamp.tzinfo is None:
                remote_stamp = remote_stamp.astimezone()
            remote_age_hours = (dt.datetime.now().astimezone() - remote_stamp).total_seconds() / 3600
            if remote_state == 'ok':
                if -0.1 <= remote_age_hours <= 48:
                    rb_status = '🟢'
                    rb_detail = f"ok ({max(0.0, remote_age_hours):.1f} saat önce)"
                    if remote_detail_text:
                        rb_detail += f"; {remote_detail_text}"
                else:
                    rb_status = '🟡'
                    rb_detail = f"bayat veya geçersiz zaman ({remote_age_hours:.1f} saat); {remote_detail_text}"
            elif remote_state:
                rb_status = '🔴'
                rb_detail = f"{remote_state}; {remote_detail_text} ({remote_time_raw[:19]})".strip()
            else:
                rb_status = '🟡'
                rb_detail = 'uzak yedek durumu bilinmiyor'
        except (OSError, ValueError, TypeError):
            rb_status, rb_detail = '🟡', 'uzak yedek kaydı okunamadı'
        rows.append(('Uzak yedek', rb_status, rb_detail))

    # Disk and storage health metric
    try:
        usage = shutil.disk_usage(VAULT)
        free_gb = usage.free / (1024 ** 3)
        total_gb = usage.total / (1024 ** 3)
        backup_size_mb = sum(b.stat().st_size for b in backups) / (1024 ** 2) if backups else 0.0
        storage_status = '🔴' if free_gb < 1.0 else '🟢'
        storage_detail = f"{free_gb:.1f} GB / {total_gb:.1f} GB boş; {len(backups)} yerel yedek ({backup_size_mb:.2f} MB)"
    except Exception:
        logging.error("Failed to read disk usage information", exc_info=True)
        storage_status, storage_detail = '🟡', 'disk bilgisi okunamadı'
    rows.append(('Disk ve Depolama', storage_status, storage_detail))

    # Puan satiri: haftalik kurasyon kapisiyla ayni ritimde guncellenir.
    # Puan duserse bu bir alarm sinyalidir; panelde gorunur olmasi,
    # puanin sessizce bayatlamasindan iyidir.
    try:
        with open(SCORE_STATE_PATH, encoding='utf-8') as handle:
            score_data = json.load(handle)
        overall = float(score_data.get('overall', 0))
        stamp = dt.datetime.fromisoformat(str(score_data.get('generated', '')))
        age = (dt.datetime.now().astimezone() - stamp).days if stamp.tzinfo else 0
        blocking = len(score_data.get('blocking') or [])
        if score_data.get('measurement_status') == 'incomplete' or score_data.get('unknown'):
            score_status, score_detail = '🟡', f"olcum eksik; {len(score_data.get('unknown') or [])} bilinmeyen metrik; {overall}/10 yalniz temkinli alt sinir"
        elif blocking:
            score_status, score_detail = '🔴', f"{overall}/10; {blocking} bloklayan metrik; olcum: {score_data.get('generated', '')[:16]}"
        elif age >= 8:
            score_status, score_detail = '🟡', f"{overall}/10; puan {age} gun eski; olcum: {score_data.get('generated', '')[:16]}"
        elif overall < 7:
            score_status, score_detail = '🟡', f"{overall}/10; onarim siraasina bakin"
        else:
            score_status, score_detail = '🟢', f"{overall}/10; {score_data.get('generated', '')[:16]}"
    except (OSError, ValueError, TypeError):
        score_status, score_detail = '🟡', 'puan kaydi yok'
    rows.append(('Puanlama', score_status, score_detail))

    test_evidence = acceptance(VAULT)
    test_status = test_evidence['status']
    test_icon = '🟢' if test_status == 'passed' else ('🔴' if test_status == 'failed' else '🟡')
    rows.append(('Python test kabulü', test_icon,
                 f"{test_status}; test {test_evidence.get('tests', '?')}; "
                 f"atlanan {test_evidence.get('skipped', '?')}; offline Python, platform kabulü degil"))

    # Enjeksiyon olcumu: session-start emit oncesi .state/injection-meter.json
    # yazar. Once dosya okunur, sonra esige gore karar verilir.
    try:
        meter = json.loads((state / 'injection-meter.json').read_text(encoding='utf-8'))
        total = int(meter.get('total', meter.get('total_chars', 0)))
        truncated = meter.get('truncated', 0)
        kesinti_var = bool(truncated) and str(truncated) not in ('0', 'False', 'false')
        kesinti_bilgi = 'var' if kesinti_var else 'yok'
        if total > 16000:
            injection_status, injection_detail = '🔴', f"toplam {total} karakter; kesinti: {kesinti_bilgi} (bütçe aşımı)"
        elif kesinti_var and total < 2000:
            injection_status, injection_detail = '🔴', f"toplam {total} karakter; kesinti: {kesinti_bilgi} (kırpma-diagnostiği, bağlam bozuk)"
        elif kesinti_var:
            injection_status, injection_detail = '🟡', f"toplam {total} karakter; kesinti: {kesinti_bilgi}"
        else:
            injection_status, injection_detail = '🟢', f"toplam {total} karakter; kesinti: {kesinti_bilgi}"
        if meter.get('generated'):
            meter_stamp = dt.datetime.fromisoformat(meter['generated'])
            if meter_stamp.tzinfo is None:
                raise ValueError('meter-timezone-missing')
            meter_age = (dt.datetime.now().astimezone()-meter_stamp).total_seconds()
            if meter_age < -300 or meter_age > 7*86400:
                if injection_status == '🟢': injection_status = '🟡'
                injection_detail += '; olcum bayat veya saati gecersiz'
            injection_detail += f"; olcum: {meter['generated'][:19]}"
        else:
            if injection_status == '🟢': injection_status = '🟡'
            injection_detail += '; olcum zamani bilinmiyor'
    except (OSError, ValueError, AttributeError, TypeError, KeyError):
        injection_status, injection_detail = '🟡', 'henüz enjeksiyon ölçümü yok'
    rows.append(('Enjeksiyon', injection_status, injection_detail))

    runtime_rows = [row for row in rows if row[0] != 'Puanlama']
    overall = ('🔴 OTOMASYON ARIZASI — müdahale gerekli'
               if any(row[1] == '🔴' for row in runtime_rows)
               else '🟡 otomasyon çalışıyor; veri kalitesi veya kanıt incelemesi gerekli'
               if any(row[1] in ('🔴', '🟡') for row in rows)
               else '🟢 tüm izlenen bileşenler sağlıklı')
    body = [
        '---', 'title: Otomasyon Sağlığı', 'type: generated-health', '---', '',
        '# Otomasyon Sağlığı', '', overall, '',
        '| Bileşen | Durum | Kanıt |', '| --- | --- | --- |',
    ]
    body.extend(f'| {name} | {status} | {detail} |' for name, status, detail in rows)
    body += ['',
        f"Panel üretildi: {health['last_attempt']}", '',
        'Bu sayfa son bakım denemesinin kaydıdır. Son deneme 30 dakikadan eskiyse zamanlayıcıyı kontrol et; bilgisayar kapalıyken güncellenmez.', '',
        'Kontrol: `systemctl --user status ikinci-beyin-maintenance.timer`', '',
        'Hata ayrıntısı: `journalctl --user -u ikinci-beyin-maintenance.service -n 30 --no-pager`', '',
        '[[🔮 850-Companion/Operations|Kullanım ve kontrol]]', '',
    ]
    atomic_write(VAULT / '🎯 100-Command-Center/Automation-Health.md', '\n'.join(body))


LAST_SESSION_KEEP = 5
LAST_SESSION_ARCHIVE = "Last-Session-Arsiv.md"


def _split_sections(body: str) -> tuple[str, list[str]]:
    """Metni ilk `## ` basligindan oncesi ve `## ` bolumleri olarak ayir."""
    lines = body.splitlines(keepends=True)
    preface: list[str] = []
    sections: list[list[str]] = []
    for line in lines:
        if line.startswith("## "):
            sections.append([line])
        elif sections:
            sections[-1].append(line)
        else:
            preface.append(line)
    return "".join(preface), ["".join(section) for section in sections]


def trim_last_session(companion: Path, archive_dir: Path, keep: int = LAST_SESSION_KEEP) -> int:
    """Last-Session'da en yeni `keep` girdiyi birak, eskileri arsive tasi.

    Last-Session 2026-12-02'de 240 girdi / 258 KB'a ulasmisti; okuyan ajan
    neyin guncel oldugunu ayiklamak zorundaydi. Girdiler en yeni ustte
    yazilir. Arsiv en yeni ustte tutulur; ayni baslik iki kez tasinmaz.
    Dosya okuma ile yazma arasinda degistiyse (bir ajan yaziyor) dokunulmaz.
    Doner: tasinan girdi sayisi.
    """
    path = companion / "Last-Session.md"
    try:
        before = path.stat().st_mtime_ns
        text = path.read_text(encoding="utf-8")
    except OSError:
        return 0
    preface, sections = _split_sections(text)
    if len(sections) <= keep:
        return 0
    kept, moved = sections[:keep], sections[keep:]
    archive = archive_dir / LAST_SESSION_ARCHIVE
    if archive.is_file():
        arch_preface, arch_sections = _split_sections(archive.read_text(encoding="utf-8"))
    else:
        arch_preface = ("---\ntitle: \"Last Session Arşivi\"\ntype: archive\n"
                        "tags: [850-companion, archive]\n---\n\n# Last Session Arşivi\n\n"
                        "> Last-Session.md'den otomatik taşınan eski girdiler (en yeni üstte).\n\n")
        arch_sections = []
    seen = {section.splitlines()[0].strip() for section in arch_sections}
    fresh = [section for section in moved if section.splitlines()[0].strip() not in seen]
    def tidy(section: str) -> str:
        return section.rstrip("\n") + "\n\n"
    archive_dir.mkdir(parents=True, exist_ok=True)
    atomic_write(archive, arch_preface + "".join(tidy(x) for x in fresh + arch_sections).rstrip("\n") + "\n")
    try:
        if path.stat().st_mtime_ns != before:
            return 0
    except OSError:
        return 0
    atomic_write(path, preface + "".join(tidy(x) for x in kept).rstrip("\n") + "\n")
    return len(moved)


def maybe_auto_clean(
    vault: Path,
    state_dir: Path,
    max_age_seconds: int = 86400,
    dry_run: bool = False,
) -> bool:
    """Bakım koşusunda günde bir kez .state temizliğini (echo.run_clean) tetikle."""
    stamp = state_dir / "last-auto-clean"
    now = time.time()
    try:
        if stamp.is_file() and (now - stamp.stat().st_mtime) < max_age_seconds:
            return False
    except OSError:
        pass

    vault_str = str(vault)
    fallback_root = str(Path(__file__).resolve().parents[2])
    if (vault / "echo.py").is_file() and vault_str not in sys.path:
        sys.path.insert(0, vault_str)
    elif fallback_root not in sys.path:
        sys.path.insert(0, fallback_root)
    import echo

    with contextlib.redirect_stdout(io.StringIO()):
        echo.run_clean(dry_run=dry_run, vault_root=vault, state_dir=state_dir)

    if not dry_run:
        atomic_write(stamp, "")
    return True


def maintain() -> None:
    state = VAULT / ".claude/scripts/.state"
    state.mkdir(parents=True, exist_ok=True)
    with _portalock.open_exclusive(state / "maintenance.lock", mode="a+"):
            health_path = state / 'maintenance-health.json'
            try:
                health = json.loads(health_path.read_text(encoding="utf-8")) if health_path.exists() else {}
                if not isinstance(health, dict):
                    health = {}
            except (ValueError, OSError):
                health = {}
            health['last_attempt'] = dt.datetime.now().astimezone().isoformat(timespec='seconds')
            try:
                _maintain_locked()
            except Exception as error:
                health.update(status='failed', error=type(error).__name__)
                publish_health(state, health)
                raise
            health.update(status='ok', error=None, last_success=health['last_attempt'])
            try:
                # Yalniz tutarli yapilandirmada: VAULT'u degistirip COMPANION'u
                # gercek kasada birakan bir cagri gercek devri kirpmasin.
                if COMPANION.parent == VAULT:
                    trim_last_session(COMPANION, VAULT / "📦 900-Archive")
            except (OSError, ValueError):
                health['last_session_trim'] = 'failed'
            try:
                maybe_auto_clean(VAULT, state)
            except Exception:
                logging.error("Auto clean failed", exc_info=True)
            publish_health(state, health)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument('--health-only', action='store_true')
    parser.add_argument('--compact-revisions', action='store_true',
                        help='Memory-Records.json içindeki source_revisions geçmişini sıkıştır (varsayılan dry-run)')
    parser.add_argument('--apply', action='store_true',
                        help='--compact-revisions ile değişiklikleri .bak yedeği alarak uygula')
    args = parser.parse_args()
    if args.apply and not args.compact_revisions:
        parser.error('--apply yalnızca --compact-revisions ile birlikte kullanılabilir')
    if args.compact_revisions and args.health_only:
        parser.error('--compact-revisions ve --health-only birlikte kullanılamaz')
    if args.compact_revisions:
        try:
            if args.apply:
                state = VAULT / '.claude/scripts/.state'
                state.mkdir(parents=True, exist_ok=True)
                with _portalock.open_exclusive(state / 'maintenance.lock', mode='a+'):
                    report = compact_revisions(apply=True)
            else:
                report = compact_revisions(apply=False)
        except (OSError, ValueError) as error:
            print(f"compact-revisions error: {error}", file=sys.stderr)
            return 1
        if not args.quiet:
            mode_label = 'apply' if args.apply else 'dry-run'
            if report['affected_records'] == 0 and args.apply:
                print("compact-revisions (apply): değişiklik yok (0 kayıt, 0 revizyon, 0 bayt)")
            else:
                verb = 'sıkıştırıldı' if args.apply else 'kazanılacak'
                msg = (
                    f"compact-revisions ({mode_label}): {report['affected_records']} kayıt, "
                    f"{report['revisions_removed']} revizyon "
                    f"({report['revisions_before']} -> {report['revisions_after']}), "
                    f"{report['bytes_saved']} bayt "
                    f"({report['bytes_before']} -> {report['bytes_after']}) {verb}"
                )
                if report['backup_path']:
                    msg += f"; yedek: {report['backup_path']}"
                print(msg)
        return 0
    if args.health_only:
        state = VAULT / '.claude/scripts/.state'
        state.mkdir(parents=True, exist_ok=True)
        with _portalock.open_exclusive(state / 'maintenance.lock', mode='a+'):
            try:
                health = json.loads((state / 'maintenance-health.json').read_text())
                if not isinstance(health, dict) or health.get('status') not in ('ok','failed','unknown') or not isinstance(health.get('last_attempt'),str):
                    raise ValueError('invalid-health')
            except (OSError, ValueError):
                health = {'status':'unknown', 'last_attempt':dt.datetime.now().astimezone().isoformat()}
            publish_health(state, health)
        return 0
    maintain()
    if not args.quiet:
        print("memory maintenance: ok")
    return 0


def _scoped_atomic_write(path: Path, text: str) -> None:
    """Publish only this scoped output with a durable tempfile before replace."""
    if path.is_symlink():
        raise ValueError('unsafe-scoped-output')
    encoded = text.encode('utf-8')
    if path.read_bytes() == encoded:
        return
    mode = stat.S_IMODE(path.stat().st_mode)
    fd, name = tempfile.mkstemp(prefix='.' + path.name + '.', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as handle:
            os.fchmod(handle.fileno(), mode)
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, path)
    finally:
        try:
            os.unlink(name)
        except FileNotFoundError:
            pass


def record_digest(record: dict) -> str:
    """Canonical single-record CAS identity; unrelated registry edits are allowed."""
    return hashlib.sha256(json.dumps(record, sort_keys=True, ensure_ascii=False,
                                    separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def _is_single_line_text(value) -> bool:
    """True for a non-blank string that occupies exactly one rendered line."""
    return (isinstance(value, str) and bool(value.strip()) and '\n' not in value
            and '\r' not in value and len(value.splitlines()) == 1)


def _render_scoped_row(text, source, checked, path: Path) -> str:
    """Render exactly one task queue row with the production renderer."""
    if any(not isinstance(value, str) or not value or '\n' in value or '\r' in value
           for value in (text, source)):
        raise ValueError('invalid-projection-row')
    rendered = render_queue('Açık Görevler', 'tasks', [(text, source, checked)], path)
    rows = [line for line in rendered.splitlines() if line.startswith('- [')]
    if len(rows) != 1:
        raise ValueError('ambiguous-rendered-row')
    return rows[0]


def reopen_record_scoped(identity: str, *, expected_record_sha256: str,
                         actor: str, reason: str, review_evidence: dict,
                         vault: Path | None = None, expected_registry_sha256: str | None = None,
                         dry_run: bool = False) -> dict:
    """Reopen one attributed closure under CAS/maintenance lock; no regeneration."""
    if not isinstance(identity, str) or not re.fullmatch('[0-9a-f]{24}', identity):
        raise ValueError('record-id-must-be-24-hex')
    if not isinstance(expected_record_sha256, str) or not re.fullmatch('[0-9a-f]{64}', expected_record_sha256):
        raise ValueError('record-sha256-required')
    for value, maximum in ((actor, 120), (reason, 2000)):
        if not isinstance(value, str) or not value.strip() or len(value) > maximum or '\n' in value or '\r' in value:
            raise ValueError('actor-and-reason-must-be-bounded-single-lines')
    selected_vault = Path(vault) if vault is not None else VAULT
    if selected_vault.is_symlink():
        raise ValueError('unsafe-scoped-vault')
    selected_vault = selected_vault.resolve(strict=True)
    state = selected_vault / '.claude/scripts/.state'
    path = selected_vault / '🔮 850-Companion/Memory-Records.json'
    lock_path = state / 'maintenance.lock'
    for target in (path, lock_path):
        current = selected_vault
        for part in target.relative_to(selected_vault).parts:
            current /= part
            if current.is_symlink():
                raise ValueError('unsafe-scoped-record-path')
    if not state.is_dir():
        raise ValueError('existing-maintenance-state-required')
    with _portalock.open_exclusive(lock_path, mode='r+' if dry_run else 'a+'):
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > 8 * 1024 * 1024:
                raise ValueError('record-store-must-be-regular-and-bounded')
            raw = stream.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError('record-store-over-read-budget')
        if expected_registry_sha256 is not None and hashlib.sha256(raw).hexdigest() != expected_registry_sha256:
            raise ValueError('registry-cas-conflict')
        registry = json.loads(raw)
        if not isinstance(registry, dict) or registry.get('version') != 1 or not isinstance(registry.get('records'), dict):
            raise ValueError('invalid-record-store')
        record = registry['records'].get(identity)
        if not isinstance(record, dict) or record.get('id') != identity:
            raise ValueError('record-identity-not-found-or-mismatched')
        previous_sha = record_digest(record)
        if previous_sha != expected_record_sha256:
            raise ValueError('record-cas-conflict')
        if scoped_reopened(record) and record.get('checked') is False:
            history = record.get('closure_history', [])
            if (not isinstance(history, list) or not history or not isinstance(history[-1], dict)
                    or history[-1].get('actor') != actor.strip()
                    or history[-1].get('reason') != reason.strip()
                    or history[-1].get('review_evidence') != [review_evidence]):
                raise ValueError('reopening-replay-request-mismatch')
            return {'status': 'already-reopened', 'record_id': identity, 'record_sha256': previous_sha,
                    'registry_sha256': hashlib.sha256(raw).hexdigest(), 'requires_queue_projection': True,
                    'generated_notes_updated': False, 'claim_verified': False}
        if record.get('kind') != 'tasks' or record.get('checked') is not True or record.get('retired'):
            raise ValueError('active-closed-task-required')
        # Row renderability is validated before any mutation or serialization.
        row_text, row_source = record.get('text'), record.get('source')
        if not isinstance(row_text, str) or not row_text.strip():
            raise ValueError('record-text-required')
        if not _is_single_line_text(row_text):
            raise ValueError('record-text-must-be-single-line')
        if not isinstance(row_source, str) or not row_source.strip():
            raise ValueError('record-source-required')
        if not _is_single_line_text(row_source):
            raise ValueError('record-source-must-be-single-line')
        prior_display = record.get('display_text', row_text)
        if not _is_single_line_text(prior_display):
            raise ValueError('record-display-text-must-be-single-line')
        try:
            _render_scoped_row(prior_display, row_source, True, path.with_name('Action-Queue.md'))
            _render_scoped_row(row_text, row_source, False, path.with_name('Action-Queue.md'))
        except ValueError:
            raise ValueError('record-row-not-renderable') from None
        history = record.setdefault('closure_history', [])
        if not isinstance(history, list):
            raise ValueError('invalid-closure-history')
        from task_records import source_evidence
        evidence = source_evidence(selected_vault, [review_evidence])
        previous_fields = {key: record[key] for key in (
            'checked', 'pending_checked', 'status', 'acceptance_status', 'display_text',
            'closure_evidence', 'closure_reason', 'closure_claim_verified',
            'acceptance_claim_verified') if key in record}
        history.append({'at': dt.datetime.now(dt.timezone.utc).isoformat(), 'actor': actor.strip(),
                        'actor_identity_verified': False, 'reason': reason.strip(),
                        'review_evidence': evidence, 'previous_record_sha256': previous_sha,
                        'previous_fields': previous_fields, 'claim_verified': False,
                        'action': 'reopen-unverified-acceptance'})
        record.update(checked=False, pending_checked=False, status='reopened', acceptance_status='unverified',
                      display_text=record['text'], acceptance_claim_verified=False)
        serialized = json.dumps(registry, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
        if not dry_run:
            _scoped_atomic_write(path, serialized)
        return {'status': 'dry-run' if dry_run else 'reopened', 'record_id': identity, 'acceptance_status': 'unverified',
                'previous_record_sha256': previous_sha, 'record_sha256': record_digest(record),
                'previous_registry_sha256': hashlib.sha256(raw).hexdigest(),
                'registry_sha256': hashlib.sha256(serialized.encode()).hexdigest(),
                'generated_notes_updated': False, 'requires_queue_projection': True,
                'claim_verified': False, 'actor_identity_verified': False}


def publish_scoped_queue(selected_record_sha256: dict, *, expected_queue_sha256: str,
                         vault: Path | None = None, dry_run: bool = False,
                         expected_prior_rows: dict | None = None) -> dict:
    """CAS-splice selected reopened rows; preserve all other queue bytes."""
    if (not isinstance(selected_record_sha256, dict) or not 1 <= len(selected_record_sha256) <= 16
            or any(not isinstance(identity, str) or not re.fullmatch('[0-9a-f]{24}', identity)
                   or not isinstance(sha, str) or not re.fullmatch('[0-9a-f]{64}', sha)
                   for identity, sha in selected_record_sha256.items())
            or not isinstance(expected_queue_sha256, str)
            or not re.fullmatch('[0-9a-f]{64}', expected_queue_sha256)):
        raise ValueError('invalid-projection-cas')
    if expected_prior_rows is not None:
        if (not isinstance(expected_prior_rows, dict)
                or set(expected_prior_rows) != set(selected_record_sha256)
                or any(not isinstance(value, str) or not value
                       or len(value.encode('utf-8')) > 16384
                       or len(value.splitlines()) != 1 or '\r' in value or '\n' in value
                       for value in expected_prior_rows.values())):
            raise ValueError('invalid-projection-prior-rows')
    root = Path(vault) if vault is not None else VAULT
    if root.is_symlink():
        raise ValueError('unsafe-scoped-vault')
    root = root.resolve(strict=True)
    store = root / '🔮 850-Companion/Memory-Records.json'
    queue = store.with_name('Action-Queue.md')
    lock_path = root / '.claude/scripts/.state/maintenance.lock'
    for target in (store, queue, lock_path):
        current = root
        for part in target.relative_to(root).parts:
            current /= part
            if current.is_symlink():
                raise ValueError('unsafe-scoped-record-path')
    def read_bounded(path):
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
        with os.fdopen(fd, 'rb') as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > 8 * 1024 * 1024:
                raise ValueError('projection-input-must-be-regular-and-bounded')
            raw = handle.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError('projection-input-over-read-budget')
        return raw
    with _portalock.open_exclusive(lock_path, mode='r+' if dry_run else 'a+'):
        registry_raw = read_bounded(store)
        registry = json.loads(registry_raw)
        if not isinstance(registry, dict) or registry.get('version') != 1 or not isinstance(registry.get('records'), dict):
            raise ValueError('invalid-record-store')
        original = read_bounded(queue)
        if hashlib.sha256(original).hexdigest() != expected_queue_sha256:
            raise ValueError('queue-cas-conflict')
        lines = original.decode('utf-8').splitlines(keepends=True)
        replacements = {}
        def row(text, source, checked):
            if any(not isinstance(value, str) or not value or '\n' in value or '\r' in value
                   for value in (text, source)):
                raise ValueError('invalid-projection-row')
            rendered = render_queue('Açık Görevler', 'tasks', [(text, source, checked)], queue)
            rows = [line for line in rendered.splitlines() if line.startswith('- [')]
            if len(rows) != 1:
                raise ValueError('ambiguous-rendered-row')
            return rows[0]
        for identity, expected in selected_record_sha256.items():
            record = registry['records'].get(identity)
            if not isinstance(record, dict) or record.get('id') != identity or record_digest(record) != expected:
                raise ValueError('projection-record-cas-conflict')
            if record.get('kind') != 'tasks' or not scoped_reopened(record) or record.get('checked') is not False or record.get('retired'):
                raise ValueError('projection-requires-active-reopened-task')
            history = record.get('closure_history')
            if (not isinstance(history, list) or not history or not isinstance(history[-1], dict)
                    or history[-1].get('action') != 'reopen-unverified-acceptance'):
                raise ValueError('projection-reopening-history-required')
            previous = history[-1].get('previous_fields')
            if not isinstance(previous, dict):
                raise ValueError('projection-previous-fields-invalid')
            if not isinstance(previous.get('checked'), bool):
                raise ValueError('projection-previous-checked-invalid')
            if not isinstance(record.get('text'), str) or not isinstance(record.get('source'), str):
                raise ValueError('projection-record-text-source-invalid')
            if any(field in container and not isinstance(container[field], str)
                   for container in (previous, record) for field in ('display_text',)):
                raise ValueError('projection-display-text-invalid')
            old = row(previous.get('display_text', record['text']), record['source'], previous['checked'])
            new = row(record.get('display_text', record['text']), record['source'], False)
            if expected_prior_rows is not None:
                reviewed = expected_prior_rows[identity]
                parsed = re.fullmatch(r'- \[([xX ])\] (.+) — kaynak: `daily/([^`]+)`', reviewed)
                if (not parsed or parsed.group(3) != record['source']
                        or (parsed.group(1).casefold() == 'x') != previous['checked']):
                    raise ValueError('projection-prior-row-scope-mismatch')
                text = parsed.group(2)
                struck = re.match(r'^~~(.+?)~~', text)
                annotated = re.match(r'^(.*?)\s*→\s*(?:kapandı|kapandi)\b.*$', text)
                original_text = (struck.group(1) if struck else
                                 annotated.group(1) if annotated and annotated.group(1).strip() else text)
                if not key(original_text) or key(original_text) != key(record['text']):
                    raise ValueError('projection-prior-row-task-mismatch')
                old = reviewed
            matches = [index for index, line in enumerate(lines) if line.rstrip('\r\n') in (old, new)]
            if len(matches) != 1 or matches[0] in replacements:
                raise ValueError('projection-row-missing-or-ambiguous')
            index = matches[0]
            ending = lines[index][len(lines[index].rstrip('\r\n')):]
            replacements[index] = new + ending
        for index, replacement in replacements.items():
            lines[index] = replacement
        projected = ''.join(lines)
        if not dry_run:
            _scoped_atomic_write(queue, projected)
        return {'status': 'dry-run' if dry_run else 'projected', 'record_ids': list(selected_record_sha256),
                'previous_queue_sha256': expected_queue_sha256,
                'queue_sha256': hashlib.sha256(projected.encode()).hexdigest(),
                'registry_sha256': hashlib.sha256(registry_raw).hexdigest(),
                'registry_updated': False, 'other_queue_bytes_preserved': True,
                'claim_verified': False}


def edit_record(identity, text=None, checked=None, superseded_by=None, reason=None, closure_evidence=None):
    if text is not None and (not text.strip() or '\n' in text or '\r' in text):
        raise ValueError('text-must-be-one-nonempty-line')
    state = VAULT / '.claude/scripts/.state'
    state.mkdir(parents=True, exist_ok=True)
    with _portalock.open_exclusive(state / 'maintenance.lock', mode='a+'):
            path = COMPANION / 'Memory-Records.json'
            registry = load_registry_with_archive(path)
            record = registry['records'][identity]
            if superseded_by is not None:
                target = registry['records'][superseded_by]
                if (superseded_by == identity or record.get('kind') != 'tasks'
                        or target.get('kind') != 'tasks' or target.get('retired')
                        or not reason or not reason.strip()):
                    raise ValueError('invalid-superseding-record-or-reason')
            if checked is True and not record.get('checked'):
                if not isinstance(closure_evidence, dict) or not reason or not reason.strip():
                    raise ValueError('closure-requires-source-evidence-and-reason')
                from task_records import source_evidence
                verified = source_evidence(VAULT, [closure_evidence])
                record['closure_evidence'] = verified
                record['closure_reason'] = reason.strip()
                record['closure_claim_verified'] = False
                if scoped_reopened(record):
                    record['status'] = 'closed'
            history = record.setdefault('edits', [])
            history.append({'at': dt.datetime.now().astimezone().isoformat(),
                            'previous_text': record.get('display_text', record['text']),
                            'previous_checked': record['checked'],
                            'previous_retired': record.get('retired', False),
                            'previous_superseded_by': record.get('superseded_by'),
                            'reason': reason})
            if text is not None:
                record['display_text'] = text.strip()
            if checked is not None:
                record['pending_checked'] = checked
            if superseded_by is not None:
                record.update(retired=True, superseded_by=superseded_by,
                              retired_reason=reason.strip(),
                              retired_on=dt.date.today().isoformat())
            write_registry_split(path, registry)
            _maintain_locked()


if __name__ == "__main__":
    raise SystemExit(main())
