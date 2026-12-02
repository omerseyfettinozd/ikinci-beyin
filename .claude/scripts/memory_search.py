#!/usr/bin/env python3
"""Local SQLite FTS5 search with incremental refresh and agent JSON support.

Explicit vault folders only; no symlink traversal.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import unicodedata
from pathlib import Path

VAULT = Path(__file__).resolve().parents[2]

# Directories to exclude from vault scanning
_SKIP_ROOTS = frozenset({
    '.git', '.obsidian', '.claude', '.state', '__pycache__',
    'node_modules', '.venv', 'venv',
})

# Arsiv bir mezarlik alanidir: canli dokuman degildir, aramaya girmez.
ARCHIVE_MARKER = '900-Archive'

# Ham, guvenilmeyen ve git disi kisisel girdiler (Yakala kartlari, veri-cek
# beyanlari) aramaya girmez; yalniz islenmis ozetleri notlarda aranir.
PRIVATE_RAW_DIRS = frozenset({'Yakala', 'Veri-Cek'})

def _discover_roots(vault: Path) -> tuple[str, ...]:
    """Dynamically discover top-level vault directories for indexing.

    Includes both emoji-prefixed and plain directories while excluding
    symlinks, hidden directories, and known system directories.
    """
    roots = []
    try:
        for entry in sorted(vault.iterdir()):
            if not entry.is_dir() or entry.is_symlink():
                continue
            name = entry.name
            if name.startswith('.') or name in _SKIP_ROOTS:
                continue
            roots.append(name)
    except OSError:
        pass
    # Fallback to known directories if discovery fails
    if not roots:
        return (
            'daily',
            'knowledge',
            '🔮 850-Companion',
            '🧠 500-Knowledge',
            '🎯 100-Command-Center',
            '📥 000-Inbox',
            '300-Projects',
            '🏰 300-Projects',
        )
    return tuple(roots)

ROOTS = _discover_roots(VAULT)


def normalize(text: str) -> str:
    """Accent-insensitive, Turkish-aware normalization for search.

    Handles Turkish I/ı and İ/i before casefold so that locale-independent
    Python casefold() produces the correct lowercase mapping.
    """
    if not text:
        return ""
    # Turkish-specific mappings before casefold
    text = text.replace('İ', 'i').replace('I', 'ı')
    text = text.casefold()
    # After casefold, ı is still ı — normalize to ASCII 'i'
    text = text.replace('ı', 'i')
    # NFKD decomposes accented characters, then we strip combining marks
    text = unicodedata.normalize('NFKD', text)
    return ''.join(c for c in text if not unicodedata.combining(c))


def init_db(connection: sqlite3.Connection) -> None:
    connection.execute(
        'CREATE VIRTUAL TABLE IF NOT EXISTS notes_v2 USING fts5(path UNINDEXED, body UNINDEXED, terms, tokenize="unicode61")'
    )
    connection.execute(
        'CREATE TABLE IF NOT EXISTS notes_meta (path TEXT PRIMARY KEY, mtime REAL, note_date TEXT)'
    )
    # Onceki surumun tablosunda `note_date` yok. `CREATE TABLE IF NOT EXISTS`
    # mevcut tabloyu degistirmedigi icin sutun elle eklenir; yoksa `--since`
    # filtresi sessizce hicbir sey dondurmuyor.
    columns = {row[1] for row in connection.execute('PRAGMA table_info(notes_meta)')}
    if 'note_date' not in columns:
        connection.execute('ALTER TABLE notes_meta ADD COLUMN note_date TEXT')
    if 'content_hash' not in columns:
        connection.execute('ALTER TABLE notes_meta ADD COLUMN content_hash TEXT')


FRONT_DATE_RE = re.compile(
    r'^(?:modified|updated|created)\s*:\s*["\']?(\d{4}-\d{2}-\d{2})', re.M)


def _extract_note_date(body: str) -> str | None:
    """Notun gercek tarihi: frontmatter, yoksa None.

    `mtime` guvenilmez: gece yedegi ve kuru-restore tum dosyalarin
    `mtime`'ina dokunur, boylece "su tarihten sonra yazildi" sorusu
    `mtime` ile yanlis cevaplanir. Oncelik frontmatter'da
    `modified`/`updated`/`created`. Tarihi olmayan not `--since` filtresine
    girmez; tarih uydurmak, tarihi olmadigini gizlemekten kotudur.
    """
    text = body.lstrip('﻿ \t\r\n')
    if not text.startswith('---'):
        return None
    match = re.match(r'^---\s*\n(.*?)\n---\s*\n?', text, re.DOTALL)
    if not match:
        return None
    found = FRONT_DATE_RE.search(match.group(1))
    return found.group(1) if found else None


def _extract_alias_tag_text(body: str) -> str:
    """Frontmatter aliases/tags alanlarini terms icin duz metne cevirir.

    Tek satir koseli liste, virgul ayraci ve cok satirli tireli liste
    bicimlerini okur. yaml kutuphanesi kullanmaz. Destek disi birakilan
    durum yoktur; bos veya bozuk frontmatter bos string doner.
    """
    text = body.lstrip('﻿ \t\r\n')
    if not text.startswith('---'):
        return ''
    match = re.match(r'^---\s*\n(.*?)\n---\s*\n?', text, re.DOTALL)
    if not match:
        return ''
    front = match.group(1)
    aliases: list[str] = []
    tags: list[str] = []
    current: list[str] | None = None
    for raw_line in front.splitlines():
        line = raw_line.strip()
        key_match = re.match(r'^(aliases|alias|tags|tag)\s*:\s*(.*?)\s*$', line)
        if key_match:
            key, value = key_match.group(1), key_match.group(2)
            current = aliases if key in ('aliases', 'alias') else tags
            if value:
                current.extend(_split_front_values(value))
            continue
        dash_match = re.match(r'^-\s+(.*?)\s*$', line)
        if dash_match and current is not None:
            current.extend(_split_front_values(dash_match.group(1)))
            continue
        if line and not line.startswith('#'):
            current = None
    extra = ' '.join(aliases)
    tag_text = ' '.join(tags)
    if tag_text:
        extra = (extra + ' ' + tag_text + ' ' + tag_text).strip()
    return extra.strip()


def _split_front_values(value: str) -> list[str]:
    value = value.strip()
    if value.startswith('[') and value.endswith(']'):
        value = value[1:-1]
    parts = re.split(r'[,\n]+', value)
    cleaned = []
    for part in parts:
        item = part.strip().lstrip('- ').strip().strip('"').strip("'").lstrip('#').strip()
        if item and item != '-':
            cleaned.append(item)
    return cleaned


def refresh(connection: sqlite3.Connection, vault: Path, force: bool = False,
            include_archive: bool = False) -> None:
    init_db(connection)
    with connection:
        if force:
            connection.execute('DELETE FROM notes_v2')
            connection.execute('DELETE FROM notes_meta')

        existing_meta = dict(connection.execute('SELECT path, content_hash FROM notes_meta').fetchall())
        current_paths = set()

        # Arsiv canli dokuman degildir. `score.py` link hedefi olarak saymiyor
        # (2026-09-26), burada da indekslenmemeli: kalsitirilmis bir kavrama
        # yapilan arama, olmayan bir cevabi canli gibi gostermeye devam ederdi.
        #
        # Iki guard: kok kontrolu alt dizini hic yurumemesi icin kisa devre
        # (performans), goreli kontrol ise ic ice arsiv icin. Tek basina yeterli
        # olan goreli kontroldur; ayrica bir temizleme sorgusu calistirmaya
        # gerek yoktur, cunku atlanan dosya `current_paths`e girmez ve mevcut
        # "silinen dosya" temizligi onu zaten dusurur.
        roots = _discover_roots(vault)
        for name in roots:
            base = vault / name
            if base.is_symlink():
                continue
            if not include_archive and ARCHIVE_MARKER in name:
                continue
            for folder, directories, names in os.walk(base, followlinks=False):
                directories[:] = [d for d in directories if not d.startswith('.') and d not in PRIVATE_RAW_DIRS
                                  and not (Path(folder) / d).is_symlink()]
                for filename in sorted(names):
                    path = Path(folder) / filename
                    if filename.startswith('.') or path.suffix != '.md' or path.is_symlink():
                        continue
                    relative = str(path.relative_to(vault))
                    if not include_archive and ARCHIVE_MARKER in relative:
                        continue
                    try:
                        stat = path.stat()
                        if stat.st_size > 2_000_000:
                            continue
                        data = path.read_bytes()
                        if len(data) > 2_000_000:
                            continue
                    except FileNotFoundError:
                        # Concurrent deletion must retire the cached document.
                        continue
                    current_paths.add(relative)
                    digest = hashlib.sha256(data).hexdigest()
                    # Read bytes every time: timestamps can be preserved by restore/edit.
                    # Only normalization and FTS writes are incremental.
                    if existing_meta.get(relative) != digest:
                        body = data.decode('utf-8', errors='replace').replace('\r\n', '\n').replace('\r', '\n')
                        extra = _extract_alias_tag_text(body)
                        terms = normalize(relative + '\n' + extra + '\n' + body) if extra else normalize(relative + '\n' + body)
                        connection.execute('DELETE FROM notes_v2 WHERE path = ?', (relative,))
                        connection.execute('INSERT INTO notes_v2 VALUES (?, ?, ?)', (relative, body, terms))
                        connection.execute(
                            'INSERT OR REPLACE INTO notes_meta (path, mtime, note_date, content_hash) VALUES (?, ?, ?, ?)',
                            (relative, stat.st_mtime, _extract_note_date(body), digest),
                        )

        # Remove deleted files
        for stale in set(existing_meta.keys()) - current_paths:
            connection.execute('DELETE FROM notes_v2 WHERE path = ?', (stale,))
            connection.execute('DELETE FROM notes_meta WHERE path = ?', (stale,))


SENTENCE_STOP_WORDS = frozenset(('a an the and or of in on to for from with '
    'is are was were be been how what which when where why does do did can '
    'could would should this that these those i we you it '
    'bir ve veya ile icin bu su o da de mi mu ne neyi nasil hangi nerede '
    'neden nedir hakkinda').split())


from literal_terms import term_root
from literal_terms import literal_words as _literal_words


def literal_words(text: str) -> set[str]:
    return _literal_words(text, normalize)


def query_terms(query: str, sentence: bool = False) -> list[str]:
    tokens = re.findall(r'\w+', normalize(query))
    words = list(dict.fromkeys(tokens))
    # Single/two-token lookups keep their existing exact AND semantics.
    if sentence and len(tokens) >= 3:
        words = [word for word in words if word not in SENTENCE_STOP_WORDS]
        words = list(dict.fromkeys([*words, *(term_root(word) for word in words)]))
    return words


def search(connection: sqlite3.Connection, query: str, limit: int = 8,
           note_type: str | None = None, since: str | None = None,
           path_glob: str | None = None, full_body: bool = False,
           sentence: bool = False) -> list[tuple[str, str]]:
    """FTS5 aramasi; kapsam ve tarih filtreleri SQL icinde uygulanir.

    Default queries require every literal token (AND). The explicit sentence
    option, used by scoped agent retrieval, removes common Turkish/English
    function words from queries of at least three tokens and uses exact-token
    OR with BM25 ordering and conservative literal Turkish suffix variants.
    It does not expand synonyms or infer intent.
    One/two-token queries keep exact AND behavior. No content terms means no
    results; a function-word-only question must not select arbitrary notes.

    Filtreler AND ile birlesir. `--type` duz on ek, `--path` glob kalibidir
    (`300-Projects/*VFS*`); ikisi ayri kavramlar, biri digerinin adidir.
    `--since` frontmatter tarihini kullanir, `mtime` degil: gece yedegi ve
    kuru-restore butun dosyalarin `mtime`'ina dokundugu icin `mtime` "su
    tarihten sonra yazildi" sorusunu yanlis cevaplar.

    **Filtreler SQL'de, sonra degil.** Once bunlar Python'da eleniyordu ve
    SQL `LIMIT` süzgec oncesi satirlara uygulaniyordu; `--limit 1` ile
    `--since` birlikte kullanildiginda en ust 3 satiri filtre eleyip **0 sonuc**
    donerken ayni arama `--limit 2` ile 1 sonuc donuyordu. Pencere cogunun
    etkilesimi olmadigi icin sonuc sayisini degistiriyordu; bu bir arama
    araci icin kabul edilemez. Artik `notes_meta` ile JOIN edilip `LIMIT`
    dogrudan dogru satir sayisina uygulanir.

    Tarihi olmayan not `--since` filtresine **girmez** (`note_date IS NULL`
    karsilastirmayi gecmez). Tarih uydurmak, tarihin yokligini gizlemekten
    kotudur; filtre bu notlari dusurur ve cikan sonuc "bu tarihten sonra
    degistirilmis" anlamina gelir.
    """
    words = query_terms(query, sentence)
    if not words:
        return []
    operator = ' OR ' if sentence and len(re.findall(r'\w+', query)) >= 3 else ' AND '
    expression = operator.join('"' + word.replace('"', '""') + '"' for word in words)
    where = ['n.notes_v2 MATCH ?']
    params: list[str] = [expression]
    if note_type:
        where.append("LOWER(n.path) LIKE ?")
        params.append(note_type.casefold().replace('%', r'\%') + '%')
    if path_glob:
        # GLOB ile fnmatch ayni sinif işaretçileri kullanır (`*`, `?`, `[...]`),
        # yani kalıp çevrilmeden kullanılabilir. LOWER ile ASCII'de büyük/küçük
        # harf eşleşmesi yapılır; Türkçe İ/ı katlanmaz, yol adlarında bu sorun
        # yaratmaz çünkü büyük/küçük farkı taşıyan segmentler ASCII'dir.
        where.append('LOWER(n.path) GLOB ?')
        params.append(path_glob.casefold())
    if since:
        where.append('m.note_date >= ?')
        params.append(since)
    sql = ('SELECT n.path, n.body FROM notes_v2 n '
           'LEFT JOIN notes_meta m ON m.path = n.path WHERE '
           + ' AND '.join(where) + ' ORDER BY n.rank, n.path LIMIT ?')
    params.append(max(1, limit))
    rows = connection.execute(sql, params).fetchall()

    if full_body:
        return rows
    return [(path, excerpt(body, query)) for path, body in rows]


def excerpt_details(body: str, query: str, sentence: bool = False, include_candidates: bool = False) -> dict:
    """Legacy excerpt text plus the selected passage's original source offset.

    Rank once; carrying provenance avoids rediscovering repeated paragraphs by
    substring search and avoids a second full paragraph normalization pass.
    """
    words = query_terms(query, sentence)
    candidates = []
    def response(text, offset):
        result = {'text': text, 'offset': offset}
        if include_candidates:
            result['paragraph_candidates'] = candidates
        return result
    lines = body.splitlines()
    starts = []; position = 0
    for raw in body.splitlines(keepends=True):
        starts.append(position); position += len(raw)
    def source_offset(start_line, normalized_position=0):
        for index in range(start_line, len(lines)):
            if normalized_position <= len(lines[index]):
                return starts[index] + normalized_position
            normalized_position -= len(lines[index]) + 1
        return len(body)
    if sentence and len(re.findall(r'\w+', query)) >= 3 and words:
        # Rank actual paragraphs in their Markdown section context. A matching
        # title/heading alone is not an answer passage; metadata is excluded.
        begin = 0
        if lines and lines[0].strip() == '---':
            closing = next((i for i in range(1,len(lines)) if lines[i].strip() == '---'),None)
            if closing is not None:begin = closing+1
        headings, blocks, paragraph = {}, [], []
        heading_offsets = {}
        context = set()
        fenced = False
        paragraph_start = begin
        def flush():
            if paragraph:
                text='\n'.join(paragraph)
                terms=literal_words(text)
                blocks.append((text,terms,set(context),paragraph_start,tuple(sorted(heading_offsets.items()))))
                paragraph.clear()
        for line_index, line in enumerate(lines[begin:], begin):
            fence=line.lstrip().startswith(('```','~~~'))
            heading=re.match(r'^ {0,3}(#{1,6})\s+(.+)$',line) if not fenced else None
            if heading:
                flush()
                level=len(heading.group(1))
                headings={depth:title for depth,title in headings.items() if depth<level}
                headings[level]=heading.group(2)
                heading_offsets = {depth:offset for depth,offset in heading_offsets.items() if depth<level}
                heading_offsets[level] = starts[line_index]
            elif not line.strip() and not fenced:
                flush()
            else:
                if not paragraph:
                    paragraph_start = line_index
                    context=literal_words(' '.join(headings.values()))
                paragraph.append(line)
            if fence:fenced=not fenced
        flush()
        wanted={term_root(word) for word in words}
        if not blocks:return response('', None)
        if include_candidates:
            candidates = [{'start_offset': source_offset(block[3]), 'end_offset': source_offset(block[3],len(block[0])),
                           'section': block[4], 'body_terms': sorted(wanted & block[1]),
                           'heading_terms': sorted(wanted & block[2]),
                           'paragraph_sha256': hashlib.sha256(block[0].encode()).hexdigest()} for block in blocks]
        index=max(range(len(blocks)),key=lambda i:(
            wanted <= blocks[i][1],
            len(wanted & (blocks[i][1]|blocks[i][2])),
            len(wanted & blocks[i][2]),len(wanted & blocks[i][1]),-i))
        window=blocks[index][0]
        if len(window)>600:
            hit=next((m.start() for m in re.finditer(r'\w+',window)
                      if term_root(normalize(m.group())) in wanted),0)
            start=max(0,hit-120)
            # Do not start mid-word; advance to the next word boundary.
            if start > 0 and start < len(window) and window[start-1].isalnum() and window[start].isalnum():
                space=window.find(' ',start,min(hit,start+60))
                if space != -1:
                    start=space+1
            raw=window[start:start+600]
            anchor=max(0,hit-start)
            try:
                import _sentence as _sentence_rule
                cut=_sentence_rule.sentence_cut(raw,600) if 600 >= _sentence_rule.MIN_SENTENCE_CHARS else -1
            except Exception:
                cut=-1
            if cut is not None and cut > anchor:
                raw=raw[:cut]
            else:
                space=raw.rfind(' ',max(anchor+1,1),601)
                if space is not None and space > anchor:
                    raw=raw[:space]
            return response(raw, source_offset(blocks[index][3], start))
        return response(window, source_offset(blocks[index][3]))
    token_count = len(re.findall(r'\w+', query))
    if sentence and include_candidates and words and 1 <= token_count < 3:
        # A4: short queries keep exact AND/BM25 behavior and legacy primary
        # excerpt; only paragraph candidates are added so the second-window
        # selector in evidence_window.windows() can run. Ranking thresholds
        # (hybrid_query 3-token gate, AND vs OR) are unchanged.
        try:
            content_words = [w for w in words if w not in SENTENCE_STOP_WORDS]
            wanted_short = {term_root(word) for word in content_words}
            if wanted_short:
                begin_short = 0
                if lines and lines[0].strip() == '---':
                    closing_short = next((i for i in range(1, len(lines)) if lines[i].strip() == '---'), None)
                    if closing_short is not None:
                        begin_short = closing_short + 1
                headings_short, blocks_short, paragraph_short = {}, [], []
                heading_offsets_short = {}
                context_short = set()
                fenced_short = False
                paragraph_start_short = begin_short

                def flush_short():
                    if paragraph_short:
                        text_short = '\n'.join(paragraph_short)
                        terms_short = literal_words(text_short)
                        blocks_short.append((text_short, terms_short, set(context_short),
                                             paragraph_start_short, tuple(sorted(heading_offsets_short.items()))))
                        paragraph_short.clear()

                for line_index_short, line_short in enumerate(lines[begin_short:], begin_short):
                    fence_short = line_short.lstrip().startswith(('```', '~~~'))
                    heading_short = re.match(r'^ {0,3}(#{1,6})\s+(.+)$', line_short) if not fenced_short else None
                    if heading_short:
                        flush_short()
                        level_short = len(heading_short.group(1))
                        headings_short = {depth: title for depth, title in headings_short.items() if depth < level_short}
                        headings_short[level_short] = heading_short.group(2)
                        heading_offsets_short = {depth: offset for depth, offset in heading_offsets_short.items() if depth < level_short}
                        heading_offsets_short[level_short] = starts[line_index_short]
                    elif not line_short.strip() and not fenced_short:
                        flush_short()
                    else:
                        if not paragraph_short:
                            paragraph_start_short = line_index_short
                            context_short = literal_words(' '.join(headings_short.values()))
                        paragraph_short.append(line_short)
                    if fence_short:
                        fenced_short = not fenced_short
                flush_short()
                if blocks_short:
                    candidates = [{'start_offset': source_offset(block[3]),
                                   'end_offset': source_offset(block[3], len(block[0])),
                                   'section': block[4],
                                   'body_terms': sorted(wanted_short & block[1]),
                                   'heading_terms': sorted(wanted_short & block[2]),
                                   'paragraph_sha256': hashlib.sha256(block[0].encode()).hexdigest()}
                                  for block in blocks_short]
        except Exception:
            candidates = []
    match = next((i for i, line in enumerate(lines) if any(word in normalize(line) for word in words)), 0)
    start = max(0, match - 1)
    return response('\n'.join(lines[start:match + 3])[:600], source_offset(start) if lines else None)


def excerpt(body: str, query: str, sentence: bool = False) -> str:
    return excerpt_details(body, query, sentence)['text']


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('query', nargs='?', default='')
    parser.add_argument('--limit', type=int, default=8, help='Result limit')
    parser.add_argument('--type', dest='note_type', help='Filter by folder/type prefix')
    parser.add_argument('--json', action='store_true', help='Output in JSON format')
    parser.add_argument('--force-refresh', action='store_true', help='Force full reindex')
    parser.add_argument('--include-archive', action='store_true',
                        help='Arşivlenmiş (900-Archive) notları da indeksle ve ara')
    parser.add_argument('--since', metavar='YYYY-MM-DD',
                        help='Yalnız frontmatter tarihi bu tarihten eski olmayan notlar '
                             '(modified/updated/created). Tarihi olmayan notlar girmez.')
    parser.add_argument('--path', dest='path_glob', metavar='GLOB',
                        help='Yol glob kalıbı, ör. "300-Projects/*VFS*". '
                             '--type düz önek, --path glob içindir.')
    args = parser.parse_args()

    if args.since and not re.fullmatch(r'\d{4}-\d{2}-\d{2}', args.since):
        parser.error(f"--since tarih bekler (YYYY-MM-DD), alınan: {args.since!r}")

    state = VAULT / '.claude/scripts/.state'
    state.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(state / 'search.sqlite', timeout=30) as connection:
        connection.execute('PRAGMA journal_mode=WAL')
        refresh(connection, VAULT, force=args.force_refresh,
                include_archive=args.include_archive)
        results = search(connection, args.query, limit=args.limit,
                        note_type=args.note_type, since=args.since,
                        path_glob=args.path_glob)

        if args.json:
            json_results = [
                {
                    'path': path,
                    'uri': f'file://{VAULT}/{path}',
                    'excerpt': excerpt.strip(),
                }
                for path, excerpt in results
            ]
            print(json.dumps(json_results, ensure_ascii=False, indent=2))
        else:
            for path, excerpt in results:
                print(f'{path}\n  {excerpt}\n')


if __name__ == '__main__':
    main()
