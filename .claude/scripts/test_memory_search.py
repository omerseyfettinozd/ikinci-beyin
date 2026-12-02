import sqlite3
import tempfile
import unittest
from pathlib import Path
import memory_search as search


class SearchTests(unittest.TestCase):
    def test_default_cli_search_keeps_all_literal_words(self):
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            root = Path(folder)
            (root/'daily').mkdir()
            (root/'daily/note.md').write_text('camera transport WebRTC')
            search.refresh(db, root)
            query = 'Which transport does the camera use?'
            self.assertEqual(search.search(db, query), [])
            self.assertEqual(len(search.search(db, query, sentence=True)), 1)

    def test_sentence_excerpt_shows_distinct_terms_and_not_frontmatter_noise(self):
        body = '---\ntags: [camera]\n---\n' + '\n'.join(['camera status'] * 12)
        body += '\nCamera transport latency budget is 80ms.\n'
        excerpt = search.excerpt(body, 'What is the camera transport latency budget?', sentence=True)
        self.assertIn('80ms', excerpt)
        self.assertLessEqual(len(excerpt), 600)

    def test_sentence_matching_title_yields_body_facts_not_title_only(self):
        body = '---\ntitle: camera transport latency budget\n---\n\n# Camera transport latency budget\n\n## Result\n\nCamera transport uses WebRTC; latency budget is 80ms.\n'
        excerpt=search.excerpt(body,'What is the camera transport latency budget?',sentence=True)
        self.assertIn('WebRTC',excerpt);self.assertIn('80ms',excerpt)
        self.assertNotIn('title:',excerpt);self.assertLessEqual(len(excerpt),600)

    def test_sentence_section_heading_selects_evidence_paragraph(self):
        body='# Feature A04\n\n## Result\n\nA04 was completed locally.\n\n## Evidence\n\n531 headless tests passed; GUI acceptance remains open.\n'
        excerpt=search.excerpt(body,'What evidence supports A04 completion?',sentence=True)
        self.assertIn('531',excerpt);self.assertIn('GUI acceptance remains open',excerpt)

    def test_sentence_heading_only_note_has_no_answer_passage(self):
        self.assertEqual(search.excerpt('---\ntitle: camera budget\n---\n# Camera budget\n','What is the camera budget?',sentence=True),'')

    def test_long_line_excerpt_uses_original_unicode_offsets(self):
        body = 'ß' * 700 + ' Camera transport latency is 80ms. ' + 'x' * 900
        excerpt = search.excerpt(body, 'What is the camera transport latency?', sentence=True)
        self.assertIn('80ms', excerpt)
        self.assertLessEqual(len(excerpt), 600)

    def test_sentence_details_keeps_selected_duplicate_offset_and_crlf(self):
        for separator in ('\n', '\r\n'):
            body=separator.join(['---','title: capture policy','---','# General','','capture policy','','First rule.','','# Capture policy permission','','capture policy','','Permission first.',''])
            details=search.excerpt_details(body,'capture policy permission',sentence=True)
            self.assertEqual(details['text'],'capture policy')
            self.assertEqual(body[details['offset']:details['offset']+len(details['text'])],details['text'])
            self.assertGreater(details['offset'],body.index('# Capture policy permission'))

    def test_details_unicode_multiline_clipping_uses_source_offset(self):
        for separator in ('\n','\r\n'):
            body='# Budget'+separator+separator+'ß'*700+separator+'camera transport latency is 80ms. '+'x'*900
            details=search.excerpt_details(body,'What is the camera transport latency?',sentence=True)
            self.assertIn('80ms',details['text'])
            self.assertLessEqual(len(details['text']),600)
            # The character selected by the clipped excerpt remains the source
            # character even when preceding Unicode casefold or CRLF expands.
            self.assertEqual(body[details['offset']],details['text'][0])

    def test_details_short_and_empty_queries_preserve_legacy_text(self):
        self.assertEqual(search.excerpt_details('', 'camera'), {'text':'', 'offset':None})
        body='first\nsecond camera\nthird\nfourth\nfifth'
        self.assertEqual(search.excerpt_details(body,'camera'),{'text':'first\nsecond camera\nthird\nfourth','offset':0})

    def test_paragraph_candidates_keep_section_identity_without_changing_legacy_excerpt(self):
        body='# One\r\n\r\nengine firmware transfer\r\n\r\n# Two\r\n\r\nengine firmware transfer\r\n'
        details=search.excerpt_details(body,'engine firmware transfer',sentence=True,include_candidates=True)
        self.assertEqual(details['text'],search.excerpt(body,'engine firmware transfer',sentence=True))
        candidates=details['paragraph_candidates'];self.assertEqual(len(candidates),2)
        self.assertNotEqual(candidates[0]['section'],candidates[1]['section'])
        for candidate in candidates:
            self.assertEqual(body[candidate['start_offset']:candidate['end_offset']],'engine firmware transfer')
            self.assertEqual(candidate['body_terms'],['engine','firmware','transfer'])

    def test_turkish_filename_and_original_excerpt(self):
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            root = Path(folder)
            (root / 'daily').mkdir()
            (root / 'daily/IŞIK.md').write_text('İLETİŞİM ve hafıza çalışması', encoding='utf-8')
            search.refresh(db, root)
            for query in ['iletişim', 'ILETISIM', 'hafiza', 'ışık']:
                results = search.search(db, query)
                self.assertEqual(len(results), 1, query)
                self.assertIn('İLETİŞİM', results[0][1])
            self.assertEqual(search.search(db, '*** "'), [])

    def test_refresh_removes_stale_results_and_excludes_external_files(self):
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            root = Path(folder)
            (root / 'daily').mkdir()
            note = root / 'daily/note.md'
            note.write_text('eskibilgi')
            (root / 'private.md').write_text('gizlibilgi')
            (root / 'daily/link.md').symlink_to(root / 'private.md')
            search.refresh(db, root)
            self.assertTrue(search.search(db, 'eskibilgi'))
            self.assertFalse(search.search(db, 'gizlibilgi'))
            note.write_text('yenibilgi')
            search.refresh(db, root)
            self.assertFalse(search.search(db, 'eskibilgi'))
            self.assertTrue(search.search(db, 'yenibilgi'))


    def test_search_with_type_filter(self):
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            root = Path(folder)
            (root / 'daily').mkdir()
            (root / '300-Projects').mkdir()
            (root / 'daily/2026-09-08.md').write_text('Mimari karar alındı', encoding='utf-8')
            (root / '300-Projects/Rowl.md').write_text('Mimari dokümantasyon', encoding='utf-8')
            search.refresh(db, root)
            res_all = search.search(db, 'mimari')
            self.assertEqual(len(res_all), 2)
            res_daily = search.search(db, 'mimari', note_type='daily')
            self.assertEqual(len(res_daily), 1)
            self.assertIn('daily', res_daily[0][0])
            res_proj = search.search(db, 'mimari', note_type='300-Projects')
            self.assertEqual(len(res_proj), 1)
            self.assertIn('300-Projects', res_proj[0][0])

    def test_discover_roots_dynamic(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / '.git').mkdir()
            (root / '.obsidian').mkdir()
            (root / '__pycache__').mkdir()
            (root / '📁 Custom-Vault-Folder').mkdir()
            (root / 'plain-folder').mkdir()
            (root / 'symlink-folder').symlink_to(root / 'plain-folder')

            discovered = search._discover_roots(root)
            self.assertIn('📁 Custom-Vault-Folder', discovered)
            self.assertIn('plain-folder', discovered)
            self.assertNotIn('.git', discovered)
            self.assertNotIn('.obsidian', discovered)
            self.assertNotIn('__pycache__', discovered)
            self.assertNotIn('symlink-folder', discovered)

    def test_turkish_normalization_comprehensive(self):
        self.assertEqual(search.normalize("IŞIK"), search.normalize("ışık"))
        self.assertEqual(search.normalize("İSTANBUL"), search.normalize("istanbul"))
        self.assertEqual(search.normalize("ÇÖZÜM"), search.normalize("çözüm"))
        self.assertEqual(search.normalize("AĞAÇ"), search.normalize("ağaç"))
        self.assertEqual(search.normalize("ŞEYFETTİN"), search.normalize("şeyfettin"))
        self.assertEqual(search.normalize("ÖĞRENCİ"), search.normalize("öğrenci"))

    def test_turkish_normalization_empty_and_none(self):
        self.assertEqual(search.normalize(""), "")
        self.assertEqual(search.normalize(None), "")


    def test_alias_search_without_body_match(self):
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            root = Path(folder)
            (root / 'daily').mkdir()
            (root / 'daily/alias-notu.md').write_text(
                '---\ntitle: Test\n aliases: [gizlianahtar, ikinci ad]\n---\nGovde icerigi burada.', encoding='utf-8')
            search.refresh(db, root)
            results = search.search(db, 'gizlianahtar')
            self.assertEqual(len(results), 1)
            self.assertIn('alias-notu.md', results[0][0])

    def test_tag_search_without_body_match(self):
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            root = Path(folder)
            (root / 'daily').mkdir()
            (root / 'daily/tag-notu.md').write_text(
                '---\ntitle: Test\ntags:\n  - etiketkelime\n  - diger\n---\nGovde icerigi burada.', encoding='utf-8')
            search.refresh(db, root)
            results = search.search(db, 'etiketkelime')
            self.assertEqual(len(results), 1)
            self.assertIn('tag-notu.md', results[0][0])

    def test_tag_match_ranks_ahead_of_body_match(self):
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            root = Path(folder)
            (root / 'daily').mkdir()
            (root / 'daily/a-etiket.md').write_text(
                '---\ntags: [oncelikkelime]\n---\nKisa govde.', encoding='utf-8')
            (root / 'daily/b-govde.md').write_text(
                'Uzun govde icinde oncelikkelime geciyor ve etrafi cok sozcukle dolu ' * 10, encoding='utf-8')
            search.refresh(db, root)
            results = search.search(db, 'oncelikkelime')
            self.assertEqual(len(results), 2)
            self.assertIn('a-etiket.md', results[0][0])

    def test_no_frontmatter_regression(self):
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            root = Path(folder)
            (root / 'daily').mkdir()
            (root / 'daily/duz.md').write_text('Sade govde kelimesi.', encoding='utf-8')
            search.refresh(db, root)
            self.assertEqual(len(search.search(db, 'Sade')), 1)

    def test_empty_and_broken_frontmatter_no_error(self):
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            root = Path(folder)
            (root / 'daily').mkdir()
            (root / 'daily/bos.md').write_text('---\n---\nGovde.', encoding='utf-8')
            (root / 'daily/bozuk.md').write_text('---\ntitle: kapanmamis\nGovde.', encoding='utf-8')
            search.refresh(db, root)
            self.assertEqual(search._extract_alias_tag_text('---\n---\nGovde.'), '')
            self.assertEqual(search._extract_alias_tag_text('---\ntitle: kapanmamis\nGovde.'), '')


class ArchiveFilterTests(unittest.TestCase):
    """Arsivlenmis icerik aramaya girmez.

    Arsiv bir mezarlik alanidir: `score.py` onu baglanti hedefi saymiyor
    (2026-09-26). Indekste kalirsa kalsitirilmis bir kavrama yapilan arama
    olmayan bir cevabi canli gibi gostermeye devam eder.
    """

    def _vault(self, folder):
        root = Path(folder)
        (root / 'daily').mkdir()
        (root / 'daily/canli.md').write_text('ortak kelime burada', encoding='utf-8')
        arc = root / '\U0001F4E6 900-Archive' / 'knowledge-concepts'
        arc.mkdir(parents=True)
        (arc / 'kalsitirilmis.md').write_text('ortak kelime sadece burada', encoding='utf-8')
        return root

    def test_archived_note_is_not_indexed(self):
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            root = self._vault(folder)
            search.refresh(db, root)
            hits = [p for p, _ in search.search(db, 'ortak kelime', limit=50)]
            self.assertEqual(hits, ['daily/canli.md'])

    def test_include_archive_flag_opts_back_in(self):
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            root = self._vault(folder)
            search.refresh(db, root, include_archive=True)
            hits = [p for p, _ in search.search(db, 'ortak kelime', limit=50)]
            self.assertIn('\U0001F4E6 900-Archive/knowledge-concepts/kalsitirilmis.md', hits)

    def test_nested_archive_is_excluded_too(self):
        """Kok guard'i yalniz ust duzey arsivi yakalar; ic ice arsiv icin
        göreli yol denetimi gerekir."""
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            root = self._vault(folder)
            nested = root / '300-Projects' / '\U0001F4E6 900-Archive'
            nested.mkdir(parents=True)
            (nested / 'eski.md').write_text('icice arsiv kelimesi', encoding='utf-8')
            search.refresh(db, root)
            self.assertEqual(search.search(db, 'icice arsiv kelimesi'), [])
            paths = [r[0] for r in db.execute('SELECT path FROM notes_v2').fetchall()]
            self.assertFalse([p for p in paths if '900-Archive' in p], paths)

    def test_existing_archive_rows_are_purged_on_refresh(self):
        """Once indekslenmis arsiv satirlari sonraki yenilemede duser.

        Arsiv dosyasi diskte durur; "silinen dosya" temizligi onu yakalamaz.
        Temizligi `current_paths`e girmemesi saglar.
        """
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            root = self._vault(folder)
            search.refresh(db, root, include_archive=True)
            self.assertTrue(search.search(db, 'sadece burada'))
            search.refresh(db, root)
            self.assertEqual(search.search(db, 'sadece burada'), [])
            for table in ('notes_v2', 'notes_meta'):
                rows = db.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE path LIKE '%900-Archive%'"
                ).fetchone()[0]
                self.assertEqual(rows, 0, table)


class ScopeFilterTests(unittest.TestCase):
    """`--since` ve `--path` filtreleri.

    `--since` frontmatter tarihini kullanir, `mtime` degil: gece yedegi ve
    kuru-restore butun dosyalarin `mtime`'ina dokundugu icin `mtime` "su
    tarihten sonra yazildi" sorusunu yanlis cevaplar.
    """

    def _vault(self, folder):
        root = Path(folder)
        for rel, date, body in (
            ('300-Projects/yeni.md', '2026-09-26', 'ortak kelime yeni not'),
            ('300-Projects/eski.md', '2026-09-10', 'ortak kelime eski not'),
            ('🔮 850-Companion/guncel.md', '2026-09-26', 'ortak kelime guncel'),
            ('daily/2026-09-26.md', None, 'ortak kelime tarihsiz'),
        ):
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            front = f'---\nmodified: {date}\n---\n' if date else '# tarihsiz\n'
            path.write_text(front + body, encoding='utf-8')
        return root

    def test_since_uses_frontmatter_date(self):
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            root = self._vault(folder)
            search.refresh(db, root)
            hits = [p for p, _ in search.search(db, 'ortak kelime', limit=50, since='2026-09-20')]
            self.assertEqual(sorted(hits), ['300-Projects/yeni.md', '🔮 850-Companion/guncel.md'])

    def test_since_excludes_notes_without_a_date(self):
        """Tarihi olmayan not tarih uydurmak yerine filtreye girmez."""
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            root = self._vault(folder)
            search.refresh(db, root)
            hits = [p for p, _ in search.search(db, 'ortak kelime', limit=50, since='2026-01-01')]
            self.assertNotIn('daily/2026-09-26.md', hits)

    def test_since_boundary_is_inclusive(self):
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            root = self._vault(folder)
            search.refresh(db, root)
            hits = [p for p, _ in search.search(db, 'ortak kelime', limit=50, since='2026-09-26')]
            self.assertEqual(sorted(hits), ['300-Projects/yeni.md', '🔮 850-Companion/guncel.md'])

    def test_since_reads_created_when_modified_absent(self):
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            root = Path(folder)
            # Indeks yalnizca ust duzey dizinlerin icini tarar; kok duzey
            # `.md` dosyalar (AGENTS.md, CLAUDE.md) ajan talimatidir ve
            # tasarim geregi indekslenmez.
            (root / '300-Projects').mkdir()
            (root / '300-Projects/a.md').write_text(
                '---\ncreated: 2026-09-26\n---\n# Not\nolcumcum kelimesi\n', encoding='utf-8')
            search.refresh(db, root)
            self.assertEqual(
                search._extract_note_date((root / '300-Projects/a.md').read_text(encoding='utf-8')),
                '2026-09-26')
            self.assertTrue(search.search(db, 'olcumcum kelimesi', since='2026-09-01'))
            self.assertEqual(search.search(db, 'olcumcum kelimesi', since='2026-10-01'), [])

    def test_root_level_markdown_is_not_indexed(self):
        """Kok duzey `.md` dosyalar ajan talimatidir, vault notu degil."""
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            root = Path(folder)
            (root / 'AGENTS.md').write_text('olcumcum kelimesi', encoding='utf-8')
            (root / '300-Projects').mkdir()
            (root / '300-Projects/a.md').write_text('olcumcum kelimesi', encoding='utf-8')
            search.refresh(db, root)
            hits = [p for p, _ in search.search(db, 'olcumcum kelimesi', limit=50)]
            self.assertEqual(hits, ['300-Projects/a.md'])

    def test_path_glob_filters(self):
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            root = self._vault(folder)
            search.refresh(db, root)
            hits = [p for p, _ in search.search(db, 'ortak kelime', limit=50,
                                                path_glob='300-Projects/*')]
            self.assertEqual(sorted(hits), ['300-Projects/eski.md', '300-Projects/yeni.md'])

    def test_path_and_since_combine_with_and(self):
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            root = self._vault(folder)
            search.refresh(db, root)
            hits = [p for p, _ in search.search(db, 'ortak kelime', limit=50,
                                                since='2026-09-20', path_glob='300-Projects/*')]
            self.assertEqual(hits, ['300-Projects/yeni.md'])

    def test_limit_does_not_change_result_count_with_filters(self):
        """Filtre varken `limit` sonuc **sayisini** degistirmez.

        2026-09-26: filtreler Python'da eleniyordu ve SQL `LIMIT` süzgeç
        öncesi satırlara uygulanıyordu. `--limit 1 --since` 0 sonuc dönerken
        aynı arama `--limit 2` ile 1 sonuc döndü: pencere bir sonucu
        açığa çıkardı, diğerini yuttu. Arama aracı için kabul edilemez.
        """
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            root = self._vault(folder)
            # Eski tarihli notlar arama sonuclarini **one** doldurur: ayni
            # sozcukler geciyor ama `--since` onlari eliyor. Filtre sonra
            # uygulanirsa pencere onlarla dolar ve yeni tarihli notlara hic
            # ulasilamaz.
            for i in range(10):
                (root / '300-Projects' / f'eski{i}.md').write_text(
                    f'---\nmodified: 2026-01-01\n---\n# E\nortak kelime eski{i}\n', encoding='utf-8')
            search.refresh(db, root)
            counts = {
                limit: len(search.search(db, 'ortak kelime', limit=limit, since='2026-09-20'))
                for limit in (1, 2, 5)
            }
            # `limit` meşru olarak sonucu kısar; değişmez olan **monotonluk**:
            # limit artarken sonuç sayısı azalmaz. Eski kodda 1 -> 0, 2 -> 1
            # idi, yani daha geniş pencere daha çok sonuç buluyordu.
            self.assertLessEqual(counts[1], counts[2], counts)
            self.assertLessEqual(counts[2], counts[5], counts)
            # Gerçek eşleşme sayısı 2; filtre ondan fazlasını üretmemeli.
            self.assertEqual(counts[5], 2, counts)
            # En dar pencere bile ilk gerçek eşleşmeyi bulmalı.
            self.assertGreaterEqual(counts[1], 1, counts)

    def test_type_prefix_still_works(self):
        """--type duz onek, --path glob; biri digerinin adisi degil."""
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            root = self._vault(folder)
            search.refresh(db, root)
            hits = [p for p, _ in search.search(db, 'ortak kelime', limit=50,
                                                note_type='300-projects')]
            self.assertEqual(len(hits), 2)

    def test_migration_adds_note_date_to_existing_table(self):
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            db.execute('CREATE TABLE notes_meta (path TEXT PRIMARY KEY, mtime REAL)')
            db.execute("INSERT INTO notes_meta VALUES ('a.md', 1.0)")
            columns = {r[1] for r in db.execute('PRAGMA table_info(notes_meta)')}
            self.assertNotIn('note_date', columns)
            search.init_db(db)
            columns = {r[1] for r in db.execute('PRAGMA table_info(notes_meta)')}
            self.assertIn('note_date', columns)
            self.assertEqual(db.execute('SELECT path FROM notes_meta').fetchall(), [('a.md',)])

    def test_migration_adds_content_hash_to_existing_table(self):
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            db.execute('CREATE TABLE notes_meta (path TEXT PRIMARY KEY, mtime REAL, note_date TEXT)')
            db.execute("INSERT INTO notes_meta VALUES ('a.md', 1.0, NULL)")
            search.init_db(db)
            columns = {r[1] for r in db.execute('PRAGMA table_info(notes_meta)')}
            self.assertIn('content_hash', columns)
            self.assertEqual(db.execute('SELECT path FROM notes_meta').fetchall(), [('a.md',)])

    def test_force_refresh_reindexes_without_content_change(self):
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            root = Path(folder)
            (root / 'daily').mkdir()
            (root / 'daily/note.md').write_text('sabit icerik kelimesi', encoding='utf-8')
            search.refresh(db, root)
            before = db.execute('SELECT content_hash FROM notes_meta').fetchall()
            self.assertEqual(len(before), 1)
            self.assertTrue(search.search(db, 'sabit'))
            search.refresh(db, root, force=True)
            after = db.execute('SELECT content_hash FROM notes_meta').fetchall()
            self.assertEqual(before, after)
            self.assertTrue(search.search(db, 'sabit'))

    def test_search_full_body_returns_raw_body(self):
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            root = Path(folder)
            (root / 'daily').mkdir()
            body = 'ham govde tam metin kelimesi ' * 30
            (root / 'daily/note.md').write_text(body, encoding='utf-8')
            search.refresh(db, root)
            rows = search.search(db, 'tam metin', full_body=True)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0][1], body)

    def test_search_limit_clamped_to_minimum(self):
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            root = Path(folder)
            (root / 'daily').mkdir()
            (root / 'daily/note.md').write_text('sinir kelimesi burada', encoding='utf-8')
            search.refresh(db, root)
            self.assertEqual(len(search.search(db, 'sinir', limit=0)), 1)
            self.assertEqual(len(search.search(db, 'sinir', limit=-5)), 1)

    def test_refresh_skips_oversize_files(self):
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            root = Path(folder)
            (root / 'daily').mkdir()
            (root / 'daily/buyuk.md').write_text('devasa kelime ' + 'x' * (2_000_001), encoding='utf-8')
            (root / 'daily/kucuk.md').write_text('devasa kelime', encoding='utf-8')
            search.refresh(db, root)
            hits = [p for p, _ in search.search(db, 'devasa', limit=50)]
            self.assertEqual(hits, ['daily/kucuk.md'])

    def test_split_front_values_edges(self):
        self.assertEqual(search._split_front_values('[a, b, c]'), ['a', 'b', 'c'])
        self.assertEqual(search._split_front_values('"alintili", \'tek\' '), ['alintili', 'tek'])
        self.assertEqual(search._split_front_values('#etiket, - tire'), ['etiket', 'tire'])
        self.assertEqual(search._split_front_values(''), [])
        self.assertEqual(search._split_front_values('-'), [])

    def test_query_terms_sentence_removes_stopwords(self):
        short = search.query_terms('kamera kullanir', sentence=True)
        self.assertIn('kamera', short)
        long_words = search.query_terms('kamera tasiyici gecikme butcesi nedir', sentence=True)
        self.assertNotIn('nedir', long_words)
        self.assertIn('kamera', long_words)
        plain = search.query_terms('kamera tasiyici', sentence=False)
        self.assertEqual(plain, ['kamera', 'tasiyici'])

    def test_extract_note_date_variants(self):
        self.assertEqual(search._extract_note_date('---\ncreated: 2026-01-02\n---\nGovde'), '2026-01-02')
        self.assertEqual(search._extract_note_date('---\nupdated: 2026-03-04\n---\nGovde'), '2026-03-04')
        self.assertEqual(search._extract_note_date('---\nmodified: 2026-05-06\n---\nGovde'), '2026-05-06')
        self.assertIsNone(search._extract_note_date('# basliksiz govde'))
        self.assertIsNone(search._extract_note_date('---\ntitle: tarihsiz\n---\nGovde'))


class TurkishRootTests(unittest.TestCase):
    """Agglutinative chains meet: inflected query forms share document roots."""

    def test_inflected_forms_share_roots(self):
        from literal_terms import term_root
        for inflected, root in [('cihazdaki', 'cihaz'), ('cihazındaki', 'cihaz'),
                                ('eşitliği', 'eşit'), ('eşitlik', 'eşit'),
                                ('sürümü', 'sürüm'), ('kurulu', 'kurul')]:
            with self.subTest(inflected=inflected):
                self.assertEqual(term_root(inflected), term_root(root))

    def test_short_stems_untouched(self):
        from literal_terms import term_root
        for word in ('kapı', 'soru', 'su', 'kaynak', 'capture_ids'):
            with self.subTest(word=word):
                self.assertEqual(term_root(word), word)


if __name__ == '__main__':
    unittest.main()
