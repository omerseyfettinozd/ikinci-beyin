"""Trimmed-paragraph remainder windows and honest sufficiency flags.

Synthetic fixtures only; no real task, gold, or vault data.
"""
import unittest

from evidence_window import windows


def _long_paragraph(head: str, mid: str, tail: str, filler_words: int = 500) -> str:
    filler = ('filler wurd ' * filler_words).strip()
    return ('# Note\n\n' + head + '\n' + filler + '\n' + mid + '\n' + filler
            + '\n' + tail + '\n')


class RemainderWindowTests(unittest.TestCase):
    def test_trimmed_head_returns_as_remainder_window(self):
        query = 'quartz vapor calibration drift report'
        bullets = '\n'.join(
            '- quartz vapor subject line alpha beta.' if i == 0 else
            ('- vapor drift sensor reading number %d with quartz calibration drift report flag.' % i
             if i == 30 else '- filler bullet line number %d about vapor housing.' % i)
            for i in range(60))
        body = '# Note\n\n## Section\n\n' + bullets + '\n'
        result = windows(body, query, max_chars=1500)
        remainders = [a for a in result['additional']
                      if a.get('structural_signal') == 'trimmed-main-paragraph-remainder']
        self.assertTrue(remainders, 'trimmed paragraph head/tail lost silently')
        texts = [result['primary']['text'], *[a['text'] for a in result['additional']]]
        self.assertTrue(any('subject line alpha' in t for t in texts))
        self.assertLessEqual(len(result['additional']), 2)
        self.assertLessEqual(result['exposed_source_chars'], result['budget_chars'])
        for item in [result['primary'], *result['additional']]:
            self.assertEqual(item['text'], body[item['start_offset']:item['end_offset']])

    def test_full_paragraph_coverage_never_claims_sufficiency(self):
        # Accepted product contract (roadmap): excerpts never carry an
        # automatic sufficiency claim, even at full tier and full coverage.
        query = 'quartz vapor calibration'
        body = '# Note\n\nquartz vapor calibration notes here.\n'
        result = windows(body, query)
        self.assertEqual(result['primary']['match_tier'], 'full')
        self.assertIsNone(result['primary']['evidence_sufficient'])

    def test_truncated_passage_keeps_sufficient_false(self):
        query = 'quartz vapor calibration drift'
        body = _long_paragraph(
            'quartz vapor subject line alpha beta.',
            'vapor drift requires manual calibration check.',
            'quartz vapor closing line gamma delta.')
        result = windows(body, query, max_chars=400)
        self.assertFalse(result['primary']['evidence_sufficient'])
        self.assertTrue(result['primary']['truncated'])

    def test_small_note_without_trim_is_unchanged(self):
        query = 'quartz vapor calibration'
        body = '# Note\n\nquartz vapor calibration notes here.\n\nSecond quartz paragraph.\n'
        before = windows(body, query)
        self.assertFalse(any(a.get('structural_signal') == 'trimmed-main-paragraph-remainder'
                             for a in before['additional']))

    def test_remainder_pulls_enclosing_section_heading(self):
        query = 'quartz vapor calibration drift report'
        bullets = '\n'.join(
            '- quartz vapor subject line alpha beta.' if i == 0 else
            ('- vapor drift sensor reading number %d with quartz calibration drift report flag.' % i
             if i == 30 else '- filler bullet line number %d about vapor housing.' % i)
            for i in range(60))
        body = '# Note\n\n## Dated section 2026-10-08\n\n' + bullets + '\n'
        result = windows(body, query, max_chars=1500)
        texts = [a['text'] for a in result['additional']]
        self.assertTrue(any('Dated section 2026-10-08' in t for t in texts),
                        'enclosing heading dropped from follow-up windows')
        self.assertLessEqual(result['exposed_source_chars'], result['budget_chars'])


if __name__ == '__main__':
    unittest.main()
