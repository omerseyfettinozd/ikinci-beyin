"""Short-query second window: 1-2 token queries get complementary sections.

Synthetic fixtures only; no real task data, gold text, task ID, live vault,
or holdout/benchmark area. Covers the A4 fix: short queries keep exact
AND/BM25 behavior and legacy primary excerpt, but include_candidates plus
the second-window selector now run.
"""
import tempfile
import unittest
from pathlib import Path

import memory_search as ms
from evidence_window import windows
import hybrid_query as hq


QUERY_TWO = 'quartz vapor'
BODY_TWO = ('# Alpha\n\nquartz vapor overview notes here.\n\n'
            + ('unrelated filler ' * 400) + '\n\n## Beta\n\n'
            + 'quartz vapor second full record here.\n')


def _mid_word_cut(body: str, end_offset: int) -> bool:
    if end_offset <= 0 or end_offset >= len(body):
        return False
    return body[end_offset - 1].isalnum() and body[end_offset].isalnum()


class ShortQuerySecondWindowTests(unittest.TestCase):
    def test_two_token_complementary_section_returned(self):
        result = windows(BODY_TWO, QUERY_TWO)
        self.assertTrue(result['additional'],
                        'short query dropped complementary second section')
        self.assertLessEqual(len(result['additional']), 2)
        texts = [result['primary']['text'],
                 *[a['text'] for a in result['additional']]]
        self.assertTrue(any('overview notes' in t for t in texts))
        self.assertTrue(any('second full record' in t for t in texts))
        ordered = sorted([result['primary'], *result['additional']],
                         key=lambda p: p['start_offset'])
        for first, second in zip(ordered, ordered[1:]):
            self.assertLessEqual(first['end_offset'], second['start_offset'])
        self.assertLessEqual(result['exposed_source_chars'],
                             result['budget_chars'])
        for item in [result['primary'], *result['additional']]:
            self.assertEqual(item['text'],
                             BODY_TWO[item['start_offset']:item['end_offset']])
            if item['end_offset'] < len(BODY_TWO):
                self.assertFalse(_mid_word_cut(BODY_TWO, item['end_offset']))

    def test_legacy_excerpt_unchanged_but_candidates_present(self):
        with_candidates = ms.excerpt_details(
            BODY_TWO, QUERY_TWO, sentence=True, include_candidates=True)
        without_candidates = ms.excerpt_details(
            BODY_TWO, QUERY_TWO, sentence=True)
        legacy = ms.excerpt_details(BODY_TWO, QUERY_TWO, sentence=False)
        self.assertEqual(with_candidates['text'], without_candidates['text'])
        self.assertEqual(with_candidates['text'], legacy['text'])
        self.assertGreater(len(with_candidates.get('paragraph_candidates', [])),
                           0)

    def test_function_word_only_has_no_candidates_and_no_crash(self):
        body = BODY_TWO
        for query in ('how to', 've ile'):
            details = ms.excerpt_details(
                body, query, sentence=True, include_candidates=True)
            self.assertEqual(details['text'],
                             ms.excerpt_details(body, query, sentence=True)['text'])
            self.assertEqual(details.get('paragraph_candidates', []), [])
            result = windows(body, query)
            self.assertEqual(result['additional'], [])
            self.assertLessEqual(result['exposed_source_chars'],
                                 result['budget_chars'])

    def test_single_token_runs_selector_without_crash(self):
        details = ms.excerpt_details(
            BODY_TWO, 'quartz', sentence=True, include_candidates=True)
        self.assertGreater(len(details.get('paragraph_candidates', [])), 0)
        self.assertEqual(details['text'],
                         ms.excerpt_details(BODY_TWO, 'quartz',
                                            sentence=True)['text'])
        result = windows(BODY_TWO, 'quartz')
        self.assertLessEqual(result['exposed_source_chars'],
                             result['budget_chars'])
        for item in [result['primary'], *result['additional']]:
            self.assertEqual(item['text'],
                             BODY_TWO[item['start_offset']:item['end_offset']])

    def test_hybrid_short_query_keeps_and_and_adds_window(self):
        with tempfile.TemporaryDirectory() as folder:
            vault = Path(folder) / 'vault'
            (vault / '300-Projects').mkdir(parents=True)
            (vault / '300-Projects/good.md').write_text(
                '---\ntags: [probe]\n---\n\n' + BODY_TWO)
            (vault / '300-Projects/partial.md').write_text(
                '---\ntags: [probe]\n---\n\nquartz only note here.\n')
            result = hq.retrieve_notes('quartz vapor', 'probe', vault, limit=5)
            # Ranking thresholds unchanged: short queries stay lexical-only.
            self.assertEqual(result['ranking_policy'], 'lexical-only-v1')
            # AND behavior unchanged: partial single-term note excluded.
            self.assertEqual([n['path'] for n in result['results']],
                             ['300-Projects/good.md'])
            note = result['results'][0]
            self.assertTrue(note.get('additional_evidence_windows'),
                            'short-query second window missing end-to-end')
            texts = [note['evidence_window']['text'],
                     *[a['text'] for a in note['additional_evidence_windows']]]
            self.assertTrue(any('second full record' in t for t in texts))
            self.assertTrue(any('overview notes' in t for t in texts))


if __name__ == '__main__':
    unittest.main()
