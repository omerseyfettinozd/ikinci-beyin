"""Regression checks use an isolated vault; no model calls."""
import json
import datetime as dt
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import memory_maintain as memory


class QueueClosureTests(unittest.TestCase):
    """Kanit notlu kapanis yeniden uretimde korunmali.

    Kapatilan madde iki bicimde yazilabilir: duz kutu ya da
    `- [x] ~~metin~~ → kapandi (kanit: X).`. Ikinci bicim metni
    degistirdigi icin onceki surumde eslesme kaciyor ve kuyruk
    yeniden uretildiginde is canlaniyordu.
    """

    def _vault(self, folder):
        root = Path(folder)
        daily = root / 'daily'
        daily.mkdir()
        (daily / '2026-09-06.md').write_text(
            '## Yapılacaklar\n'
            '- [ ] Faz 3 / Dilim 2 koordinasyonu\n'
            '- [ ] Windows VFS takılma kök nedeni\n',
            encoding='utf-8')
        return root

    def test_evidence_note_closure_survives_regeneration(self):
        import json
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder)
            companion = root / 'companion'
            with patch.multiple(memory, VAULT=root, DAILY=root / 'daily',
                                COMPANION=companion, DASHBOARD=root / 'status.md'):
                memory.maintain()
                queue = companion / 'Action-Queue.md'
                lines = queue.read_text(encoding='utf-8').splitlines()
                for i, line in enumerate(lines):
                    if line.startswith('- [ ] Faz 3 / Dilim 2'):
                        lines[i] = ('- [x] ~~Faz 3 / Dilim 2 koordinasyonu~~ → '
                                    'kapandı (kanıt: a4bd902). — kaynak: `daily/2026-09-06.md`')
                        break
                else:
                    self.fail('kapatilacak madde bulunamadi')
                queue.write_text('\n'.join(lines) + '\n', encoding='utf-8')

                memory.maintain()
                text = queue.read_text(encoding='utf-8')
                self.assertIn('~~Faz 3 / Dilim 2 koordinasyonu~~', text)
                self.assertIn('a4bd902', text)
                self.assertIn('- [ ] Windows VFS', text)

                registry = json.loads((companion / 'Memory-Records.json').read_text())['records']
                for record in registry.values():
                    self.assertIsInstance(record['checked'], bool,
                                          'checked alani bool olmali, tuple/list degil')

    def test_plain_box_evidence_note_survives_regeneration(self):
        """Duz kutu + kanit notu da korunur; `~~` zorunlu degil.

        2026-09-26: 13 madde bu bicimle kapatildi ve **hepsi bir sonraki
        bakimda sessizce silindi** — `existing_annotations` yalnizca iki
        bicim taniyordu. Yeni bir kapanis bicimi ekleniyorsa once parser'a
        eklenmelidir; yoksa kanit kaybi sessizdir.
        """
        import json
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder)
            companion = root / 'companion'
            with patch.multiple(memory, VAULT=root, DAILY=root / 'daily',
                                COMPANION=companion, DASHBOARD=root / 'status.md'):
                memory.maintain()
                queue = companion / 'Action-Queue.md'
                lines = queue.read_text(encoding='utf-8').splitlines()
                for i, line in enumerate(lines):
                    if line.startswith('- [ ] Faz 3 / Dilim 2'):
                        lines[i] = ('- [x] Faz 3 / Dilim 2 koordinasyonu → kapandı '
                                    '(kanıt: a4bd902). — kaynak: `daily/2026-09-06.md`')
                        break
                else:
                    self.fail('kapatilacak madde bulunamadi')
                queue.write_text('\n'.join(lines) + '\n', encoding='utf-8')

                memory.maintain()
                self.assertIn('a4bd902', queue.read_text(encoding='utf-8'))

    def test_evidence_note_survives_when_source_text_vanished(self):
        """Kaynagi giden kaydin kaniti korunur.

        2026-09-26: kanit notu yazan dall yalnizca gunlukten gelen maddelerde
        calisiyordu. `source_present` False olan kayitlar notu hic okumadan
        metne donuyor, yani 6 maddenin kaniti bir sonraki bakimda kayboldu.

        Sira onemli: once kaynak **silinir**, sonra kanit notu yazilir. Aksi
        halde onceki tur `display_text`'i kaydetmis olur ve test kaybolan
        yolu olcmez.
        """
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder)
            companion = root / 'companion'
            with patch.multiple(memory, VAULT=root, DAILY=root / 'daily',
                                COMPANION=companion, DASHBOARD=root / 'status.md'):
                memory.maintain()
                daily = root / 'daily' / '2026-09-06.md'
                kept = [l for l in daily.read_text(encoding='utf-8').splitlines()
                        if 'Faz 3 / Dilim 2' not in l]
                daily.write_text('\n'.join(kept) + '\n', encoding='utf-8')
                # Kayit gunlukten cikar, `display_text` hicbir zaman yazilmaz.
                memory.maintain()

                queue = companion / 'Action-Queue.md'
                lines = queue.read_text(encoding='utf-8').splitlines()
                target = [l for l in lines if 'Faz 3 / Dilim 2' in l]
                self.assertEqual(len(target), 1, target)
                self.assertNotIn('a4bd902', target[0])
                lines[lines.index(target[0])] = target[0].replace(
                    '- [ ]', '- [x]', 1).replace(
                    ' — kaynak:', ' → kapandı (kanıt: a4bd902). — kaynak:', 1)
                queue.write_text('\n'.join(lines) + '\n', encoding='utf-8')

                memory.maintain()
                self.assertIn('a4bd902', queue.read_text(encoding='utf-8'))

    def test_source_marker_must_stay_last(self):
        """Kanit notu kaynak isaretinden **once** yazilir.

        Isaret once gelirse not satirin disinda kalir, parser tanimaz ve
        sessizce silinir. `render_queue` isareti hep sona ekler; elle
        duzenlemede ayni sira korunmalidir.
        """
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder)
            companion = root / 'companion'
            with patch.multiple(memory, VAULT=root, DAILY=root / 'daily',
                                COMPANION=companion, DASHBOARD=root / 'status.md'):
                memory.maintain()
                queue = companion / 'Action-Queue.md'
                broken = ('- [x] Faz 3 / Dilim 2 koordinasyonu — kaynak: '
                          '`daily/2026-09-06.md` → kapandı (kanıt: a4bd902).')
                lines = [broken if l.startswith('- [ ] Faz 3 / Dilim 2') else l
                         for l in queue.read_text(encoding='utf-8').splitlines()]
                queue.write_text('\n'.join(lines) + '\n', encoding='utf-8')
                memory.maintain()
                self.assertNotIn('a4bd902', queue.read_text(encoding='utf-8'))

    def test_struck_line_without_box_is_treated_as_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'Action-Queue.md'
            path.write_text(
                '- [x] ~~Kapandi ve kaniti var~~ → kapandı (kanıt: abc).\n'
                ' — kaynak: `daily/2026-09-06.md`\n'
                '- [ ] Acik madde — kaynak: `daily/2026-09-06.md`\n',
                encoding='utf-8')
            found = memory.existing_annotations(path)
            key = memory.key('Kapandi ve kaniti var')
            self.assertIn(key, found)
            self.assertTrue(found[key][0])
            self.assertIn('~~Kapandi ve kaniti var~~', found[key][1])

    def test_plain_line_reports_its_own_box_state(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'Action-Queue.md'
            path.write_text(
                '- [x] Kapali — kaynak: `daily/2026-09-06.md`\n'
                '- [ ] Acik — kaynak: `daily/2026-09-06.md`\n',
                encoding='utf-8')
            found = memory.existing_annotations(path)
            self.assertTrue(found[memory.key('Kapali')][0])
            self.assertFalse(found[memory.key('Acik')][0])

    def test_existing_checks_wrapper_stays_bool_only(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'Action-Queue.md'
            path.write_text('- [x] ~~Bir~~ → kapandı (kanıt: x).\n', encoding='utf-8')
            checks = memory.existing_checks(path)
            for value in checks.values():
                self.assertIsInstance(value, bool)


class MaintenanceTests(unittest.TestCase):
    def test_explicit_record_edits_survive_source_refresh(self):
        import json
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            daily = root / 'daily'
            daily.mkdir()
            (daily / '2026-09-06.md').write_text('## Yapılacaklar\n- Taslağı incele\n')
            companion = root / 'companion'
            with patch.multiple(memory, VAULT=root, DAILY=daily, COMPANION=companion, DASHBOARD=root / 'status.md'):
                memory.maintain()
                registry = companion / 'Memory-Records.json'
                identity = next(iter(json.loads(registry.read_text())['records']))
                memory.edit_record(identity, text='Taslağı ekip ile incele', checked=True, reason='Explicit fixture completion observation', closure_evidence={'file':'daily/2026-09-06.md','sha256':__import__('hashlib').sha256((daily/'2026-09-06.md').read_bytes()).hexdigest()})
                memory.maintain()
                self.assertIn('[x] Taslağı ekip ile incele', (companion / 'Action-Queue.md').read_text())
                record = json.loads(registry.read_text())['records'][identity]
                self.assertEqual(record['text'], 'Taslağı incele')
                self.assertTrue(record['edits'])
                memory.edit_record(identity, checked=False)
                memory.maintain()
                self.assertIn('Açık görev: **1**', (root / 'status.md').read_text())

    def test_failure_keeps_last_success_and_records_failure(self):
        import json
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch.object(memory, 'VAULT', root), patch.object(memory, '_maintain_locked') as work:
                memory.maintain()
                health_path = root / '.claude/scripts/.state/maintenance-health.json'
                success = json.loads(health_path.read_text())['last_success']
                # Fixed earlier timestamp makes the assertion independent of run speed.
                original_health = json.loads(health_path.read_text())
                success = '2026-01-01T10:00:00+03:00'
                original_health['last_success'] = success
                health_path.write_text(json.dumps(original_health))
                work.side_effect = ValueError('invalid source')
                with self.assertRaises(ValueError):
                    memory.maintain()
                health = json.loads(health_path.read_text())
                self.assertEqual(health['status'], 'failed')
                self.assertEqual(health['last_success'], success)
                self.assertEqual(health['error'], 'ValueError')
                panel = root / '🎯 100-Command-Center/Automation-Health.md'
                self.assertIn('OTOMASYON ARIZASI', panel.read_text())
                self.assertIn(success, panel.read_text())
                work.side_effect = None
                memory.maintain()
                self.assertNotIn('BAŞARISIZ', panel.read_text())
                self.assertIn('| Bakım | 🟢 | başarılı:', panel.read_text())
                self.assertIn('kanıt incelemesi gerekli', panel.read_text())

    def test_removed_source_retains_record_and_flags_review(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            daily = root / 'daily'
            daily.mkdir()
            source = daily / '2026-09-06.md'
            source.write_text('## Alınan Kararlar\n- Haftalık değerlendirme yapılacak\n')
            companion = root / 'companion'
            with patch.multiple(memory, VAULT=root, DAILY=daily, COMPANION=companion, DASHBOARD=root / 'status.md'):
                memory.maintain()
                source.write_text('## Alınan Kararlar\n')
                memory.maintain()
                self.assertIn('Haftalık değerlendirme', (companion / 'Decision-Log.md').read_text())
                self.assertIn('Haftalık değerlendirme', (companion / 'Memory-Review.md').read_text())
                import json
                record = next(iter(json.loads((companion / 'Memory-Records.json').read_text())['records'].values()))
                self.assertFalse(record['source_present'])

    def test_completion_reopen_and_dashboard_survive_reruns(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            daily = root / 'daily'
            daily.mkdir()
            companion = root / 'companion'
            status = root / 'dashboard.md'
            (daily / '2026-09-06.md').write_text('## Yapılacaklar\n- Taslağı incele\n', encoding='utf-8')
            with patch.multiple(memory, VAULT=root, DAILY=daily, COMPANION=companion, DASHBOARD=status):
                memory.maintain()
                queue = companion / 'Action-Queue.md'
                queue.write_text(queue.read_text().replace('[ ]', '[x]'))
                memory.maintain()
                self.assertIn('[ ] Taslağı', queue.read_text())
                self.assertIn('Açık görev: **1**', status.read_text())
                import json, hashlib
                identity = next(iter(json.loads((companion/'Memory-Records.json').read_text())['records']))
                source = daily/'2026-09-06.md'
                memory.edit_record(identity, checked=True, reason='Explicit fixture completion observation', closure_evidence={'file':'daily/2026-09-06.md', 'sha256':hashlib.sha256(source.read_bytes()).hexdigest()})
                self.assertIn('[x] Taslağı', queue.read_text())
                self.assertIn('Açık görev: **0**', status.read_text())
                before = queue.stat().st_mtime_ns
                memory.maintain()
                self.assertEqual(before, queue.stat().st_mtime_ns)
                queue.write_text(queue.read_text().replace('[x]', '[ ]'))
                memory.maintain()
                self.assertIn('Açık görev: **1**', status.read_text())

    def test_code_fences_and_external_symlinks_are_excluded(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            daily = root / 'daily'
            daily.mkdir()
            (daily / 'one.md').write_text('```md\n## Yapılacaklar\n- Örnek\n```\n## Yapılacaklar\n- Gerçek\n')
            external = root / 'external.md'
            external.write_text('## Yapılacaklar\n- Dışarıdaki\n')
            (daily / 'two.md').symlink_to(external)
            with patch.object(memory, 'DAILY', daily):
                self.assertEqual([x[0] for x in memory.daily_items()['tasks']], ['Gerçek'])

    def test_latest_duplicate_wins(self):
        self.assertEqual(memory.dedupe([('İş', 'a.md', False), ('İş', 'b.md', True)]), [('İş', 'b.md', True)])

    def test_detect_stale_records(self):
        today = dt.date.today()
        records = {
            'r1': {'id': 'r1', 'kind': 'tasks', 'checked': False, 'first_seen': (today - dt.timedelta(days=30)).isoformat(), 'text': 'Eski gorev'},
            'r2': {'id': 'r2', 'kind': 'tasks', 'checked': True, 'first_seen': (today - dt.timedelta(days=30)).isoformat(), 'text': 'Biten eski gorev'},
            'r3': {'id': 'r3', 'kind': 'tasks', 'checked': False, 'first_seen': (today - dt.timedelta(days=5)).isoformat(), 'text': 'Yeni gorev'},
            'r4': {'id': 'r4', 'kind': 'decisions', 'checked': False, 'first_seen': (today - dt.timedelta(days=30)).isoformat(), 'text': 'Eski karar'},
        }
        stale = memory.detect_stale_records(records, threshold_days=14)
        self.assertEqual(len(stale), 1)
        self.assertEqual(stale[0][0]['id'], 'r1')
        self.assertGreater(stale[0][1], 14)

    def test_detect_stale_records_boundary(self):
        today = dt.date.today()
        records = {
            'b15': {'id': 'b15', 'kind': 'tasks', 'checked': False, 'first_seen': (today - dt.timedelta(days=15)).isoformat(), 'text': 'Esik ustu'},
            'b14': {'id': 'b14', 'kind': 'tasks', 'checked': False, 'first_seen': (today - dt.timedelta(days=14)).isoformat(), 'text': 'Tam esik'},
            'b13': {'id': 'b13', 'kind': 'tasks', 'checked': False, 'first_seen': (today - dt.timedelta(days=13)).isoformat(), 'text': 'Esik alti'},
        }
        stale = memory.detect_stale_records(records, threshold_days=14)
        # Baslik "> 14 Gun" der: tam esik bayat sayilmaz.
        self.assertEqual([r['id'] for r, _ in stale], ['b15'])

    def test_token_redaction_new_patterns(self):
        cases = [
            ("key github_pat_ABCDEFGHIJKLMNOPQRSTUVWXYZ1234 end", "[REDACTED_TOKEN]"),
            ("key sk-ant-abcdefghij1234 end", "[REDACTED_TOKEN]"),
            ("key AKIAIOSFODNN7EXAMPLE end", "[REDACTED_TOKEN]"),
            ("hook https://discord.com/api/webhooks/123456/abcdef-_XYZ end", "[REDACTED_WEBHOOK]"),
            ("hook https://hooks.slack.com/services/T000/B000/XXXX end", "[REDACTED_WEBHOOK]"),
            ("pem -----BEGIN RSA PRIVATE KEY----- end", "[REDACTED_PRIVATE_KEY]"),
        ]
        for raw, marker in cases:
            with self.subTest(raw=raw):
                self.assertIn(marker, memory.clean(raw))
        negatives = [
            "https://example.com/docs/sk-ant-guide",
            "https://github.com/user/repo",
            "AKIA kelimesi gecen duz cumle",
        ]
        for raw in negatives:
            with self.subTest(raw=raw):
                self.assertEqual(memory.clean(raw), raw)

    def test_detect_similar_records(self):
        records = {
            'r1': {'id': 'r1', 'kind': 'tasks', 'checked': False, 'text': 'Rowl Engine ses seviyesini ayarla'},
            'r2': {'id': 'r2', 'kind': 'tasks', 'checked': False, 'text': 'Rowl Engine ses ayarla ve test et'},
            'r3': {'id': 'r3', 'kind': 'tasks', 'checked': False, 'text': 'Grafik arayüzünü tamamen yenile'},
        }
        similar = memory.detect_similar_records(records, similarity_threshold=0.50)
        self.assertEqual(len(similar), 1)
        self.assertEqual({similar[0][0]['id'], similar[0][1]['id']}, {'r1', 'r2'})

    def test_detect_similar_records_early_exit_and_cache(self):
        # Create 10 mutually similar records
        records = {}
        for i in range(10):
            records[f'r{i}'] = {
                'id': f'r{i}',
                'kind': 'tasks',
                'checked': False,
                'text': f'Ortak görev tanımı ve işlem detayı {chr(97+i)}',
            }
        # Request max_pairs=3
        similar = memory.detect_similar_records(records, similarity_threshold=0.30, max_pairs=3)
        self.assertEqual(len(similar), 3)

    def test_detect_concept_candidates_prefilter_is_lossless(self):
        """Kumeleme on filtresi ve birlestirme boyutu sonucu degistirmemeli.

        `detect_concept_candidates` de ayni Jaccard sinirini kullanir; on
        filtre ve `a + b - I` kestirimi **kayipsizdir**, yalnizca is yaratir.
        """
        import re as _re

        def reference(decisions, threshold=0.65):
            def wordset(text):
                if not text:
                    return None
                words = set(_re.findall(r'\w+', memory.key(text)))
                return words if len(words) >= 2 else None

            items = [r for r in decisions
                     if wordset(r.get('display_text') or r.get('text')) is not None]
            sets = [wordset(r.get('display_text') or r.get('text')) for r in items]
            parent = list(range(len(items)))

            def find(a):
                while parent[a] != a:
                    parent[a] = parent[parent[a]]
                    a = parent[a]
                return a

            def union(a, b):
                ra, rb = find(a), find(b)
                if ra != rb:
                    parent[ra] = rb

            for i in range(len(items)):
                for j in range(i + 1, len(items)):
                    merged = sets[i] | sets[j]
                    score = len(sets[i] & sets[j]) / len(merged) if merged else 0.0
                    if score >= threshold:
                        union(i, j)
            clusters = {}
            for i in range(len(items)):
                clusters.setdefault(find(i), []).append(i)
            return sorted(
                tuple(sorted(items[i]['id'] for i in members))
                for members in clusters.values() if len(members) >= 3
            )

        # Uc ayri kume, her biri uce uyeli. Kume ici kume buyuklugu
        # **esit degil** ki on filtre gercekten is yapsin; kume disi
        # kesisim yok.
        decisions = []
        for g in range(3):
            shared = ' '.join(f'grup{g}Ortak{j}' for j in range(10))
            for m in range(3):
                extra = ' '.join(f'grup{g}uye{m}ek{j}' for j in range(m))
                decisions.append({
                    'id': f'g{g}m{m}', 'kind': 'decisions',
                    'text': f'{shared} {extra}',
                })
        # Kume disi bir kayit: hicbir kumeyle eslige ulasmamali.
        decisions.append({'id': 'yabanci', 'kind': 'decisions',
                          'text': 'tamamen farkli bir konu basligi'})
        got = sorted(tuple(sorted(c['members']))
                     for c in memory.detect_concept_candidates(decisions))
        self.assertEqual(got, reference(decisions))

    def test_detect_similar_records_length_prefilter_is_lossless(self):
        """Uzunluk on filtresi sonucu degistirmemeli.

        Jaccard = I/(a+b-I) ve I <= min(a,b). Esik `t` icin bir ciftin
        ancak b <= a/t ise eslige ulasabilir; daha uzun olani atlanir.
        Bu bir **kazanc**, bir yaklasiklik degil — asagidaki karsilastirma
        bunu kanitlar.
        """
        import re as _re

        def reference(records, threshold=0.65):
            """On filtresi olmadan, kume birlesimiyle."""
            cands = [r for r in records.values() if not r.get('checked')]
            sets = []
            for r in cands:
                words = set(_re.findall(r'\w+', memory.key(
                    r.get('display_text') or r.get('text') or '')))
                sets.append(words if len(words) >= 2 else None)
            found = []
            for i in range(len(cands)):
                if sets[i] is None:
                    continue
                for j in range(i + 1, len(cands)):
                    if sets[j] is None or cands[i]['id'] == cands[j]['id']:
                        continue
                    inter = len(sets[i] & sets[j])
                    union = len(sets[i] | sets[j])
                    score = inter / union if union else 0.0
                    if score >= threshold:
                        found.append(tuple(sorted((cands[i]['id'], cands[j]['id'])))
                                     + (round(score, 6),))
            return sorted(found)

        # Kume boyutlari bilinçli olarak cok farkli: on filtre ancak
        # boyle bir karisimda ise yarar.
        records = {}
        for i in range(40):
            words = ' '.join(f'k{i}w{j}' for j in range(3 + (i % 11)))
            records[f'r{i}'] = {
                'id': f'r{i}', 'kind': 'tasks', 'checked': False,
                'text': f'{words} ortak iki kelime',
            }
        # Birebir kopyalar esige ulasmali.
        records['dup'] = dict(records['r0'], id='dup')

        def normalise(result):
            return sorted(tuple(sorted((a['id'], b['id']))) + (round(s, 6),)
                          for a, b, s in result)

        self.assertEqual(normalise(memory.detect_similar_records(records)),
                         reference(records))

    def test_detect_similar_records_missing_text_safe(self):
        """Records with missing or empty text keys should not cause KeyError."""
        records = {
            'r1': {'id': 'r1', 'kind': 'tasks', 'checked': False},
            'r2': {'id': 'r2', 'kind': 'tasks', 'checked': False, 'text': ''},
            'r3': {'id': 'r3', 'kind': 'tasks', 'checked': False, 'display_text': 'Valid record text here'},
        }
        similar = memory.detect_similar_records(records)
        self.assertEqual(len(similar), 0)

    def test_detect_contradictions(self):
        records = {
            'd1': {'id': 'd1', 'kind': 'decisions', 'text': 'Rowl Engine IPC mimarisi kullanılacak'},
            'd2': {'id': 'd2', 'kind': 'decisions', 'text': 'Rowl Engine IPC mimarisi kullanılmayacak'},
            'd3': {'id': 'd3', 'kind': 'decisions', 'text': 'Başka bağımsız bir karar konusu'},
        }
        contradictions = memory.detect_contradictions(records)
        self.assertEqual(len(contradictions), 1)
        self.assertEqual({contradictions[0][0]['id'], contradictions[0][1]['id']}, {'d1', 'd2'})
        self.assertIn('Zıt kutup', contradictions[0][2])

    def test_detect_contradictions_ignores_stopwords(self):
        records = {
            'd1': {'id': 'd1', 'kind': 'decisions', 'text': 'Kesinlikle EVET! Hatta en doğrusu ve en temizi bu olur.'},
            'd2': {'id': 'd2', 'kind': 'decisions', 'text': 'Çok haklısın; bilgisayarını yormaya kesinlikle gerek yok.'},
            'd3': {'id': 'd3', 'kind': 'decisions', 'text': 'Evet, kesinlikle olur. Zaten Linux laptoplarda en sorunsuz yöntem budur.'},
        }
        contradictions = memory.detect_contradictions(records)
        self.assertEqual(len(contradictions), 0)

    def test_detect_contradictions_missing_text_safe(self):
        """Records with missing or empty text keys should not crash detect_contradictions."""
        records = {
            'd1': {'id': 'd1', 'kind': 'decisions'},
            'd2': {'id': 'd2', 'kind': 'decisions', 'text': ''},
        }
        contradictions = memory.detect_contradictions(records)
        self.assertEqual(len(contradictions), 0)

    def test_detect_contradictions_rejects_generic_overlap(self):
        """Herkeste gecen kelimeler (engine, json) zit kutup sayilmaz."""
        records = {
            'g1': {'id': 'g1', 'kind': 'decisions', 'text': 'Engine json motoru eklendi'},
            'g2': {'id': 'g2', 'kind': 'decisions', 'text': 'Engine json motoru kaldirildi'},
            'f1': {'id': 'f1', 'kind': 'decisions', 'text': 'Engine json motoru notlari burada duruyor'},
            'f2': {'id': 'f2', 'kind': 'decisions', 'text': 'Engine json motoru surumu sabitlendi'},
            'f3': {'id': 'f3', 'kind': 'decisions', 'text': 'Engine json motoru gozden gecirildi'},
        }
        self.assertEqual(memory.detect_contradictions(records), [])

    def test_memory_review_sections_rendered(self):
        import json
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            daily = root / 'daily'
            daily.mkdir()
            companion = root / 'companion'
            companion.mkdir()
            # Write a daily note with contradictory and stale items
            (daily / '2026-09-06.md').write_text(
                "## Alınan Kararlar\n- Rowl Engine IPC mimarisi kullanılacak\n- Rowl Engine IPC mimarisi kullanılmayacak\n## Yapılacaklar\n- Test görevi yap\n",
                encoding='utf-8'
            )
            with patch.multiple(memory, VAULT=root, DAILY=daily, COMPANION=companion, DASHBOARD=root / 'status.md'):
                memory.maintain()
                review_text = (companion / 'Memory-Review.md').read_text(encoding='utf-8')
                self.assertIn('## 🔍 Kaynakta Değişen veya Silinen Maddeler', review_text)
                self.assertIn('## ⏳ Uzun Süredir Açık Görevler', review_text)
                self.assertIn('## 👥 Yinelenen veya Benzer Maddeler', review_text)
                self.assertIn('## ⚠️ Olası Karar Çelişkileri ve Zıtlık İpuçları', review_text)
                self.assertIn('Zıt kutup tespiti', review_text)


    def test_strip_tag_noise_and_subagent_filtering(self):
        # 1. Test clean() on various noisy and truncated tags
        noisy_inputs = [
            "Kullanıcı promptu <USER_REQUEST> test </USER_REQUEST>",
            "Oturum konusu <ADDITIONAL_METADATA> The current local time is: 2026-09-08 </ADDITIONAL_METADATA>",
            "Truncated tag <ADDITIONAL_METADATA> The current local time is: 2026-09-08 </A",
            "Broken trailing <ADDITIONAL_METADATA> time <",
            "GitHub token ghp_1234567890abcdefghijklmnopqrstuvwxyz",
        ]
        for inp in noisy_inputs:
            cleaned = memory.clean(inp)
            self.assertNotIn("<USER_REQUEST>", cleaned)
            self.assertNotIn("<ADDITIONAL_METADATA>", cleaned)
            self.assertNotIn("</A", cleaned)
            self.assertNotIn("ghp_", cleaned)

        # 2. Test is_noise_record()
        self.assertTrue(memory.is_noise_record("Task: ikinci beyin cilasını atalım /boost /goal"))
        self.assertTrue(memory.is_noise_record("**Task**: run something"))
        self.assertTrue(memory.is_noise_record("<original_task> do work </original_task>"))
        self.assertTrue(memory.is_noise_record("detaylı rapor ana ajana iletildi"))
        self.assertFalse(memory.is_noise_record("C++20 standardından taviz verilmeyecek"))
        self.assertFalse(memory.is_noise_record("SDL3 offscreen render pipeline kullanılacak"))

        # 3. Test daily ingestion ignores subagent and prompt noise
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            daily = root / 'daily'
            daily.mkdir()
            companion = root / 'companion'
            companion.mkdir()
            (daily / '2026-09-08.md').write_text(
                "## Alınan Kararlar\n"
                "- Task: ikinci beyin cilasını atalım /boost /goal\n"
                "- Meşru mimari karar alındı\n"
                "## Yapılacaklar\n"
                "- [ ] Task: ikinci beyin cilasını atalım /boost /goal\n"
                "- [ ] Gerçek bir görev tamamlanacak\n",
                encoding='utf-8'
            )
            with patch.multiple(memory, VAULT=root, DAILY=daily, COMPANION=companion, DASHBOARD=root / 'status.md'):
                memory.maintain()
                action_queue = (companion / 'Action-Queue.md').read_text(encoding='utf-8')
                decision_log = (companion / 'Decision-Log.md').read_text(encoding='utf-8')
                self.assertNotIn('Task: ikinci beyin', action_queue)
                self.assertNotIn('Task: ikinci beyin', decision_log)
                self.assertIn('Gerçek bir görev', action_queue)
                self.assertIn('Meşru mimari karar', decision_log)

    def test_noise_record_filters_chatter_and_completed_statements(self):
        self.assertTrue(memory.is_noise_record("Hedef eksiksiz olarak tamamlandı!"))
        self.assertTrue(memory.is_noise_record("Tüm değişiklikler başarıyla derlendi ve commit edildi"))
        self.assertTrue(memory.is_noise_record("Biri yanına gelip bu ne işe yarıyor diye sorarsa"))
        self.assertFalse(memory.is_noise_record("SDL3 viewport render pipeline optimize edilecek"))


    def test_english_daily_headings(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            daily = root / 'daily'
            daily.mkdir()
            companion = root / 'companion'
            companion.mkdir()
            (daily / '2026-09-08.md').write_text(
                "## Decisions\n"
                "- Architecture uses C++20 for performance\n"
                "## Tasks\n"
                "- [ ] Write benchmark tests for VFS cache\n",
                encoding='utf-8'
            )
            with patch.multiple(memory, VAULT=root, DAILY=daily, COMPANION=companion, DASHBOARD=root / 'status.md'):
                memory.maintain()
                action_queue = (companion / 'Action-Queue.md').read_text(encoding='utf-8')
                decision_log = (companion / 'Decision-Log.md').read_text(encoding='utf-8')
                self.assertIn('benchmark tests for VFS', action_queue)
                self.assertIn('Architecture uses C++20', decision_log)


    def test_publish_health_summary_provenance_row(self):
        import json
        health = {'status': 'ok', 'error': None, 'last_success': '2026-09-25T10:00:00+03:00',
                  'last_attempt': '2026-09-25T10:00:00+03:00'}
        cases = [
            ({'status': 'ok', 'provenance': 'claude'}, '🟢', 'model (claude)'),
            ({'status': 'ok', 'provenance': 'offline'}, '🟡', 'çevrimdışı yedek'),
            ({'status': 'ok'}, '🟡', 'bilinmiyor'),
        ]
        for flush_state, status, detail in cases:
            with self.subTest(flush_state=flush_state):
                with tempfile.TemporaryDirectory() as folder:
                    root = Path(folder)
                    (root / '🎯 100-Command-Center').mkdir(parents=True)
                    state = root / '.claude/scripts/.state'
                    state.mkdir(parents=True)
                    (state / 'last-flush.json').write_text(json.dumps(flush_state), encoding='utf-8')
                    with patch.object(memory, 'VAULT', root):
                        memory.publish_health(state, health)
                    panel = (root / '🎯 100-Command-Center/Automation-Health.md').read_text(encoding='utf-8')
                    self.assertIn(f"| Özet kaynağı | {status} | özet kaynağı: {detail} |", panel)
                    self.assertNotIn('BAŞARISIZ', panel)

    def test_publish_health_provenance_missing_file(self):
        health = {'status': 'ok', 'error': None, 'last_success': '2026-09-25T10:00:00+03:00',
                  'last_attempt': '2026-09-25T10:00:00+03:00'}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / '🎯 100-Command-Center').mkdir(parents=True)
            state = root / '.claude/scripts/.state'
            state.mkdir(parents=True)
            with patch.object(memory, 'VAULT', root):
                memory.publish_health(state, health)
            panel = (root / '🎯 100-Command-Center/Automation-Health.md').read_text(encoding='utf-8')
            self.assertIn('| Özet kaynağı | 🟡 | özet kaynağı: bilinmiyor |', panel)


    def test_publish_health_injection_meter_states(self):
        import json
        health = {'status': 'ok', 'error': None, 'last_success': '2026-09-25T10:00:00+03:00',
                  'last_attempt': '2026-09-25T10:00:00+03:00'}
        cases = [
            (None, '| Enjeksiyon | 🟡 | henüz enjeksiyon ölçümü yok |', False),
            ({'total': 8000, 'truncated': 0}, '| Enjeksiyon | 🟢 | toplam 8000 karakter; kesinti: yok |', False),
            ({'total': 14000, 'truncated': 1}, '| Enjeksiyon | 🟡 | toplam 14000 karakter; kesinti: var |', False),
            ({'total': 20000, 'truncated': 0}, '| Enjeksiyon | 🔴 | toplam 20000 karakter; kesinti: yok (bütçe aşımı) |', True),
            ({'total': 16001, 'truncated': 0}, '| Enjeksiyon | 🔴 | toplam 16001 karakter; kesinti: yok (bütçe aşımı) |', True),
            ({'total': 150, 'truncated': 1}, '| Enjeksiyon | 🔴 | toplam 150 karakter; kesinti: var (kırpma-diagnostiği, bağlam bozuk) |', True),
            ({'total': 16000, 'truncated': 1}, '| Enjeksiyon | 🟡 | toplam 16000 karakter; kesinti: var |', False),
        ]
        for meter, expected_row, expect_red in cases:
            with self.subTest(meter=meter):
                with tempfile.TemporaryDirectory() as folder:
                    root = Path(folder)
                    (root / '🎯 100-Command-Center').mkdir(parents=True)
                    state = root / '.claude/scripts/.state'
                    state.mkdir(parents=True)
                    if meter is not None:
                        meter = {**meter, 'generated': dt.datetime.now(dt.timezone.utc).isoformat()}
                        (state / 'injection-meter.json').write_text(json.dumps(meter), encoding='utf-8')
                    with patch.object(memory, 'VAULT', root):
                        memory.publish_health(state, health)
                    panel = (root / '🎯 100-Command-Center/Automation-Health.md').read_text(encoding='utf-8')
                    if meter is not None:
                        expected_row = expected_row[:-2] + '; olcum: ' + meter['generated'][:19] + ' |'
                    self.assertIn(expected_row, panel)
                    self.assertEqual('OTOMASYON ARIZASI' in panel, expect_red)

    def test_legacy_meter_without_time_cannot_show_green(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);state=root/'.claude/scripts/.state';state.mkdir(parents=True)
            (state/'injection-meter.json').write_text(json.dumps({'total':1515,'truncated':0}))
            with patch.object(memory,'VAULT',root):
                memory.publish_health(state,{'status':'ok','last_attempt':dt.datetime.now(dt.timezone.utc).isoformat()})
            panel=(root/'🎯 100-Command-Center/Automation-Health.md').read_text()
            self.assertIn('| Enjeksiyon | 🟡 |',panel)
            self.assertIn('olcum zamani bilinmiyor',panel)


    def test_briefing_mirror_survives_maintain(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            daily = root / 'daily'
            daily.mkdir()
            (daily / '2026-09-06.md').write_text('## Yapılacaklar\n- Gorev\n', encoding='utf-8')
            companion = root / 'companion'
            status = root / 'status.md'
            status.write_text('# Otomatik Beyin Durumu\n\n## Brifing aynası\n\n- 2026-09-25 09:00 brifing: test (gosterildi)\n', encoding='utf-8')
            with patch.multiple(memory, VAULT=root, DAILY=daily, COMPANION=companion, DASHBOARD=status):
                memory.maintain()
                content = status.read_text(encoding='utf-8')
                self.assertIn('## Brifing aynası', content)
                self.assertIn('2026-09-25 09:00 brifing: test (gosterildi)', content)
                self.assertIn('Açık görev: **1**', content)

    def test_detect_concept_candidates_three_similar_yields_one(self):
        decisions = [
            {'id': 'a1', 'display_text': 'Rowl Engine IPC mimarisi kullanılacak karar alındı'},
            {'id': 'a2', 'display_text': 'Rowl Engine IPC mimarisi kullanılacak karar onaylandı'},
            {'id': 'a3', 'display_text': 'Rowl Engine IPC mimarisi kullanılacak karar uygulandı'},
        ]
        candidates = memory.detect_concept_candidates(decisions)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]['uye_sayisi'], 3)
        self.assertEqual(set(candidates[0]['members']), {'a1', 'a2', 'a3'})

    def test_detect_concept_candidates_two_similar_yields_none(self):
        decisions = [
            {'id': 'a1', 'display_text': 'Rowl Engine IPC mimarisi kullanılacak karar alındı'},
            {'id': 'a2', 'display_text': 'Rowl Engine IPC mimarisi kullanılacak karar onaylandı'},
            {'id': 'b1', 'display_text': 'Sabah brifing bildirimi gösterilecek'},
        ]
        self.assertEqual(memory.detect_concept_candidates(decisions), [])

    def test_detect_concept_candidates_ignores_noise(self):
        decisions = [
            {'id': 'n1', 'display_text': 'Yok'},
            {'id': 'n2', 'display_text': 'tamam'},
            {'id': 'n3', 'display_text': ''},
            {'id': 'a1', 'display_text': 'Rowl Engine IPC mimarisi kullanılacak karar alındı'},
            {'id': 'a2', 'display_text': 'Rowl Engine IPC mimarisi kullanılacak karar onaylandı'},
        ]
        self.assertEqual(memory.detect_concept_candidates(decisions), [])

    def test_concept_queue_roundtrip(self):
        import json
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            candidates = [{'members': ['a1', 'a2', 'a3'], 'ornek': 'ornek karar metni', 'uye_sayisi': 3}]
            saved = memory.save_concept_queue(state, candidates)
            self.assertEqual(saved['candidates'], 1)
            loaded = memory.load_concept_queue(state)
            self.assertEqual(loaded['queue'], candidates)
            rendered = memory.render_concept_queue(candidates)
            self.assertIn('3 karar', rendered)
            self.assertIn('ornek karar metni', rendered)
            empty_rendered = memory.render_concept_queue([])
            self.assertIn('Bekleyen kavram adayi yok', empty_rendered)

    def test_should_curate_gate(self):
        monday = dt.date(2026, 9, 28)
        self.assertEqual(monday.weekday(), 0)
        opened, _ = memory.should_curate(monday, '2026-09-28')
        self.assertTrue(opened)
        friday = dt.date(2026, 9, 25)
        opened, _ = memory.should_curate(friday, None)
        self.assertTrue(opened)
        opened, _ = memory.should_curate(friday, 'bozuk-tarih')
        self.assertTrue(opened)
        opened, reason = memory.should_curate(friday, '2026-09-18')
        self.assertTrue(opened)
        self.assertIn('7 gun', reason)
        opened, _ = memory.should_curate(friday, '2026-09-24')
        self.assertFalse(opened)
        opened, _ = memory.should_curate(friday, '2026-09-19')
        self.assertFalse(opened)

    def test_curate_queues_quarantine_paths(self):
        records = {
            't1': {'id': 't1', 'kind': 'tasks', 'display_text': 'Bu gorev yapilacak mi?'},
            'd1': {'id': 'd1', 'kind': 'decisions', 'display_text': 'Su karar mi acaba?'},
            'l1': {'id': 'l1', 'kind': 'loops', 'display_text': 'Sabah brifing kaydi arsivlendi'},
            'e1': {'id': 'e1', 'kind': 'tasks', 'display_text': ''},
            'ok1': {'id': 'ok1', 'kind': 'tasks', 'display_text': 'Derleyici kuyrugu eklenecek'},
            'ok2': {'id': 'ok2', 'kind': 'loops', 'display_text': 'Bildirim neden gosterilmedi?'},
        }
        result = memory.curate_queues(records)
        flagged = {identity for identity, _, _ in result['karantina']}
        self.assertIn('t1', flagged)
        self.assertIn('d1', flagged)
        self.assertIn('l1', flagged)
        self.assertIn('e1', flagged)
        self.assertNotIn('ok1', flagged)
        self.assertNotIn('ok2', flagged)
        self.assertEqual(result['arsivlenen'], [])
        self.assertEqual(result['birlestirme_onerisi'], [])

    def test_sweep_stale_queue_flags_old_open_items(self):
        today = dt.date(2026, 9, 25)
        old = (today - dt.timedelta(days=20)).isoformat()
        edge = (today - dt.timedelta(days=14)).isoformat()
        fresh = (today - dt.timedelta(days=3)).isoformat()
        with tempfile.TemporaryDirectory() as folder:
            queue = Path(folder) / 'Action-Queue.md'
            queue.write_text(
                '# Kuyruk\n\n'
                f'- [ ] bayat is — kaynak: `daily/{old}.md`\n'
                f'- [ ] sinir is — kaynak: `daily/{edge}.md`\n'
                f'- [ ] taze is — kaynak: `daily/{fresh}.md`\n'
                f'- [x] bitmis is — kaynak: `daily/{old}.md`\n'
                '- [ ] tarihsiz is\n',
                encoding='utf-8',
            )
            sweep = memory.sweep_stale_queue(queue, today=today)
        self.assertEqual(sweep['acik'], 4)
        self.assertEqual(len(sweep['bayat']), 1)
        self.assertEqual(sweep['bayat'][0]['yas_gun'], 20)
        self.assertIn('bayat is', sweep['bayat'][0]['metin'])
        self.assertEqual(len(sweep['tarihsiz']), 1)

    def test_sweep_stale_queue_missing_file_noop(self):
        with tempfile.TemporaryDirectory() as folder:
            sweep = memory.sweep_stale_queue(Path(folder) / 'yok.md')
        self.assertEqual(sweep, {'bayat': [], 'tarihsiz': [], 'acik': 0, 'esik_gun': 14})

    def test_audit_concept_links_finds_isolated(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            concepts = root / 'knowledge' / 'concepts'
            connections = root / 'knowledge' / 'connections'
            concepts.mkdir(parents=True)
            connections.mkdir(parents=True)
            (concepts / 'a-kavrami.md').write_text('# A\n[[b-kavrami|B]] baglantisi\n', encoding='utf-8')
            (concepts / 'b-kavrami.md').write_text('# B\nsade icerik\n', encoding='utf-8')
            (concepts / 'c-kavrami.md').write_text('---\ncreated: 2026-09-24\n---\n# C\nkimse refere etmiyor\n', encoding='utf-8')
            (concepts / 'k-kavrami.md').write_text('---\ncreated: 2026-08-01\n---\n# K\neski yalniz kavram\n', encoding='utf-8')
            (connections / 'a-kavrami--b-kavrami.md').write_text('[[a-kavrami|A]] ile [[b-kavrami|B]]\n', encoding='utf-8')
            audit = memory.audit_concept_links(root, today=dt.date(2026, 9, 25))
        self.assertEqual(audit['toplam'], 4)
        self.assertEqual(audit['baglanti_dosyasi'], 1)
        self.assertEqual(sorted(audit['yalitilmis']), ['c-kavrami', 'k-kavrami'])
        self.assertEqual(audit['yeni'], ['c-kavrami'])
        self.assertEqual(audit['kronik'], ['k-kavrami'])

    def test_audit_concept_links_missing_dirs_noop(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(memory.audit_concept_links(Path(folder)),
                             {'toplam': 0, 'baglanti_dosyasi': 0, 'yalitilmis': [], 'yeni': [], 'kronik': []})

    def test_build_review_renders_concept_audit(self):
        audit = {'toplam': 4, 'baglanti_dosyasi': 1, 'yalitilmis': ['c-kavrami', 'k-kavrami'],
                 'yeni': ['c-kavrami'], 'kronik': ['k-kavrami']}
        text = memory.build_review([], [], [], [], {'karantina': []}, True, 'Pazartesi', concept_audit=audit)
        self.assertIn('Kavram Bağlantı Denetimi', text)
        self.assertIn('`c-kavrami`', text)
        self.assertIn('Kronik', text)
        legacy = memory.build_review([], [], [], [], {'karantina': []}, False, 'kapali')
        self.assertIn('Denetim verisi yok', legacy)

    def test_build_review_renders_queue_sweep(self):
        curation = {'karantina': [], 'arsivlenen': [], 'birlestirme_onerisi': [],
                    'bayat_kuyruk': {'bayat': [{'metin': 'eski is', 'yas_gun': 20, 'kaynak': '2026-09-05'}],
                                     'tarihsiz': ['tarihsiz is'], 'acik': 5, 'esik_gun': 14}}
        text = memory.build_review([], [], [], [], curation, True, 'Pazartesi')
        self.assertIn('Kaynak Tarihine Göre Açık Görevler', text)
        self.assertIn('**[20 gün]** eski is', text)
        self.assertIn('Tarihsiz madde', text)
        legacy = memory.build_review([], [], [], [], {'karantina': [], 'arsivlenen': [], 'birlestirme_onerisi': []}, False, 'kapali')
        self.assertIn('Kaynak tarihi eşiğini aşan açık görev yok', legacy)

    def test_publish_health_restore_row_states(self):
        import json
        health = {'status': 'ok', 'error': None, 'last_success': '2026-09-25T10:00:00+03:00',
                  'last_attempt': '2026-09-25T10:00:00+03:00'}
        now = dt.datetime.now().astimezone()
        fresh = (now - dt.timedelta(days=2)).isoformat(timespec='seconds')
        stale = (now - dt.timedelta(days=40)).isoformat(timespec='seconds')
        cases = [
            (None, '| Kuru-restore | 🟡 | henuz kuru-restore kaniti yok |'),
            ({'ts': fresh, 'archive': 'brain-test.zip', 'files': 5, 'ok': True},
             '| Kuru-restore | 🟡 | tarihsel kuru-restore kaydı var; güncel arşiv yok |'),
            ({'ts': stale, 'archive': 'brain-test.zip', 'files': 5, 'ok': True},
             '| Kuru-restore | 🟡 | kuru-restore kaniti bayat veya basarisiz |'),
            ({'ts': fresh, 'archive': 'brain-test.zip', 'files': 0, 'ok': False},
             '| Kuru-restore | 🟡 | kuru-restore kaniti bayat veya basarisiz |'),
        ]
        for payload, expected in cases:
            with self.subTest(payload=payload):
                with tempfile.TemporaryDirectory() as folder:
                    root = Path(folder)
                    (root / '🎯 100-Command-Center').mkdir(parents=True)
                    state = root / '.claude/scripts/.state'
                    state.mkdir(parents=True)
                    if payload is not None:
                        (state / 'restore-test.json').write_text(json.dumps(payload), encoding='utf-8')
                    with patch.object(memory, 'VAULT', root):
                        memory.publish_health(state, health)
                    panel = (root / '🎯 100-Command-Center/Automation-Health.md').read_text(encoding='utf-8')
                    self.assertIn(expected, panel)

    def test_should_refresh_restore_proof_gate(self):
        import json
        now = dt.datetime.now().astimezone()
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            self.assertTrue(memory.should_refresh_restore_proof(state))
            (state / 'restore-test.json').write_text('bozuk', encoding='utf-8')
            self.assertTrue(memory.should_refresh_restore_proof(state))
            fresh = (now - dt.timedelta(days=2)).isoformat(timespec='seconds')
            (state / 'restore-test.json').write_text(
                json.dumps({'ts': fresh, 'archive': 'b.zip', 'files': 1, 'ok': False}), encoding='utf-8')
            self.assertTrue(memory.should_refresh_restore_proof(state))
            (state / 'restore-test.json').write_text(
                json.dumps({'ts': fresh, 'archive': 'b.zip', 'files': 1, 'ok': True}), encoding='utf-8')
            self.assertFalse(memory.should_refresh_restore_proof(state))
            old = (now - dt.timedelta(days=30)).isoformat(timespec='seconds')
            (state / 'restore-test.json').write_text(
                json.dumps({'ts': old, 'archive': 'b.zip', 'files': 1, 'ok': True}), encoding='utf-8')
            self.assertTrue(memory.should_refresh_restore_proof(state))
            recent = (now - dt.timedelta(days=29)).isoformat(timespec='seconds')
            (state / 'restore-test.json').write_text(
                json.dumps({'ts': recent, 'archive': 'b.zip', 'files': 1, 'ok': True}), encoding='utf-8')
            self.assertFalse(memory.should_refresh_restore_proof(state))

    def test_should_refresh_restore_proof_detects_new_archive_or_sha_mismatch(self):
        import hashlib
        import os
        import zipfile
        now = dt.datetime.now().astimezone()
        fresh = (now - dt.timedelta(days=1)).isoformat(timespec='seconds')
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / 'vault'
            state = root / '.claude' / 'scripts' / '.state'
            state.mkdir(parents=True)
            backup_dir = root.parent / 'second-brain-backups'
            backup_dir.mkdir()
            older = backup_dir / 'brain-20261101-210000-old.zip'
            newer = backup_dir / 'brain-20261201-210000-new.zip'
            for path, payload in ((older, b'old'), (newer, b'new')):
                with zipfile.ZipFile(path, 'w') as zf:
                    zf.writestr('files/a.md', payload)
            now_ts = dt.datetime.now(dt.timezone.utc).timestamp()
            os.utime(older, (now_ts - 7200, now_ts - 7200))
            os.utime(newer, (now_ts - 3600, now_ts - 3600))
            newer_sha = hashlib.sha256(newer.read_bytes()).hexdigest()

            (state / 'restore-test.json').write_text(
                json.dumps({'ts': fresh, 'archive': older.name,
                            'archive_sha256': hashlib.sha256(older.read_bytes()).hexdigest(),
                            'files': 1, 'ok': True}), encoding='utf-8')
            self.assertTrue(memory.should_refresh_restore_proof(state))

            (state / 'restore-test.json').write_text(
                json.dumps({'ts': fresh, 'archive': newer.name,
                            'archive_sha256': '0' * 64,
                            'files': 1, 'ok': True}), encoding='utf-8')
            self.assertTrue(memory.should_refresh_restore_proof(state))

            (state / 'restore-test.json').write_text(
                json.dumps({'ts': fresh, 'archive': newer.name,
                            'archive_sha256': newer_sha,
                            'files': 1, 'ok': True}), encoding='utf-8')
            self.assertFalse(memory.should_refresh_restore_proof(state))

    def test_maintain_auto_proof_does_not_fail_without_backups(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            daily = root / 'daily'
            daily.mkdir()
            (daily / '2026-09-06.md').write_text('## Yapılacaklar\n- Gorev\n', encoding='utf-8')
            companion = root / 'companion'
            with patch.multiple(memory, VAULT=root, DAILY=daily, COMPANION=companion, DASHBOARD=root / 'status.md'):
                memory.maintain()
                proof = root / '.claude/scripts/.state/restore-test.json'
                self.assertTrue(proof.is_file())
        import json
        health = {'status': 'ok', 'error': None, 'last_success': '2026-09-25T10:00:00+03:00',
                  'last_attempt': '2026-09-25T10:00:00+03:00'}
        now = dt.datetime.now().astimezone()
        fresh = (now - dt.timedelta(days=2)).isoformat(timespec='seconds')
        stale = (now - dt.timedelta(days=40)).isoformat(timespec='seconds')
        cases = [
            (None, '| Kuru-restore | 🟡 | henuz kuru-restore kaniti yok |'),
            ({'ts': fresh, 'archive': 'brain-test.zip', 'files': 5, 'ok': True},
             '| Kuru-restore | 🟡 | tarihsel kuru-restore kaydı var; güncel arşiv yok |'),
            ({'ts': stale, 'archive': 'brain-test.zip', 'files': 5, 'ok': True},
             '| Kuru-restore | 🟡 | kuru-restore kaniti bayat veya basarisiz |'),
            ({'ts': fresh, 'archive': 'brain-test.zip', 'files': 0, 'ok': False},
             '| Kuru-restore | 🟡 | kuru-restore kaniti bayat veya basarisiz |'),
        ]
        for payload, expected in cases:
            with self.subTest(payload=payload):
                with tempfile.TemporaryDirectory() as folder:
                    root = Path(folder)
                    (root / '🎯 100-Command-Center').mkdir(parents=True)
                    state = root / '.claude/scripts/.state'
                    state.mkdir(parents=True)
                    if payload is not None:
                        (state / 'restore-test.json').write_text(json.dumps(payload), encoding='utf-8')
                    with patch.object(memory, 'VAULT', root):
                        memory.publish_health(state, health)
                    panel = (root / '🎯 100-Command-Center/Automation-Health.md').read_text(encoding='utf-8')
                    self.assertIn(expected, panel)

    def test_build_review_includes_kurasyon_section(self):
        curation = {'karantina': [('t1', 'tasks', 'soru cumlesi yanlis sinifta')],
                    'arsivlenen': [], 'birlestirme_onerisi': []}
        text = memory.build_review([], [], [], [], curation, True, 'Pazartesi')
        self.assertIn('## Kurasyon', text)
        self.assertIn('açık', text)
        self.assertIn('Pazartesi', text)
        self.assertIn('t1', text)
        closed = memory.build_review([], [], [], [], {'karantina': [], 'arsivlenen': [], 'birlestirme_onerisi': []}, False, '7 gun dolmadi')
        self.assertIn('## Kurasyon', closed)
        self.assertIn('kapalı', closed)
        self.assertIn('Karantinaya alınan kayıt yok', closed)


class RemoteSyncTests(unittest.TestCase):
    @staticmethod
    def _git(repo, *args):
        result = subprocess.run(
            ['git', '-c', 'user.email=t@t', '-c', 'user.name=t'] + list(args),
            cwd=repo, capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, result.stderr
        return result.stdout

    def _repo_with_origin(self, folder):
        repo = Path(folder) / 'repo'
        bare = Path(folder) / 'origin.git'
        repo.mkdir()
        self._git(repo, 'init', '-b', 'main')
        (repo / 'not.md').write_text('v1', encoding='utf-8')
        self._git(repo, 'add', 'not.md')
        self._git(repo, 'commit', '-m', 'ilk')
        self._git(bare.parent, 'init', '--bare', str(bare))
        self._git(repo, 'remote', 'add', 'origin', str(bare))
        self._git(repo, 'push', '-u', 'origin', 'main')
        return repo

    def test_row_mapping(self):
        self.assertEqual(memory.remote_sync_row({'unpushed': 0, 'untracked': 0, 'error': None}),
                         ('🟢', 'yerel upstream ile esit; calisma agaci temiz (canli uzak kontrol yok)'))
        self.assertEqual(memory.remote_sync_row({'unpushed': 2, 'untracked': 1, 'error': None})[0], '🟡')
        status, detail = memory.remote_sync_row({'unpushed': 0, 'untracked': 0, 'error': 'git-erisilemedi'})
        self.assertEqual(status, '🟡')
        self.assertIn('git-erisilemedi', detail)

    def test_counts_unpushed_and_untracked(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = self._repo_with_origin(folder)
            (repo / 'not.md').write_text('v2', encoding='utf-8')
            self._git(repo, 'commit', '-am', 'ikinci')
            (repo / 'yeni.md').write_text('taslak', encoding='utf-8')
            result = memory.check_remote_sync(repo)
            self.assertIsNone(result['error'])
            self.assertEqual(result['unpushed'], 1)
            self.assertEqual(result['untracked'], 1)

    def test_dirty_tracked_files_and_rename_are_counted_without_path_double_count(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = self._repo_with_origin(folder)
            (repo / 'not.md').write_text('dirty')
            self.assertEqual(memory.check_remote_sync(repo)['modified'], 1)
            self._git(repo, 'mv', 'not.md', 'yeni isim.md')
            self.assertEqual(memory.check_remote_sync(repo)['modified'], 1)
            self.assertEqual(memory.check_remote_sync(repo)['untracked'], 0)
            self.assertEqual(memory.remote_sync_row(memory.check_remote_sync(repo))[0], '🟡')

    def test_no_upstream_reports_error(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder) / 'repo'
            repo.mkdir()
            self._git(repo, 'init', '-b', 'main')
            (repo / 'not.md').write_text('v1', encoding='utf-8')
            self._git(repo, 'add', 'not.md')
            self._git(repo, 'commit', '-m', 'ilk')
            (repo / 'taslak.md').write_text('x', encoding='utf-8')
            result = memory.check_remote_sync(repo)
            self.assertEqual(result['error'], 'upstream-yok')
            self.assertEqual(result['untracked'], 1)


    def test_gate_open_runs_sweep_end_to_end(self):
        """Kapı açıkken bakım gerçekten tarar, bölüm Review'a düşer."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            daily = root / 'daily'
            daily.mkdir()
            (daily / '2026-01-01.md').write_text('## Yapılacaklar\n- Eski gorev\n', encoding='utf-8')
            companion = root / 'companion'
            companion.mkdir()
            (root / 'knowledge').mkdir()
            (root / '.claude' / 'scripts' / '.state').mkdir(parents=True)
            with patch.multiple(memory, VAULT=root, DAILY=daily, COMPANION=companion,
                                DASHBOARD=root / 'status.md'):
                memory._maintain_locked()
            review = (companion / 'Memory-Review.md').read_text(encoding='utf-8')
            self.assertIn('## 🧹 Kaynak Tarihine Göre Açık Görevler', review)
            self.assertIn('Eski gorev', review)
            self.assertNotIn('Kaynak tarihi eşiğini aşan açık görev yok', review)


class ScoreGateTests(unittest.TestCase):
    """Puanlama 15 dakikalik bakimda her turda degil, haftada bir calisir."""

    def _state(self, folder, payload):
        root = Path(folder)
        (root / '.claude' / 'scripts' / '.state').mkdir(parents=True)
        (root / '.claude' / 'scripts' / '.state' / 'score-state.json').write_text(
            json.dumps(payload), encoding='utf-8')
        return root

    def test_first_run_always_scores(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / '.claude' / 'scripts' / '.state'
            self.assertTrue(memory.should_score(state))

    def test_fresh_score_is_skipped(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._state(folder, {'generated': dt.datetime.now().astimezone().isoformat()})
            state = root / '.claude' / 'scripts' / '.state'
            self.assertFalse(memory.should_score(state))

    def test_stale_score_triggers_rescore(self):
        with tempfile.TemporaryDirectory() as folder:
            old = (dt.datetime.now().astimezone() - dt.timedelta(days=9)).isoformat()
            root = self._state(folder, {'generated': old})
            state = root / '.claude' / 'scripts' / '.state'
            self.assertTrue(memory.should_score(state))

    def test_corrupt_score_state_triggers_rescore(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / '.claude' / 'scripts' / '.state').mkdir(parents=True)
            (root / '.claude' / 'scripts' / '.state' / 'score-state.json').write_text(
                'bozuk json', encoding='utf-8')
            self.assertTrue(memory.should_score(root / '.claude' / 'scripts' / '.state'))

    def test_newer_test_acceptance_triggers_rescore_before_7_days(self):
        now = dt.datetime.now().astimezone()
        score_ts = (now - dt.timedelta(hours=2)).isoformat()
        with tempfile.TemporaryDirectory() as folder:
            root = self._state(folder, {'generated': score_ts})
            state = root / '.claude' / 'scripts' / '.state'
            acc_path = state / 'test-acceptance.json'
            acc_path.write_text(json.dumps({
                'generated': (now - dt.timedelta(hours=3)).isoformat(),
            }), encoding='utf-8')
            self.assertFalse(memory.should_score(state))

            newer_utc = (now - dt.timedelta(hours=1)).astimezone(dt.timezone.utc).isoformat()
            acc_path.write_text(json.dumps({'generated': newer_utc}), encoding='utf-8')
            self.assertTrue(memory.should_score(state))

            acc_path.write_text('bozuk json', encoding='utf-8')
            self.assertFalse(memory.should_score(state))

    def test_maintenance_writes_score_row_even_without_rescore(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            daily = root / 'daily'
            daily.mkdir()
            (daily / '2026-09-06.md').write_text('## Yapılacaklar\n- Bir is\n', encoding='utf-8')
            companion = root / 'companion'
            stamp = dt.datetime.now().astimezone().isoformat()
            self._state(folder, {'generated': stamp, 'overall': 8.0,
                                 'layers': {'L1': 8}, 'blocking': [], 'failing': []})
            original = memory.SCORE_STATE_PATH
            with patch.multiple(memory, VAULT=root, DAILY=daily, COMPANION=companion,
                                DASHBOARD=root / 'status.md',
                                SCORE_STATE_PATH=root / '.claude' / 'scripts' / '.state' / 'score-state.json'):
                memory.publish_health(root / '.claude' / 'scripts' / '.state',
                                     {'status': 'ok', 'last_success': stamp,
                                      'last_attempt': stamp, 'error': None})
            try:
                panel = (root / '🎯 100-Command-Center' / 'Automation-Health.md').read_text()
                self.assertIn('Puanlama', panel)
                self.assertIn('8.0/10', panel)
            finally:
                memory.SCORE_STATE_PATH = original


class RewrittenTaskTests(unittest.TestCase):
    """Yeniden yazilan gorev yeni kayit acmamali, hayalet de kalmamali.

    Kimlik tam metin karmasiyla kuruluyor. Ayni goreve ek not tasindiginda
    metin degistigi icin yeni kayit aciliyor ve eskisi günlükte olmadigi
    halde kayit defterinde sonsuza dek kaliyordu; kuyrukta iki satir olusuyor
    (MS-4/5/6 ve Rowl 1.0 gecis, 2026-09-26'da olculdu).
    """

    def _rec(self, ident, text, kind='tasks', checked=False, present=True):
        return ident, {'id': ident, 'kind': kind, 'text': text,
                       'checked': checked, 'source_present': present}

    def test_finds_rewrite_when_exact_text_has_no_record(self):
        records = dict([self._rec('a', 'MS-4 için hazırlık: kirli-kare optimizasyonu.')])
        found = memory.find_rewritten_identity(
            records, 'tasks',
            'MS-4 için hazırlık: kirli-kare optimizasyonu. [beklemede: Threads.md]')
        self.assertEqual(found, 'a')

    def test_ambiguous_candidates_open_a_new_record(self):
        """Iki kardes aday varsa karar verilmez; belirsizlikte birlestirme yanlis olur.

        Kardes olmalilar: biri digerinin alt kumesi degil, ikisi de yeni
        metnin alt kumesi. Aksi halde ic ice geccis bir aday sayilir.
        """
        records = dict([
            self._rec('a', 'MS-4 için hazırlık: kirli-kare çalışması.'),
            self._rec('b', 'MS-4 için hazırlık: boşta timer uyutma.'),
        ])
        self.assertIsNone(memory.find_rewritten_identity(
            records, 'tasks',
            'MS-4 için hazırlık: kirli-kare çalışması ve boşta timer uyutma.'))

    def test_nested_candidates_are_not_ambiguous(self):
        """Ic ice gecen bir aday zinciri belirsizlik degildir; en kucuk olur."""
        records = dict([
            self._rec('a', 'MS-4 için hazırlık: kirli-kare.'),
            self._rec('b', 'MS-4 için hazırlık: kirli-kare. [beklemede: x]'),
        ])
        self.assertEqual(memory.find_rewritten_identity(
            records, 'tasks', 'MS-4 için hazırlık: kirli-kare. [beklemede: y]'), 'a')

    def test_digit_neighbours_are_never_merged(self):
        """MS-5 ve MS-6 tek rakamda ayrilir; 0.94 kapsama cifti birlestirirdi.

        Gercek metinler kullanilir: kisa bir test cumlesi 0.86 cikarir ve
        esigi 0.9'a gevsetmeyi yakalayamaz. Bu yuzden olcum 0.94'tu ve
        esik 1.0'da tutulur. Test, esigin gevsetilmesini durdurur.
        """
        real = ('MS-5 için Muse yönlendirmesi. [beklemede: `Threads.md` — System Monitor '
                'CLI (sysmon) **Paused**; parçacık yeniden açılınca devam]')
        other = real.replace('MS-5', 'MS-6')
        records = dict([self._rec('a', real)])
        self.assertIsNone(memory.find_rewritten_identity(records, 'tasks', other))
        # Esigin 1.0'dan gevsetilmesi bu cifti birlestirirdi.
        words_a = set(memory.re.findall(r'\w+', memory.key(real)))
        words_b = set(memory.re.findall(r'\w+', memory.key(other)))
        self.assertGreater(len(words_a & words_b) / min(len(words_a), len(words_b)), 0.9)

    def test_short_text_is_never_matched(self):
        records = dict([self._rec('a', 'tamam')])
        self.assertIsNone(memory.find_rewritten_identity(records, 'tasks', 'tamam ve bitti'))

    def test_prunes_open_absent_covered_phantom(self):
        records = dict([
            self._rec('old', 'MS-4 için hazırlık: kirli-kare optimizasyonu.', present=False),
            self._rec('new', 'MS-4 için hazırlık: kirli-kare optimizasyonu. [beklemede: x]'),
        ])
        removed = memory.prune_superseded_tasks(records)
        self.assertEqual(removed, ['old'])
        self.assertEqual(sorted(records), ['new', 'old'])
        self.assertTrue(records['old']['retired'])
        self.assertEqual(records['old']['superseded_by'], 'new')
        self.assertEqual(memory.prune_superseded_tasks(records), [])

    def test_keeps_closed_phantom(self):
        """Kapali kaydin hayaleti kapanis tarihcesidir; atilmaz."""
        records = dict([
            self._rec('old', 'Faz 4.5 / Dilim 1 uygulaması.', checked=True, present=False),
            self._rec('new', 'Faz 4.5 / Dilim 1 uygulaması. [kapandı: yeşil]'),
        ])
        self.assertEqual(memory.prune_superseded_tasks(records), [])
        self.assertEqual(sorted(records), ['new', 'old'])

    def test_keeps_phantom_when_coverer_is_also_absent(self):
        """Iki metin de kaynaktan gittiyse hicbir sey atilmaz."""
        records = dict([
            self._rec('old', 'eski görev metni burada', present=False),
            self._rec('new', 'eski görev metni burada [ek not]', present=False),
        ])
        self.assertEqual(memory.prune_superseded_tasks(records), [])

    def test_keeps_uncovered_phantom(self):
        """Kapsayan canli madde yoksa atma; bu veri kaybi olurdu."""
        records = dict([
            self._rec('old', 'kaybolmus ama tekil bir madde', present=False),
            self._rec('new', 'tamamen farkli bir canli madde', present=True),
        ])
        self.assertEqual(memory.prune_superseded_tasks(records), [])
        self.assertEqual(sorted(records), ['new', 'old'])

    def test_ignores_other_kinds(self):
        records = dict([
            self._rec('d', 'bir karar metni', kind='decisions', present=False),
            self._rec('d2', 'bir karar metni [ek not]', kind='decisions'),
        ])
        self.assertEqual(memory.prune_superseded_tasks(records), [])


class BackupHealthTests(unittest.TestCase):
    def service_output(self, root, **changes):
        values = dict(LoadState='loaded', WorkingDirectory=str(root), ActiveState='inactive',
                      Result='success', ExecMainStatus='0', ExecMainStartTimestampMonotonic='1000')
        values.update(changes)
        return subprocess.CompletedProcess([], 0, '\n'.join(f'{k}={v}' for k, v in values.items()), '')

    def test_service_success_failure_and_incomplete_attempts(self):
        root = Path('/fixture-vault')
        cases = [({}, '🟢'), ({'ActiveState': 'failed', 'Result': 'exit-code', 'ExecMainStatus': '1'}, '🔴'),
                 ({'Result': 'timeout'}, '🔴'), ({'ExecMainStatus': '1'}, '🔴'),
                 ({'ActiveState': 'active'}, '🟡'), ({'ExecMainStartTimestampMonotonic': '0'}, '🟢'),
                 ({'ExecMainStartTimestampMonotonic': '0', 'Result': '', 'ExecMainStatus': '-1'}, '🟡'),
                 ({'Result': ''}, '🟡'), ({'Result': 'unrecognized'}, '🟡'),
                 ({'ExecMainStatus': 'malformed'}, '🟡'), ({'LoadState': 'not-found'}, '🟡'),
                 ({'WorkingDirectory': '/another-vault', 'ActiveState': 'failed'}, '🟡'),
                 ({'WorkingDirectory': ''}, '🟡'), ({'WorkingDirectory': 'relative'}, '🟡')]
        for changes, expected in cases:
            with self.subTest(changes=changes), patch.object(memory.shutil, 'which', return_value='/bin/systemctl'), \
                    patch.object(memory.subprocess, 'run', return_value=self.service_output(root, **changes)) as run:
                self.assertEqual(memory.backup_service_health(root)[0], expected)
                self.assertEqual(run.call_args.kwargs['timeout'], 3)
                self.assertEqual(run.call_args.args[0][1:4], ['--user', 'show', 'ikinci-beyin-backup.service'])

    def test_missing_systemd_failed_query_and_timeout_are_unknown(self):
        root = Path('/fixture-vault')
        with patch.object(memory.shutil, 'which', return_value=None), patch.object(memory.subprocess, 'run') as run:
            self.assertEqual(memory.backup_service_health(root)[0], '🟡')
            run.assert_not_called()
        outcomes = [subprocess.CompletedProcess([], 1, '', 'private diagnostic'),
                    subprocess.CompletedProcess([], 0, 'malformed output', ''),
                    OSError('private diagnostic'), subprocess.TimeoutExpired('systemctl', 3)]
        for outcome in outcomes:
            with self.subTest(outcome=type(outcome).__name__), patch.object(memory.shutil, 'which', return_value='/bin/systemctl'), \
                    patch.object(memory.subprocess, 'run') as run:
                if isinstance(outcome, Exception):
                    run.side_effect = outcome
                else:
                    run.return_value = outcome
                icon, detail = memory.backup_service_health(root)
                self.assertEqual(icon, '🟡')
                self.assertNotIn('private diagnostic', detail)

    def panel(self, folder, age_hours=1, corrupt=False, service=None, named_age_hours=None, restore_archive=None, restore_sha='same'):
        import hashlib
        import os
        import zipfile
        root = Path(folder) / 'vault'
        root.mkdir()
        state = root / '.claude/scripts/.state'
        state.mkdir(parents=True)
        directory = root.parent / 'second-brain-backups'
        directory.mkdir()
        archive_name = 'brain-fixture.zip'
        if named_age_hours is not None:
            archive_date = dt.datetime.now() - dt.timedelta(hours=named_age_hours)
            archive_name = archive_date.strftime('brain-%Y%m%d-%H%M%S-fixture.zip')
        archive = directory / archive_name
        if corrupt:
            archive.write_bytes(b'broken ZIP')
        else:
            payload = b'fixture note'
            with zipfile.ZipFile(archive, 'w') as handle:
                handle.writestr('files/note.md', payload)
                handle.writestr('manifest.json', json.dumps({'version': 1,
                                'files': {'note.md': hashlib.sha256(payload).hexdigest()}}))
        stamp = dt.datetime.now(dt.timezone.utc).timestamp() - age_hours * 3600
        os.utime(archive, (stamp, stamp))
        if restore_archive is not None:
            (state / 'restore-test.json').write_text(json.dumps({
                'ts': dt.datetime.now(dt.timezone.utc).isoformat(),
                'archive': archive.name if restore_archive == 'same' else restore_archive,
                'files': 1, 'ok': True, 'archive_sha256':
                    hashlib.sha256(archive.read_bytes()).hexdigest() if restore_sha == 'same' else restore_sha}))
        result = service or self.service_output(root)
        with patch.multiple(memory, VAULT=root, DAILY=root / 'daily', SCORE_STATE_PATH=state / 'score-state.json'), \
                patch.object(memory, 'check_remote_sync', return_value={'status': 'unknown'}), \
                patch.object(memory.shutil, 'which', return_value='/bin/systemctl'), \
                patch.object(memory.subprocess, 'run', return_value=result):
            memory.publish_health(state, {'status': 'ok', 'last_attempt': dt.datetime.now(dt.timezone.utc).isoformat()})
        return root, (root / '🎯 100-Command-Center/Automation-Health.md').read_text()

    def test_old_valid_archive_with_failed_service_is_red_and_reaches_l5(self):
        import score
        for age in (1, 72):
            with self.subTest(age=age), tempfile.TemporaryDirectory() as folder:
                root = Path(folder) / 'vault'
                result = self.service_output(root, ActiveState='failed', Result='exit-code', ExecMainStatus='1')
                root, panel = self.panel(folder, age_hours=age, service=result)
                self.assertIn('| Yedek servisi | 🔴 | son yedek denemesi başarısız', panel)
                self.assertIn('arşiv bütünlüğü doğrulandı', panel)
                self.assertIn('son snapshot denemesi sonucu değildir', panel)
                self.assertIn('OTOMASYON ARIZASI', panel)
                with patch.object(score, 'COMMAND_CENTER', root / '🎯 100-Command-Center'):
                    failed_metric = score.metric_l5_health(root, 0)[0]
                # Changing only the service outcome removes exactly one red component.
                healthy_panel = panel.replace('| Yedek servisi | 🔴 |', '| Yedek servisi | 🟢 |')
                (root / '🎯 100-Command-Center/Automation-Health.md').write_text(healthy_panel)
                with patch.object(score, 'COMMAND_CENTER', root / '🎯 100-Command-Center'):
                    self.assertGreater(failed_metric, score.metric_l5_health(root, 0)[0])

    def test_archive_age_integrity_and_service_outcome_are_separate(self):
        cases = [(1, False, '🟢'), (72, False, '🟡'), (-1, False, '🟡'), (1, True, '🔴')]
        for age, corrupt, expected in cases:
            with self.subTest(age=age, corrupt=corrupt), tempfile.TemporaryDirectory() as folder:
                _, panel = self.panel(folder, age_hours=age, corrupt=corrupt)
                self.assertIn(f'| Yerel yedek | {expected} |', panel)
                self.assertIn('| Yedek servisi | 🟢 | son servis denemesi başarılı', panel)
                if age > 48:
                    self.assertIn('bayat (48 saat sınırı)', panel)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / 'vault'
            _, panel = self.panel(folder, service=self.service_output(root, WorkingDirectory='/live-vault'))
            self.assertIn('| Yerel yedek | 🟢 |', panel)
            self.assertIn('| Yedek servisi | 🟡 | bilinmiyor; servis bu kasaya bağlı değil', panel)

    def test_touched_archive_keeps_named_age_and_restore_is_archive_scoped(self):
        with tempfile.TemporaryDirectory() as folder:
            _, panel = self.panel(folder, age_hours=1, named_age_hours=72)
            self.assertIn('| Yerel yedek | 🟡 |', panel)
            self.assertIn('bayat (48 saat sınırı)', panel)
        for archive, expected in [('same', '🟢'), ('brain-older.zip', '🟡')]:
            with self.subTest(archive=archive), tempfile.TemporaryDirectory() as folder:
                _, panel = self.panel(folder, restore_archive=archive)
                self.assertIn(f'| Kuru-restore | {expected} |', panel)
                if archive != 'same':
                    self.assertIn('son arşiv için kabul yok', panel)

    def test_restore_same_filename_with_wrong_sha_is_not_current_acceptance(self):
        with tempfile.TemporaryDirectory() as folder:
            _, panel = self.panel(folder, restore_archive='same', restore_sha='0' * 64)
            self.assertIn('| Kuru-restore | 🟡 | kuru-restore başka arşiv baytlarına ait', panel)

    def test_restore_missing_sha_is_unknown(self):
        with tempfile.TemporaryDirectory() as folder:
            _, panel = self.panel(folder, restore_archive='same', restore_sha=None)
            self.assertIn('| Kuru-restore | 🟡 | kuru-restore arşiv SHA kanıtı yok', panel)

    def test_reboot_monotonic_zero_with_success_or_fresh_archive(self):
        import os
        import zipfile
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / 'vault'
            root.mkdir()
            backup_dir = root.parent / 'second-brain-backups'
            backup_dir.mkdir()
            archive_dt = dt.datetime.now() - dt.timedelta(hours=5)
            archive = backup_dir / archive_dt.strftime('brain-%Y%m%d-%H%M%S-boot.zip')
            with zipfile.ZipFile(archive, 'w') as zf:
                zf.writestr('files/note.md', b'x')
            stamp = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=5)).timestamp()
            os.utime(archive, (stamp, stamp))

            for changes, expected_icon in (
                ({'ExecMainStartTimestampMonotonic': '0', 'Result': 'success', 'ExecMainStatus': '0'}, '🟢'),
                ({'ExecMainStartTimestampMonotonic': '0', 'Result': '', 'ExecMainStatus': '-1'}, '🟢'),
                ({'ActiveState': 'failed', 'Result': 'exit-code', 'ExecMainStatus': '1'}, '🔴'),
            ):
                with self.subTest(changes=changes), \
                        patch.object(memory.shutil, 'which', return_value='/bin/systemctl'), \
                        patch.object(memory.subprocess, 'run', return_value=self.service_output(root, **changes)):
                    icon, detail = memory.backup_service_health(root)
                    self.assertEqual(icon, expected_icon)
                    if expected_icon == '🟢':
                        self.assertIn(archive.name, detail)
                        self.assertIn('saat', detail)

            stale_dt = dt.datetime.now() - dt.timedelta(hours=40)
            stale_archive = backup_dir / stale_dt.strftime('brain-%Y%m%d-%H%M%S-old.zip')
            archive.rename(stale_archive)
            stale_stamp = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=40)).timestamp()
            os.utime(stale_archive, (stale_stamp, stale_stamp))
            with patch.object(memory.shutil, 'which', return_value='/bin/systemctl'), \
                    patch.object(memory.subprocess, 'run', return_value=self.service_output(
                        root, ExecMainStartTimestampMonotonic='0', Result='', ExecMainStatus='-1')):
                self.assertEqual(memory.backup_service_health(root)[0], '🟡')

    def test_publish_health_includes_uzak_yedek_row_when_present(self):
        now = dt.datetime.now().astimezone()
        cases = [
            (None, None),
            ({'zaman': (now - dt.timedelta(hours=2)).isoformat(timespec='seconds'),
              'durum': 'ok', 'ayrinti': 'deadbeef'}, '| Uzak yedek | 🟢 |'),
            ({'zaman': (now - dt.timedelta(hours=72)).isoformat(timespec='seconds'),
              'durum': 'ok', 'ayrinti': 'deadbeef'}, '| Uzak yedek | 🟡 |'),
            ({'zaman': (now - dt.timedelta(hours=1)).isoformat(timespec='seconds'),
              'durum': 'push-hatasi', 'ayrinti': 'deadbeef'}, '| Uzak yedek | 🔴 |'),
            ({'zaman': (now - dt.timedelta(hours=1)).isoformat(timespec='seconds'),
              'durum': 'sir-supheli', 'ayrinti': 'secret.txt'}, '| Uzak yedek | 🔴 |'),
        ]
        for payload, expected in cases:
            with self.subTest(payload=payload), tempfile.TemporaryDirectory() as folder:
                root = Path(folder) / 'vault'
                (root / '🎯 100-Command-Center').mkdir(parents=True)
                state = root / '.claude/scripts/.state'
                state.mkdir(parents=True)
                if payload is not None:
                    (state / 'uzak-yedek.json').write_text(json.dumps(payload), encoding='utf-8')
                with patch.multiple(memory, VAULT=root, DAILY=root / 'daily', SCORE_STATE_PATH=state / 'score-state.json'), \
                        patch.object(memory, 'check_remote_sync', return_value={'status': 'unknown'}), \
                        patch.object(memory.shutil, 'which', return_value=None):
                    memory.publish_health(state, {'status': 'ok', 'last_attempt': now.isoformat(timespec='seconds')})
                panel = (root / '🎯 100-Command-Center/Automation-Health.md').read_text(encoding='utf-8')
                if expected is None:
                    self.assertNotIn('| Uzak yedek |', panel)
                else:
                    self.assertIn(expected, panel)


class RetireRecordsTests(unittest.TestCase):
    """Emeklilik silme degildir: kayit durur, gerekce yazilir, geri alinir.

    2026-09-26'da otomatik emekli denemesi 17 kanitli kapanisi sildi (geri
    alindi). Bu sinif o siniri kilitler: alanlar korunur, eslesmeyince
    dosyaya dokunulmaz, geri alma yalniz uclu isareti kaldirir.
    """

    def _registry(self, folder, records):
        path = Path(folder) / 'Memory-Records.json'
        path.write_text(json.dumps({'records': records}, ensure_ascii=False), encoding='utf-8')
        return path

    def _evidenced(self, ident, text, checked=True):
        return ident, {'id': ident, 'kind': 'tasks', 'text': text, 'checked': checked,
                       'display_text': text, 'sources': [{'file': 'daily/2026-09-26.md'}]}

    def test_retire_preserves_evidenced_closure_fields(self):
        with tempfile.TemporaryDirectory() as folder:
            ident, rec = self._evidenced('k1', 'P1 oyuncu sozlesmesi matrisi')
            path = self._registry(folder, {ident: rec})
            hit = memory.retire_records(path, 'oyuncu sozlesmesi', 'kapsam karara baglandi')
            self.assertEqual(hit, [ident])
            kept = memory.load_registry_with_archive(path)['records'][ident]
            self.assertTrue(kept['retired'])
            self.assertEqual(kept['retired_reason'], 'kapsam karara baglandi')
            self.assertTrue(kept['checked'])
            self.assertEqual(kept['display_text'], rec['text'])
            self.assertEqual(kept['sources'], [{'file': 'daily/2026-09-26.md'}])

    def test_retire_no_match_leaves_file_untouched(self):
        with tempfile.TemporaryDirectory() as folder:
            ident, rec = self._evidenced('k1', 'P1 oyuncu sozlesmesi matrisi')
            path = self._registry(folder, {ident: rec})
            before = path.read_bytes()
            self.assertEqual(memory.retire_records(path, 'olmayan is', 'sebep'), [])
            self.assertEqual(path.read_bytes(), before)

    def test_retire_is_repeatable_without_duplication(self):
        with tempfile.TemporaryDirectory() as folder:
            ident, rec = self._evidenced('k1', 'P1 oyuncu sozlesmesi matrisi', checked=False)
            path = self._registry(folder, {ident: rec})
            self.assertEqual(memory.retire_records(path, 'oyuncu', 'a'), [ident])
            self.assertEqual(memory.retire_records(path, 'oyuncu', 'b'), [ident])
            kept = memory.load_registry_with_archive(path)['records'][ident]
            self.assertEqual(kept['retired_reason'], 'b')

    def test_unretire_removes_only_the_triple_flag(self):
        with tempfile.TemporaryDirectory() as folder:
            ident, rec = self._evidenced('k1', 'P1 oyuncu sozlesmesi matrisi')
            path = self._registry(folder, {ident: rec})
            memory.retire_records(path, 'oyuncu', 'gecici')
            self.assertEqual(memory.unretire_records(path, 'oyuncu'), [ident])
            kept = memory.load_registry_with_archive(path)['records'][ident]
            for field in ('retired', 'retired_reason', 'retired_on'):
                self.assertNotIn(field, kept)
            self.assertTrue(kept['checked'])
            self.assertEqual(kept['sources'], [{'file': 'daily/2026-09-26.md'}])

    def test_unretire_skips_non_retired_and_no_match(self):
        with tempfile.TemporaryDirectory() as folder:
            ident, rec = self._evidenced('k1', 'P1 oyuncu sozlesmesi matrisi')
            path = self._registry(folder, {ident: rec})
            self.assertEqual(memory.unretire_records(path, 'oyuncu'), [])
            before = path.read_bytes()
            self.assertEqual(memory.unretire_records(path, 'olmayan'), [])
            self.assertEqual(path.read_bytes(), before)


class SourceRevisionsCompactionTests(unittest.TestCase):
    """A->B->A salinimi durmali, revizyon siniri uygulanmali ve compact guvenli olmali."""

    def _run_maintain(self, root: Path, companion: Path) -> None:
        with patch.multiple(
            memory,
            VAULT=root,
            DAILY=root / 'daily',
            COMPANION=companion,
            DASHBOARD=root / 'status.md',
        ), patch.object(memory, 'should_score', return_value=False):
            memory.maintain()

    def test_oscillating_variants_pick_canonical_text_without_repeated_revisions(self):
        import hashlib
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            daily = root / 'daily'
            daily.mkdir()
            companion = root / 'companion'
            long_text = 'Yeni CI koşusunun Windows, Sanitizer ve Linux sonuçlarını doğrula.'
            short_text = 'Yeni CI koşusunun Windows ve Linux sonuçlarını doğrula.'
            (daily / '2026-09-30.md').write_text(
                f'## Yapılacaklar\n- [ ] {long_text}\n- [ ] {short_text}\n',
                encoding='utf-8',
            )
            self._run_maintain(root, companion)
            path = companion / 'Memory-Records.json'
            records = json.loads(path.read_text(encoding='utf-8'))['records']
            self.assertEqual(len(records), 1)
            rec = next(iter(records.values()))
            self.assertEqual(rec['text'], long_text)
            self.assertEqual(rec.get('source_revisions', []), [])

            for _ in range(3):
                self._run_maintain(root, companion)
            records = json.loads(path.read_text(encoding='utf-8'))['records']
            rec = next(iter(records.values()))
            self.assertEqual(rec['text'], long_text)
            self.assertEqual(rec.get('source_revisions', []), [])

            # Onceden kisa metinde takili kalmis kayit da tek adimda kanonige gecip durur.
            ident = hashlib.sha256(('tasks:' + memory.key(long_text)).encode()).hexdigest()[:24]
            data = json.loads(path.read_text(encoding='utf-8'))
            data['records'][ident]['text'] = short_text
            data['records'][ident].pop('source_revisions', None)
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

            self._run_maintain(root, companion)
            self._run_maintain(root, companion)
            self._run_maintain(root, companion)
            after = json.loads(path.read_text(encoding='utf-8'))['records'][ident]
            self.assertEqual(after['text'], long_text)
            self.assertEqual(len(after['source_revisions']), 1)
            self.assertEqual(after['source_revisions'][0]['previous_text'], short_text)

    def test_same_normalized_key_variants_do_not_oscillate(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            daily = root / 'daily'
            daily.mkdir()
            companion = root / 'companion'
            (daily / '2026-09-01.md').write_text(
                '## Yapılacaklar\n- [ ] Görev, deneme testi.\n',
                encoding='utf-8',
            )
            (daily / '2026-09-02.md').write_text(
                '## Yapılacaklar\n- [ ] görev deneme testi\n',
                encoding='utf-8',
            )
            self._run_maintain(root, companion)
            self._run_maintain(root, companion)
            self._run_maintain(root, companion)
            records = json.loads((companion / 'Memory-Records.json').read_text(encoding='utf-8'))['records']
            self.assertEqual(len(records), 1)
            rec = next(iter(records.values()))
            self.assertEqual(rec.get('source_revisions', []), [])

    def test_source_revisions_deduplicates_seen_text_and_caps_at_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            daily = root / 'daily'
            daily.mkdir()
            companion = root / 'companion'
            note = daily / '2026-09-10.md'

            # A -> B -> A -> B gecisinde ayni previous_text ikinci kez eklenmemeli.
            base = 'Ortak görev tanımı'
            for variant in (base, f'{base} birinci ek', base, f'{base} birinci ek'):
                note.write_text(f'## Yapılacaklar\n- [ ] {variant}\n', encoding='utf-8')
                self._run_maintain(root, companion)
            records = json.loads((companion / 'Memory-Records.json').read_text(encoding='utf-8'))['records']
            rec = next(iter(records.values()))
            prev_texts = [rv['previous_text'] for rv in rec['source_revisions']]
            self.assertEqual(prev_texts, [base, f'{base} birinci ek'])

            # 15 farkli revizyonda liste MAX_SOURCE_REVISIONS sinirini asmamali.
            note.unlink()
            fresh_note = daily / '2026-09-11.md'
            acc = 'Sınır testi temel görev'
            fresh_note.write_text(f'## Yapılacaklar\n- [ ] {acc}\n', encoding='utf-8')
            self._run_maintain(root, companion)
            records = json.loads((companion / 'Memory-Records.json').read_text(encoding='utf-8'))['records']
            ident = next(ident for ident, r in records.items() if 'Sınır testi' in r['text'])
            for idx in range(1, 16):
                acc = f'{acc} ek{idx}'
                fresh_note.write_text(f'## Yapılacaklar\n- [ ] {acc}\n', encoding='utf-8')
                self._run_maintain(root, companion)
            bounded = json.loads((companion / 'Memory-Records.json').read_text(encoding='utf-8'))['records'][ident]
            revs = bounded['source_revisions']
            self.assertEqual(len(revs), memory.MAX_SOURCE_REVISIONS)
            self.assertEqual(len({rv['previous_text'] for rv in revs}), memory.MAX_SOURCE_REVISIONS)
            self.assertIn('ek14', revs[-1]['previous_text'])

    def _bloated_registry(self, path: Path) -> None:
        revs_dup = [
            {'at': f'2026-10-01T00:00:{i:02d}+03:00',
             'previous_text': 'Metin A' if i % 2 == 0 else 'Metin B',
             'previous_source': '2026-09-30.md',
             'reason': 'Unique source rewrite observed; semantic equivalence unverified'}
            for i in range(40)
        ]
        revs_many = [
            {'at': f'2026-10-02T00:00:{i:02d}+03:00',
             'previous_text': f'Versiyon {i}',
             'previous_source': '2026-10-01.md',
             'reason': 'Unique source rewrite observed; semantic equivalence unverified'}
            for i in range(15)
        ]
        payload = {
            'version': 1,
            'records': {
                'a' * 24: {'id': 'a' * 24, 'kind': 'tasks', 'text': 'Metin A', 'source_revisions': revs_dup},
                'b' * 24: {'id': 'b' * 24, 'kind': 'tasks', 'text': 'Versiyon 15', 'source_revisions': revs_many},
                'c' * 24: {'id': 'c' * 24, 'kind': 'decisions', 'text': 'Tekil karar'},
            },
            'retained_noise_records': {
                'n' * 24: {'record': {'id': 'n' * 24, 'kind': 'tasks', 'text': 'Task: x', 'source_revisions': list(revs_dup)}, 'reason': 'noise'},
            },
        }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

    def test_compact_revisions_dry_run_does_not_modify_file(self):
        import io
        import sys
        from contextlib import redirect_stdout
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            companion = root / '🔮 850-Companion'
            companion.mkdir(parents=True)
            path = companion / 'Memory-Records.json'
            self._bloated_registry(path)
            before_bytes = path.read_bytes()
            before_mtime = path.stat().st_mtime_ns

            stdout = io.StringIO()
            with patch.multiple(memory, VAULT=root, COMPANION=companion), \
                    patch.object(sys, 'argv', ['memory_maintain.py', '--compact-revisions']), \
                    redirect_stdout(stdout):
                rc = memory.main()

            self.assertEqual(rc, 0)
            self.assertEqual(path.read_bytes(), before_bytes)
            self.assertEqual(path.stat().st_mtime_ns, before_mtime)
            self.assertEqual(list(path.parent.glob(path.name + '.bak*')), [])
            output = stdout.getvalue()
            self.assertIn('dry-run', output)
            self.assertIn('3 kayıt', output)
            self.assertIn('81 revizyon (95 -> 14)', output)
            self.assertIn('bayt', output)

    def test_compact_revisions_apply_creates_bak_and_writes_atomically(self):
        import io
        import os
        import sys
        from contextlib import redirect_stdout
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            companion = root / '🔮 850-Companion'
            companion.mkdir(parents=True)
            path = companion / 'Memory-Records.json'
            self._bloated_registry(path)
            path.chmod(0o640)
            before_bytes = path.read_bytes()

            replace_targets: list[Path] = []
            orig_replace = os.replace

            def tracking_replace(src, dst):
                replace_targets.append(Path(dst))
                return orig_replace(src, dst)

            stdout = io.StringIO()
            with patch.multiple(memory, VAULT=root, COMPANION=companion), \
                    patch.object(memory.os, 'replace', side_effect=tracking_replace), \
                    patch.object(sys, 'argv', ['memory_maintain.py', '--compact-revisions', '--apply']), \
                    redirect_stdout(stdout):
                rc = memory.main()

            self.assertEqual(rc, 0)
            baks = list(path.parent.glob(path.name + '.bak-*'))
            self.assertEqual(len(baks), 1)
            bak = baks[0]
            self.assertTrue(bak.is_file())
            self.assertEqual(bak.read_bytes(), before_bytes)
            self.assertEqual(path.stat().st_mode & 0o777, 0o640)
            self.assertEqual(replace_targets, [bak, path])
            self.assertEqual([p.name for p in companion.iterdir() if p.name.startswith('.')], [])

            compacted = json.loads(path.read_text(encoding='utf-8'))
            revs_a = compacted['records']['a' * 24]['source_revisions']
            self.assertEqual([r['previous_text'] for r in revs_a], ['Metin A', 'Metin B'])
            self.assertEqual(revs_a[0]['at'], '2026-10-01T00:00:38+03:00')
            self.assertEqual(revs_a[1]['at'], '2026-10-01T00:00:39+03:00')

            revs_b = compacted['records']['b' * 24]['source_revisions']
            self.assertEqual(len(revs_b), memory.MAX_SOURCE_REVISIONS)
            self.assertEqual([r['previous_text'] for r in revs_b], [f'Versiyon {i}' for i in range(5, 15)])

            revs_n = compacted['retained_noise_records']['n' * 24]['record']['source_revisions']
            self.assertEqual([r['previous_text'] for r in revs_n], ['Metin A', 'Metin B'])

            # Ikinci apply cagrisinda degisiklik olmaz ve .bak ezilmez.
            after_bytes = path.read_bytes()
            bak_mtime = bak.stat().st_mtime_ns
            with patch.multiple(memory, VAULT=root, COMPANION=companion), \
                    patch.object(sys, 'argv', ['memory_maintain.py', '--compact-revisions', '--apply']), \
                    redirect_stdout(io.StringIO()):
                rc2 = memory.main()
            self.assertEqual(rc2, 0)
            self.assertEqual(path.read_bytes(), after_bytes)
            self.assertEqual(bak.read_bytes(), before_bytes)
            self.assertEqual(bak.stat().st_mtime_ns, bak_mtime)
            self.assertEqual(len(list(path.parent.glob(path.name + '.bak-*'))), 1)

    def test_compact_revisions_rejects_invalid_flags_and_symlinks(self):
        import io
        import sys
        from contextlib import redirect_stderr
        with patch.object(sys, 'argv', ['memory_maintain.py', '--apply']), \
                redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                memory.main()
            self.assertEqual(ctx.exception.code, 2)

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            real = root / 'real.json'
            self._bloated_registry(real)
            link = root / 'Memory-Records.json'
            link.symlink_to(real)
            with self.assertRaises(ValueError):
                memory.compact_revisions(link)




class ReviewFixTests(unittest.TestCase):
    """Sonnet incelemesinden gelen duzeltmeler (2026-12-02)."""

    def test_canonical_item_keeps_longest_text_but_newest_source(self):
        text, source, checked = memory._canonical_item([
            ("Uzun ve ayrintili gorev metni", "2026-09-01.md", False),
            ("Kisa gorev", "2026-11-30.md", True),
        ])
        self.assertEqual(text, "Uzun ve ayrintili gorev metni")
        self.assertEqual(source, "2026-11-30.md")
        self.assertTrue(checked)

    def test_unretire_clears_superseded_by(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "Memory-Records.json"
            path.write_text(json.dumps({"version": 1, "records": {"r1": {
                "id": "r1", "kind": "tasks", "text": "Eski gorev metni",
                "retired": True, "retired_reason": "x", "retired_on": "2026-10-01",
                "superseded_by": "r2"}}}), encoding="utf-8")
            self.assertEqual(memory.unretire_records(path, "eski gorev"), ["r1"])
            record = json.loads(path.read_text(encoding="utf-8"))["records"]["r1"]
            self.assertNotIn("superseded_by", record)
            self.assertNotIn("retired", record)


class ApprovalQuestionExtendedTests(unittest.TestCase):
    def test_expanded_approval_and_truncated_meta_patterns(self):
        yes = [
            "Kullanıcı, snowdesk-win projesinin mevcut çıktısını kabul ediyor ve bu klasörü aktif çalışma alanı olarak seçmeyi istiyor mu?",
            "Değişikliklerin kabul edilmesi için kullanıcı onayı gerekiyor mu?",
            "Tarama sonucunda uyumsuz çıkan modlar için nasıl bir yol izlenecek, bu veride karar verilmemiş.",
            "Sonraki aşamaya geçiş kullanıcı onayına bağlı mı?",
            "Kullanıcı onay verirse paket güncellensin mi?",
            "Kullanıcı, ajanın önerdiği 6 maddelik revizyon...",
            "Ajanın önerdiği mimari değişiklikler kullanıcı tarafından doğrulanıp...",
            "Çıktıların kullanıcı onayı ile kabul ed…",
        ]
        no = [
            "Kapı 1 çıktıları onaylandığında Kapı 2 aşamasına geçilecek mi?",
            "core/service üzerine çalışma anı Location güncelleme yöntemi eklenmesi gerekiyor mu?",
            "Dosya yolu ... dizinine mi yazılacak?",
            "Hangi modla başlanacak?",
            "stats.overview yöntemindeki sinceMs parametresinin işlevsel olması için ileride store.Overview imzası güncellenecek mi?",
        ]
        for text in yes:
            with self.subTest(expected=True, text=text):
                self.assertTrue(memory.is_approval_question(text))
        for text in no:
            with self.subTest(expected=False, text=text):
                self.assertFalse(memory.is_approval_question(text))


class AutoCleanHookTests(unittest.TestCase):
    def test_maybe_auto_clean_runs_once_per_day_and_respects_dry_run(self):
        import os as _os
        import time as _time
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            state = root / ".claude" / "scripts" / ".state"
            state.mkdir(parents=True)
            stale = state / "session_start_time.old"
            stale.write_text("1", encoding="utf-8")
            old_ts = _time.time() - (2 * 86400)
            _os.utime(stale, (old_ts, old_ts))

            # dry_run=True damgaya ve dosyaya dokunmamali
            self.assertTrue(memory.maybe_auto_clean(root, state, dry_run=True))
            self.assertTrue(stale.exists())
            self.assertFalse((state / "last-auto-clean").exists())

            # Ilk gercek calismada temizler ve damgayi yazar
            self.assertTrue(memory.maybe_auto_clean(root, state, dry_run=False))
            self.assertFalse(stale.exists())
            stamp = state / "last-auto-clean"
            self.assertTrue(stamp.is_file())

            # Ayni gun icinde tekrar calismaz
            stale2 = state / "session_start_time.new"
            stale2.write_text("1", encoding="utf-8")
            _os.utime(stale2, (old_ts, old_ts))
            self.assertFalse(memory.maybe_auto_clean(root, state, dry_run=False))
            self.assertTrue(stale2.exists())

            # Damga >= 24 saat eski olunca tekrar calisir
            _os.utime(stamp, (old_ts, old_ts))
            self.assertTrue(memory.maybe_auto_clean(root, state, dry_run=False))
            self.assertFalse(stale2.exists())


if __name__ == '__main__':
    unittest.main()
