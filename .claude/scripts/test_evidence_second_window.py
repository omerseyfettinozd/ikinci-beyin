"""Second relevant-section windows: budget, sentence boundary, full>partial.

Synthetic fixtures only; no real task or vault data.
"""
import tempfile
import unittest
from pathlib import Path

from evidence_window import windows
import hybrid_query as hq


def _mid_word_cut(body: str, end_offset: int) -> bool:
    if end_offset <= 0 or end_offset >= len(body):
        return False
    return body[end_offset - 1].isalnum() and body[end_offset].isalnum()


class SecondWindowTests(unittest.TestCase):
    def test_complementary_second_section_is_returned(self):
        query = 'quartz vapor calibration drift'
        body = ('# Alpha\n\nquartz vapor overview notes here.\n\n'
                + ('unrelated filler ' * 400) + '\n\n## Beta\n\n'
                + 'vapor drift requires manual calibration check.\n')
        result = windows(body, query)
        self.assertTrue(result['additional'], 'complementary second section dropped')
        self.assertLessEqual(len(result['additional']), 2)
        texts = [result['primary']['text'], *[a['text'] for a in result['additional']]]
        self.assertTrue(any('manual calibration check' in t for t in texts))
        self.assertTrue(any('overview notes' in t for t in texts))
        ordered = sorted([result['primary'], *result['additional']],
                         key=lambda p: p['start_offset'])
        for first, second in zip(ordered, ordered[1:]):
            self.assertLessEqual(first['end_offset'], second['start_offset'])
        self.assertLessEqual(result['exposed_source_chars'], result['budget_chars'])
        for item in [result['primary'], *result['additional']]:
            self.assertIn(item.get('match_tier'), ('full', 'partial', 'no-match'))
            self.assertEqual(item['text'], body[item['start_offset']:item['end_offset']])

    def test_full_match_outranks_partial(self):
        query = 'quartz vapor calibration'
        pad = ('unrelated filler ' * 400) + '\n\n'
        body = ('# Main\n\nquartz vapor calibration primary record here.\n\n' + pad
                + '## FullSecond\n\nquartz vapor calibration second full record here.\n\n' + pad
                + '## PartialThird\n\nquartz vapor summary only here.\n')
        result = windows(body, query)
        self.assertEqual(len(result['additional']), 2)
        tiers = [a.get('match_tier') for a in result['additional']]
        self.assertEqual(tiers, ['full', 'partial'])
        self.assertEqual([a.get('selection_priority') for a in result['additional']], [0, 1])
        self.assertIn('second full record', result['additional'][0]['text'])
        self.assertLessEqual(result['exposed_source_chars'], result['budget_chars'])

    def test_body_full_match_beats_heading_assisted_partial(self):
        query = 'quartz vapor calibration'
        body = ('# quartz vapor calibration notes\n\npartial quartz note here.\n\n'
                + ('unrelated filler ' * 400) + '\n\n# Other\n\n'
                + 'quartz vapor calibration complete record here.\n')
        result = windows(body, query)
        self.assertIn('complete record', result['primary']['text'])
        self.assertEqual(result['primary'].get('match_tier'), 'full')

    def test_sentence_boundary_and_budget(self):
        query = 'quartz vapor calibration'
        sentences = ' '.join(
            f'Quartz vapor sentence number {i} with calibration detail here.'
            for i in range(200))
        body = 'quartz vapor calibration overview. ' + sentences
        for budget in (300, 600, 3000):
            result = windows(body, query, max_chars=budget)
            for passage in [result['primary'], *result['additional']]:
                self.assertLessEqual(len(passage['text']), budget)
                if passage['end_offset'] < len(body):
                    self.assertFalse(_mid_word_cut(body, passage['end_offset']),
                                     f'mid-word cut at budget {budget}')
            primary = result['primary']
            if primary['end_offset'] < len(body):
                self.assertTrue(primary['text'].rstrip().endswith(('.', '!', '?')),
                                f'secondary cut not at sentence end: {primary["text"][-30:]!r}')
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / '300-Projects').mkdir()
            (root / '300-Projects/n.md').write_text('---\nproject: a\n---\n' + body)
            note = hq.retrieve_notes('quartz vapor calibration', 'a', root)['results'][0]
            self.assertLessEqual(len(note['excerpt']), 600)
            full = note['evidence_window']['text']
            if len(full) > 600:
                self.assertFalse(note['excerpt'][-1].isalnum() and full[len(note['excerpt'])].isalnum(),
                                 'excerpt cuts mid-word')

    def test_generic_single_word_without_new_terms_stays_excluded(self):
        query = 'quartz vapor calibration drift status'
        body = ('quartz vapor calibration drift status note\n\n'
                + ('unrelated ' * 800) + '\n\nstatus of unrelated record\n')
        result = windows(body, query)
        self.assertFalse(result['additional'])
        self.assertLessEqual(result['exposed_source_chars'], result['budget_chars'])


if __name__ == '__main__':
    unittest.main()
