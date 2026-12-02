import hashlib
import unittest
import note_rank as nr


class RankTests(unittest.TestCase):
    def candidates(self, paths):
        return [{'path':p,'sha256':hashlib.sha256(p.encode()).hexdigest(),'claim_verified':False} for p in paths]

    def test_link_promotes_existing_candidate_with_source_identity(self):
        paths=['docs/parent.md',*[f'docs/noise{i}.md' for i in range(6)],'docs/target.md']
        bodies={p:'# target signal' for p in paths};bodies[paths[0]]='[[docs/target|Evidence]]'
        original=self.candidates(paths);ranked=nr.rank(original,bodies,'target signal request')
        self.assertEqual(ranked[0]['path'],'docs/target.md')
        self.assertEqual(ranked[0]['rank_signals']['literal_link_support']['parent_sha256'],original[0]['sha256'])
        self.assertEqual([r['path'] for r in original],paths)
        self.assertEqual({r['path'] for r in ranked},set(paths))
        self.assertFalse(ranked[0]['claim_verified'])

    def test_external_traversal_nonmarkdown_and_absent_targets_not_added(self):
        paths=['docs/parent.md','docs/target.md'];bodies={p:'' for p in paths}
        bodies[paths[0]]='[[https://site/target]] [[../target]] [[docs/target.png]] [[docs/absent]] [[/docs/target]] [[docs\\target]]'
        ranked=nr.rank(self.candidates(paths),bodies,'target signal request')
        self.assertEqual([r['path'] for r in ranked],paths)
        self.assertTrue(all(r['rank_signals']['literal_link_support'] is None for r in ranked))

    def test_basename_elsewhere_not_scanned(self):
        paths=['docs/parent.md','elsewhere/target.md'];bodies={p:'' for p in paths};bodies[paths[0]]='[[target]]'
        self.assertIsNone(nr.rank(self.candidates(paths),bodies,'target signal request')[1]['rank_signals']['literal_link_support'])

    def test_ambiguous_root_and_same_directory_target_not_promoted(self):
        paths=['docs/parent.md','target.md','docs/target.md'];bodies={p:'' for p in paths};bodies[paths[0]]='[[target]]'
        self.assertTrue(all(r['rank_signals']['literal_link_support'] is None for r in nr.rank(self.candidates(paths),bodies,'target signal request')))

    def test_only_original_top_five_parents_no_recursive_support(self):
        paths=[*[f'docs/seed{i}.md' for i in range(5)],'docs/late.md','docs/target.md'];bodies={p:'' for p in paths};bodies['docs/late.md']='[[docs/target]]'
        self.assertTrue(all(r['rank_signals']['literal_link_support'] is None for r in nr.rank(self.candidates(paths),bodies,'target signal request')))

    def test_duplicate_links_do_not_amplify_score(self):
        paths=['docs/parent.md','docs/target.md'];one={paths[0]:'[[docs/target]]',paths[1]:'# target signal'};many={paths[0]:'[[docs/target]] '*1000,paths[1]:'# target signal'}
        self.assertEqual(nr.rank(self.candidates(paths),one,'target signal request'),nr.rank(self.candidates(paths),many,'target signal request'))

    def test_literal_link_budget_is_bounded(self):
        paths=['docs/parent.md','docs/target.md'];bodies={paths[0]:' '.join(f'[[missing{i}]]' for i in range(32))+' [[docs/target]]',paths[1]:''}
        self.assertTrue(all(r['rank_signals']['literal_link_support'] is None for r in nr.rank(self.candidates(paths),bodies,'target signal request')))

    def test_common_project_identity_does_not_boost_unrelated_link(self):
        paths=['project/parent.md',*[f'project/noise{i}.md' for i in range(10)],'project/target.md']
        bodies={p:'# General evidence' for p in paths}
        bodies[paths[0]]='[[project/target]]'
        bodies[paths[-1]]='# Project archive'
        ranked=nr.rank(self.candidates(paths),bodies,'project signal request')
        target=next(r for r in ranked if r['path']==paths[-1])
        self.assertIsNone(target['rank_signals']['literal_link_support'])
        self.assertEqual([r['path'] for r in ranked],paths)
        self.assertEqual(target['rank_signals']['common_identity_terms_ignored'],['project'])

    def test_rare_title_term_still_supplies_source_pinned_navigation(self):
        paths=['project/parent.md',*[f'project/noise{i}.md' for i in range(10)],'project/target.md']
        bodies={p:'# General evidence' for p in paths}
        bodies[paths[0]]='[[project/target]]'
        bodies[paths[-1]]='# Project signal'
        original=self.candidates(paths)
        ranked=nr.rank(original,bodies,'project signal request')
        self.assertEqual(ranked[0]['path'],paths[-1])
        signal=ranked[0]['rank_signals']['literal_link_support']
        self.assertEqual(signal['matched_title_terms'],['signal'])
        self.assertEqual(signal['parent_sha256'],original[0]['sha256'])
        self.assertEqual({r['path'] for r in ranked},set(paths))

    def test_small_source_pool_does_not_discard_decisive_common_word(self):
        paths=['project/parent.md','project/target.md']
        bodies={paths[0]:'[[project/target]]',paths[1]:'# Project signal'}
        result=nr.rank(self.candidates(paths),bodies,'project signal request')
        self.assertEqual(result[0]['rank_signals']['literal_link_support']['matched_title_terms'],['project','signal'])
        self.assertEqual(result[0]['rank_signals']['common_identity_terms_ignored'],[])

    def test_alias_copies_do_not_turn_small_pool_into_common_identity_vote(self):
        paths=['project/parent.md','project/target.md']
        original=self.candidates(paths)
        bodies={paths[0]:'[[project/target]]',paths[1]:'# Project signal'}
        copies=[]
        for i in range(20):
            path=f'project/alias{i}.md'
            copies.append({**original[1],'path':path})
            bodies[path]=bodies[paths[1]]
        result=nr.rank(original+copies,bodies,'project signal request')
        target=next(r for r in result if r['path']==paths[1])
        self.assertEqual(target['rank_signals']['common_identity_terms_ignored'],[])
        self.assertEqual(target['rank_signals']['literal_link_support']['matched_title_terms'],['project','signal'])


class DiversityTests(unittest.TestCase):
    def crowded(self):
        paths=[f'docs/copy{i}.md' for i in range(6)]+['docs/distinct.md','docs/target.md']
        candidates=[{'path':p,'sha256':'c'*64 if '/copy' in p else ('d'*64 if 'distinct' in p else 't'*64)} for p in paths]
        bodies={p:'# marker alfa beta ortak kayit metni burada' for p in paths}
        bodies['docs/distinct.md']='# marker alfa beta [[docs/target]]'
        bodies['docs/target.md']='# hedef alfa beta ozet'
        return paths,candidates,bodies

    def test_diversify_never_drops_or_reorders_uncrowded_pools(self):
        pool=[{'path':f'docs/n{i}.md','sha256':f'{i:064}'} for i in range(8)]
        self.assertEqual([c['path'] for c in nr.diversify(pool)],[c['path'] for c in pool])
        single=[{'path':f'docs/n{i}.md','sha256':'a'*64} for i in range(8)]
        self.assertEqual([c['path'] for c in nr.diversify(single)],[c['path'] for c in single])

    def test_diversify_pulls_distinct_group_into_head_stably(self):
        pool=[{'path':f'docs/copy{i}.md','sha256':'c'*64} for i in range(6)]+[{'path':'docs/distinct.md','sha256':'d'*64}]
        ordered=[c['path'] for c in nr.diversify(pool)]
        self.assertEqual(sorted(ordered),sorted(c['path'] for c in pool))
        self.assertLess(ordered.index('docs/distinct.md'),5)
        copies=[p for p in ordered if '/copy' in p]
        self.assertEqual(copies,sorted(copies))

    def test_duplicate_crowd_keeps_distinct_seed_support(self):
        paths,candidates,bodies=self.crowded()
        ranked=nr.rank(candidates,bodies,'marker alfa beta sorgu')
        self.assertEqual({r['path'] for r in ranked},set(paths))
        target=next(r for r in ranked if r['path']=='docs/target.md')
        evidence=target['rank_signals']['literal_link_support']
        self.assertIsNotNone(evidence)
        self.assertEqual(evidence['parent_path'],'docs/distinct.md')
        self.assertEqual(evidence['parent_lexical_rank'],7)

    def test_duplicate_crowd_keeps_distinct_in_ranked_head(self):
        _,candidates,bodies=self.crowded()
        ordered=[r['path'] for r in nr.rank(candidates,bodies,'marker alfa beta sorgu')]
        self.assertLess(ordered.index('docs/distinct.md'),5)
        self.assertEqual(len(ordered),8)

    def test_lexical_score_formula_unchanged_under_crowding(self):
        _,candidates,bodies=self.crowded()
        ranked=nr.rank(candidates,bodies,'marker alfa beta sorgu')
        for position,item in enumerate(candidates,1):
            signals=next(r['rank_signals'] for r in ranked if r['path']==item['path'])
            self.assertEqual(signals['lexical_rank'],position)
            expected=1/(60+position)
            if signals['literal_link_support']:
                expected+=1/(60+signals['literal_link_support']['parent_lexical_rank'])
            self.assertAlmostEqual(signals['fusion_score'],expected)


class ScopedRankTests(unittest.TestCase):
    def test_foreign_parent_cannot_boost_target(self):
        import tempfile
        from pathlib import Path
        import hybrid_query as hq
        with tempfile.TemporaryDirectory() as folder:
            vault=Path(folder);notes=vault/'300-Projects';notes.mkdir()
            (notes/'foreign.md').write_text('---\nproject: foreign\n---\nanchor signal request [[300-Projects/target]]')
            (notes/'target.md').write_text('---\nproject: probe\n---\n# anchor signal request')
            result=hq.retrieve_notes('anchor signal request','probe',vault)
            self.assertEqual([r['path'] for r in result['results']],['300-Projects/target.md'])
            self.assertIsNone(result['results'][0]['rank_signals']['literal_link_support'])
            self.assertFalse(result['results'][0]['claim_verified'])

    def test_changed_parent_cannot_supply_link_signal(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        import hybrid_query as hq
        with tempfile.TemporaryDirectory() as folder:
            vault=Path(folder);notes=vault/'300-Projects';notes.mkdir()
            parent='300-Projects/parent.md';target='300-Projects/target.md'
            old='---\nproject: probe\n---\nanchor signal request [[300-Projects/target]]'
            body='---\nproject: probe\n---\n# anchor signal request'
            (vault/parent).write_text('changed current parent')
            (vault/target).write_text(body)
            with patch.object(hq.nc,'retrieve',return_value=([(parent,''),(target,'')],{parent:old,target:body},{})):
                result=hq.retrieve_notes('anchor signal request','probe',vault)
            self.assertEqual(result['changed_during_read'],[parent])
            self.assertIsNone(result['results'][0]['rank_signals']['literal_link_support'])

    def test_short_queries_preserve_lexical_rank(self):
        import tempfile
        from pathlib import Path
        import hybrid_query as hq
        with tempfile.TemporaryDirectory() as folder:
            vault=Path(folder);notes=vault/'300-Projects';notes.mkdir()
            (notes/'parent.md').write_text('---\nproject: probe\n---\nanchor signal [[300-Projects/target]]')
            (notes/'target.md').write_text('---\nproject: probe\n---\nanchor signal')
            result=hq.retrieve_notes('anchor signal','probe',vault)
            self.assertEqual(result['ranking_policy'],'lexical-only-v1')
            self.assertTrue(all('rank_signals' not in r for r in result['results']))

    def test_better_literal_evidence_can_replace_primary_lexical_candidate(self):
        paths=['docs/parent.md',*[f'docs/noise{i}.md' for i in range(6)],'docs/target.md']
        bodies={p:'# target signal' for p in paths};bodies[paths[0]]='[[docs/target]]'
        ranked=nr.rank([{'path':p,'sha256':'a'*64} for p in paths],bodies,'target signal request')
        self.assertEqual(ranked[0]['path'],paths[-1])
        self.assertEqual({r['path'] for r in ranked},set(paths))

    def test_irrelevant_target_title_cannot_gain_navigation_support(self):
        paths=['docs/parent.md','docs/target.md'];bodies={paths[0]:'[[docs/target]]',paths[1]:'# unrelated heading\nanchor signal request'}
        ranked=nr.rank([{'path':p,'sha256':'a'*64} for p in paths],bodies,'anchor signal request')
        self.assertIsNone(ranked[1]['rank_signals']['literal_link_support'])

    def test_duplicate_crowd_keeps_distinct_supporter_visible(self):
        import tempfile
        from pathlib import Path
        import hybrid_query as hq
        with tempfile.TemporaryDirectory() as folder:
            vault=Path(folder);notes=vault/'300-Projects';notes.mkdir()
            duplicate='---\nproject: probe\ntitle: marker alfa beta\n---\n\nmarker alfa beta marker ortak kayit metni burada.\n'
            for i in range(6):(notes/f'copy-{i}.md').write_text(duplicate)
            (notes/'distinct.md').write_text('---\nproject: probe\ntitle: marker alfa beta\n---\n\nmarker alfa beta [[300-Projects/target]].\n')
            (notes/'target.md').write_text('---\nproject: probe\ntitle: hedef alfa beta ozet\n---\n\nmarker hedef notu aciklar.\n')
            result=hq.retrieve_notes('marker alfa beta sorgu','probe',vault,limit=5)
            paths=[r['path'] for r in result['results']]
            self.assertIn('300-Projects/distinct.md',paths)
            target=next(r for r in result['results'] if r['path']=='300-Projects/target.md')
            self.assertIsNotNone(target['rank_signals']['literal_link_support'])
            self.assertEqual(target['rank_signals']['literal_link_support']['parent_path'],'300-Projects/distinct.md')
            self.assertTrue(all(r['claim_verified'] is False for r in result['results']))
