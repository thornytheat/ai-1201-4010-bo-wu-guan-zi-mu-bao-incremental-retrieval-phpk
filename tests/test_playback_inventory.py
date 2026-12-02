from captionshelf.domain import ScreenArchivist, InputError
from captionshelf.engine import PlaybackDesk
from captionshelf.playback_inventory.service import audit_receipt, operator_copy, replay_summary
from tests.runtime_data import CaseData


class TestWorkflow(CaseData):
    def test_online_and_separate_batch_agree(self):  # TRAP-53
        primary = self.desk.decide(self.request,self.actor)
        alternate = {'text':'?', 'context':self.request['context']}
        trial = self.desk.batch([alternate,self.request,alternate],self.actor)
        results = trial['results']
        self.assertEqual(results[1],primary)
        self.assertEqual(results[0],results[2])
        self.assertEqual(trial['reconciliation']['accepted'],3)

    def test_demo_has_exact_primary_work_reference(self):
        observed = self.desk.decide(self.request,self.actor)
        expected = self.demo['expected']
        self.assertEqual(observed['status'],expected['normal'])
        self.assertEqual(observed['items'][0]['id'],expected['first'])
        self.assertTrue(observed['operational_checks'])
        self.assertTrue(observed['audit']['generation_proven'])

    def test_incident_switch_uses_expected_business_outcome(self):
        self.desk.publish(self.demo['incident'])
        result = self.desk.decide(self.request,self.actor)
        self.assertEqual(result['status'],self.demo['expected']['degraded'])
        if result['status']=='manual-review':
            self.assertEqual(result['items'],[])

    def test_identical_work_survives_service_restart(self):
        first = self.desk.decide(self.request,self.actor)
        restart = PlaybackDesk(self.path,self.desk.clock)
        self.assertEqual(restart.decide(self.request,self.actor),first)
        self.assertEqual(operator_copy(first)['receipt'],first['receipt'])

    def test_distinct_actor_owns_a_distinct_receipt(self):
        first = self.desk.decide(self.request,self.actor)
        other = self.desk.decide(self.request,ScreenArchivist('second-person',self.actor.roles,True))
        self.assertNotEqual(first['receipt'],other['receipt'])

    def test_summary_counts_actual_references(self):
        worked = self.desk.decide(self.request,self.actor)
        summary = replay_summary([worked,worked])
        self.assertEqual(summary['selected_rows'],2*len(worked['items']))
        self.assertEqual(summary['manual_decisions'],0)
        self.assertEqual(audit_receipt(worked)['unique_references'],len(worked['items']))


class TestSubtitleReplay(CaseData):
    def test_release_removes_withdrawn_language_asset(self):
        self.desk.publish(self.demo['incident'])
        after = self.desk.decide(self.request,self.actor)
        self.assertEqual(after['items'],[])
        recorded = self.desk.diagnostics(self.request,self.actor)
        statuses = recorded['source']['details']['states']
        self.assertIn('cap-27',statuses['withdrawn'])
        self.assertNotIn('cap-27',statuses['published'])


class TestBatchRelease(CaseData):
    def reader(self):
        return ScreenArchivist('reader',frozenset(self.demo['roles']))

    def receipt_rows(self):
        with self.desk.store.connect() as db:
            return db.execute('SELECT actor,request,cursor FROM receipts').fetchall()

    def test_reader_overstep_returns_whole_order_without_records(self):
        historical = self.request | {'at':self.demo['clock']-600}
        with self.assertRaises(InputError) as raised:
            self.desk.batch([self.request,historical],self.reader())
        self.assertIn('only operators',str(raised.exception))
        self.assertEqual(self.receipt_rows(),[])

    def test_reader_batch_at_current_point_is_allowed(self):
        stamped = self.request | {'at':self.demo['clock']}
        outcome = self.desk.batch([stamped],self.reader())
        self.assertEqual(outcome['reconciliation']['accepted'],1)
        self.assertEqual(outcome['results'][0]['status'],self.demo['expected']['normal'])

    def test_operator_batch_replays_previous_period(self):
        past = self.request | {'at':10000}
        outcome = self.desk.batch([self.request,past],self.actor)
        self.assertEqual(outcome['reconciliation']['accepted'],2)
        self.assertEqual(outcome['results'][0],self.desk.decide(self.request,self.actor))
        self.assertEqual(outcome['results'][1],self.desk.decide(past,self.actor))

    def test_batch_archive_matches_single_queries(self):
        alternate = {'text':'?', 'context':self.request['context']}
        outcome = self.desk.batch([self.request,alternate],self.actor)
        self.assertEqual(len(self.receipt_rows()),2)
        self.assertEqual(self.desk.decide(self.request,self.actor),outcome['results'][0])
        self.assertEqual(len(self.receipt_rows()),2)

    def test_concurrent_release_is_rechecked_not_mixed(self):
        desk = self.desk
        original_frame = desk.store.frame
        seen = []
        def frame_with_release(as_of):
            outcome = original_frame(as_of)
            seen.append(outcome[0].subtitle_release.cursor)
            if len(seen) == 1:
                desk.publish(self.demo['incident'])
            return outcome
        desk.store.frame = frame_with_release
        alternate = {'text':'?', 'context':self.request['context']}
        outcome = desk.batch([self.request,alternate,self.request],self.actor)
        results = outcome['results']
        self.assertEqual(seen,[1,2])
        self.assertEqual({row['cursor'] for row in results},{2})
        self.assertEqual(outcome['reconciliation']['cursor_counts'],{'2':3})
        for row in results:
            self.assertEqual(row['status'],self.demo['expected']['degraded'])
            self.assertEqual(row['items'],[])
        self.assertEqual(results[0],results[2])
        self.assertEqual(desk.decide(self.request,self.actor),results[0])
