"""Secondary trim bounds: synthetic behavioral regressions.

No vault/task/gold/holdout data. Asserts foreign-section exclusion and
non-overlap without mirroring implementation internals.
"""
import unittest

from evidence_window import windows


QUERY = 'quartz vapor calibration drift'
FOREIGN_MARKER = 'ZEBRA-FOREIGN-MARKER'


def _build_body():
    primary_para = (
        'quartz vapor calibration drift primary record here with full context. ' * 10
    ).strip() + '\n'
    filler = ('unrelated filler ' * 400).strip() + '\n'
    head_lines = '\n'.join(
        'quartz vapor overview line %02d here with housing notes.' % i
        for i in range(30)
    ) + '\n'
    tail = (
        'quartz vapor calibration drift dense closing record here. ' * 3
    ).strip() + '\n'
    secondary_block = head_lines + tail
    foreign = FOREIGN_MARKER + ' gardening hobby unrelated content here.\n'
    body = (
        '# Note\n\n## Alpha\n\n' + primary_para + '\n'
        + filler + '\n## Beta\n\n' + secondary_block + '\n' + foreign
    )
    return body


class SecondaryWindowBoundsTests(unittest.TestCase):
    def test_secondary_trim_excludes_following_unrelated_section(self):
        body = _build_body()
        result = windows(body, QUERY, max_chars=2000)
        self.assertTrue(result['additional'], 'expected a secondary window')
        for item in result['additional']:
            self.assertNotIn(
                FOREIGN_MARKER, item['text'],
                'secondary window leaked into the following unrelated section',
            )
        texts = [result['primary']['text']] + [a['text'] for a in result['additional']]
        self.assertFalse(any(FOREIGN_MARKER in t for t in texts))
        self.assertTrue(
            any('dense closing record here' in a['text'] for a in result['additional']),
            'secondary window excluded foreign section but dropped the matching tail passage',
        )

    def test_secondary_windows_respect_budget_offsets_and_nonoverlap(self):
        body = _build_body()
        budget = 2000
        result = windows(body, QUERY, max_chars=budget)
        self.assertLessEqual(len(result['additional']), 2)
        self.assertLessEqual(result['exposed_source_chars'], result['budget_chars'])
        self.assertLessEqual(result['exposed_source_chars'], budget)
        ordered = sorted(
            [result['primary']] + list(result['additional']),
            key=lambda p: p['start_offset'],
        )
        for item in ordered:
            self.assertEqual(
                item['text'], body[item['start_offset']:item['end_offset']],
                'source text/offset mismatch',
            )
            self.assertLessEqual(len(item['text']), budget)
        for first, second in zip(ordered, ordered[1:]):
            self.assertLessEqual(
                first['end_offset'], second['start_offset'],
                'secondary windows must not overlap',
            )


if __name__ == '__main__':
    unittest.main()
