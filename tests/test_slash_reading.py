from copy import deepcopy
from threading import Thread
import json

from glazebench.domain import FiringOperator
from glazebench.engine import FiringDesk
from glazebench.glaze_notation.naming import (
    conflict_policy,
    name_key,
    resolve_notation,
    side_matches,
    whole_matches,
)
from glazebench.glaze_notation.service import inspect
from glazebench.tile_trial.service import operator_copy
from glazebench.api import ENDPOINT, credentials, server
from tests.runtime_data import CaseData


SLASH_CONTEXT = {
    'fit': 'oxidation',
    'range': [1200, 1220],
    'clay': 'smooth-stoneware',
    'finish': 'satin',
    'zone': 'shared-kiln',
}


class TestSlashNotation(CaseData):
    def test_slash_name_has_two_readings(self):
        groups, spans, forced = resolve_notation('灰蓝/Celadon', {})
        self.assertEqual(len(groups), 1)
        group = groups[0]
        self.assertEqual(group.text, '灰蓝/Celadon')
        self.assertEqual(group.parts, ('灰蓝', 'Celadon'))
        self.assertEqual(group.mode, 'open')
        self.assertEqual((spans, forced), ((), ''))
        self.assertTrue(whole_matches('灰蓝/Celadon', '灰蓝/Celadon'))
        self.assertTrue(side_matches('Celadon', 'Celadon'))
        self.assertTrue(side_matches('灰蓝', '灰蓝'))
        self.assertFalse(side_matches('Celadon satin', 'Celadon'))

    def test_full_width_slash_spacing_and_case_are_normalized(self):
        groups, _, _ = resolve_notation('灰蓝 ／ cElAdOn', {})
        self.assertEqual(groups[0].parts, ('灰蓝', 'cElAdOn'))
        self.assertEqual(name_key('灰蓝 / Celadon'), name_key('灰蓝/CELADON'))
        self.assertTrue(whole_matches('灰蓝 / Celadon', '灰蓝/Celadon'))

    def test_text_markers_fix_the_reading(self):
        _, _, either = resolve_notation('灰蓝/Celadon 任选其一', {})
        self.assertEqual(either, 'either')
        groups, _, forced = resolve_notation('灰蓝/Celadon（整名）', {})
        # The explicit 整名 marker fixes the whole-name reading.
        self.assertEqual(forced, 'whole')
        self.assertEqual(groups[0].mode, 'whole')

    def test_context_reading_accepts_aliases_and_rejects_conflicts(self):
        self.assertEqual(resolve_notation('灰蓝/Celadon', {'slash_reading': '任选'})[2], 'either')
        self.assertEqual(resolve_notation('灰蓝/Celadon', {'name_mode': 'exact'})[2], 'whole')
        self.assertEqual(resolve_notation('灰蓝/Celadon', {'slash_reading': 'split'})[2], 'either')
        self.assertEqual(resolve_notation('灰蓝/Celadon', {'reading': 'joined'})[2], 'whole')
        self.assertEqual(resolve_notation('灰蓝/Celadon', {'alternatives': True})[2], 'either')
        with self.assertRaisesRegex(Exception, 'conflicting slash-name readings'):
            resolve_notation('灰蓝/Celadon 任选', {'slash_reading': 'whole'})
        with self.assertRaisesRegex(Exception, 'unknown slash-name reading'):
            resolve_notation('灰蓝/Celadon', {'slash_reading': 'maybe'})

    def test_top_level_reading_marker_is_honored(self):
        request = {'text': '灰蓝/Celadon', 'slash_reading': 'either',
                   'context': dict(SLASH_CONTEXT), 'limit': 4}
        receipt = self.desk.decide(request, self.actor)
        self.assertEqual({item['id'] for item in receipt['items']}, {'glz-82', 'glz-83'})

    def test_quoted_name_defaults_to_whole_reading(self):
        groups, _, forced = resolve_notation('「灰蓝/Celadon」', {})
        self.assertEqual(forced, '')
        self.assertTrue(groups[0].quoted)
        self.assertEqual(groups[0].mode, 'whole')

    def test_conflict_policy_is_validated(self):
        frame = self.with_state(config={'slash_reading': {'conflict_policy': 'prefer-either'}})
        self.assertEqual(conflict_policy(frame), 'prefer-either')
        bad = self.with_state(config={'slash_reading': {'conflict_policy': 'late'}})
        with self.assertRaisesRegex(Exception, 'conflict_policy'):
            conflict_policy(bad)

    def test_inspect_reports_resolved_slash_notation(self):
        request = deepcopy(self.demo['slash_either_request'])
        seen = inspect(request, self.actor, self.frame, self.query.at)
        self.assertEqual(seen['slash_reading'], 'either')
        self.assertEqual(seen['slash_names'][0]['parts'], ('灰蓝', 'Celadon'))
        # Marker words are not fed to retrieval as search terms.
        self.assertNotIn('任', seen['search_terms'])
        self.assertNotIn('选', seen['search_terms'])
        self.assertIn('slash-reading:either', seen['notes'])


class TestSlashReceipt(CaseData):
    def test_explicit_either_brings_back_both_side_tiles(self):
        request = deepcopy(self.demo['slash_either_request'])
        receipt = self.desk.decide(request, self.actor)
        self.assertEqual(receipt['status'], 'substitute-tested-glaze')
        by_id = {item['id']: item for item in receipt['items']}
        # Both sides of the slash own qualified, fired trial tiles.
        self.assertEqual(set(by_id), {'glz-82', 'glz-83'})
        self.assertEqual(by_id['glz-82']['tile'], 'SL-G-01')
        self.assertEqual(by_id['glz-83']['tile'], 'SL-C-01')
        self.assertEqual(receipt['details']['slash_reading'], 'either')
        self.assertEqual(receipt['details']['slash_sides'], ['灰蓝', 'Celadon'])
        self.assertTrue(receipt['audit']['unique_references'] == len(receipt['items']))

    def test_either_quota_two_still_covers_both_sides(self):
        request = deepcopy(self.demo['slash_either_request'])
        request['limit'] = 2
        receipt = self.desk.decide(request, self.actor)
        self.assertEqual({item['id'] for item in receipt['items']}, {'glz-82', 'glz-83'})

    def test_either_quota_one_covers_the_first_side(self):
        request = deepcopy(self.demo['slash_either_request'])
        request['limit'] = 1
        receipt = self.desk.decide(request, self.actor)
        self.assertEqual([item['id'] for item in receipt['items']], ['glz-82'])

    def test_explicit_whole_name_keeps_split_recalled_glazes_out(self):
        request = deepcopy(self.demo['slash_whole_request'])
        receipt = self.desk.decide(request, self.actor)
        self.assertEqual(receipt['status'], 'substitute-tested-glaze')
        self.assertEqual([item['id'] for item in receipt['items']], ['glz-81'])
        self.assertEqual(receipt['items'][0]['tile'], 'SL-W-01')
        self.assertEqual(receipt['details']['slash_reading'], 'whole')
        # The split-side cards must never have reached the receipt.
        self.assertNotIn('glz-82', {item['id'] for item in receipt['items']})
        self.assertNotIn('glz-83', {item['id'] for item in receipt['items']})
        diagnostics = self.desk.diagnostics(request, self.actor)
        # The whole-name scope leaves exactly one searchable candidate.
        self.assertEqual(diagnostics['recall']['distinct_offers'], 1)
        self.assertEqual(diagnostics['recall']['searchable_records'], 1)

    def test_context_whole_marker_has_same_effect(self):
        request = {'text': '灰蓝/Celadon', 'context': dict(SLASH_CONTEXT, slash_reading='whole'), 'limit': 4}
        receipt = self.desk.decide(request, self.actor)
        self.assertEqual([item['id'] for item in receipt['items']], ['glz-81'])

    def test_unmarked_divergent_readings_are_deferred(self):
        request = deepcopy(self.demo['slash_open_request'])
        receipt = self.desk.decide(request, self.actor)
        self.assertEqual(receipt['status'], 'manual-review')
        self.assertEqual(receipt['items'], [])
        self.assertIn('ambiguous-slash-reading', receipt['checks'])
        readings = receipt['details']['readings']
        self.assertEqual({row['id'] for row in readings['whole_name']}, {'glz-81'})
        self.assertEqual({row['id'] for row in readings['either_sides']}, {'glz-82', 'glz-83'})
        self.assertEqual(receipt['details']['conflict_policy'], 'manual-review')

    def test_conflict_policy_can_sign_the_whole_batch(self):
        self.desk.publish({'expected_cursor': 1, 'effective': self.demo['clock'],
                           'patch': {'config': {'slash_reading': {'conflict_policy': 'prefer-whole'}}}})
        receipt = self.desk.decide(deepcopy(self.demo['slash_open_request']), self.actor)
        self.assertEqual(receipt['status'], 'substitute-tested-glaze')
        self.assertEqual([item['id'] for item in receipt['items']], ['glz-81'])

    def test_conflict_policy_can_sign_both_sides(self):
        self.desk.publish({'expected_cursor': 1, 'effective': self.demo['clock'],
                           'patch': {'config': {'slash_reading': {'conflict_policy': 'prefer-either'}}}})
        receipt = self.desk.decide(deepcopy(self.demo['slash_open_request']), self.actor)
        self.assertEqual({item['id'] for item in receipt['items']}, {'glz-82', 'glz-83'})

    def test_retry_of_issued_slip_does_not_reissue(self):
        request = deepcopy(self.demo['slash_either_request'])
        first = self.desk.decide(request, self.actor)
        second = self.desk.decide(deepcopy(request), self.actor)
        self.assertEqual(second, first)
        self.assertEqual(second['receipt'], first['receipt'])
        with self.desk.store.connect() as db:
            rows = db.execute('SELECT COUNT(*) FROM deliverables').fetchone()[0]
        self.assertEqual(rows, 1)

    def test_retry_survives_service_restart(self):
        request = deepcopy(self.demo['slash_either_request'])
        first = self.desk.decide(request, self.actor)
        restarted = FiringDesk(self.path, self.desk.clock)
        second = restarted.decide(deepcopy(request), self.actor)
        self.assertEqual(second, first)
        self.assertEqual(operator_copy(second)['receipt'], operator_copy(first)['receipt'])

    def test_order_key_makes_session_turn_retry_idempotent(self):
        request = deepcopy(self.demo['slash_either_request'])
        request.update({'session': 'trial-slip-001', 'turn': 1,
                        'context': dict(request['context'], trial_order='TRIAL-SLIP-001')})
        first = self.desk.decide(request, self.actor)
        retry = deepcopy(request)
        retry['turn'] = 2
        second = self.desk.decide(retry, self.actor)
        self.assertEqual(second['receipt'], first['receipt'])
        self.assertEqual([item['id'] for item in second['items']], ['glz-82', 'glz-83'])

    def test_manual_conflict_retry_is_stable(self):
        request = deepcopy(self.demo['slash_open_request'])
        first = self.desk.decide(request, self.actor)
        second = self.desk.decide(deepcopy(request), self.actor)
        self.assertEqual(second['receipt'], first['receipt'])
        self.assertEqual(second['status'], 'manual-review')

    def test_online_and_batch_slash_results_agree(self):
        request = deepcopy(self.demo['slash_either_request'])
        online = self.desk.decide(request, self.actor)
        batch = self.desk.batch([deepcopy(request), deepcopy(request)], self.actor)
        self.assertEqual(batch['results'][0], online)
        self.assertEqual(batch['results'][1], online)
        self.assertEqual(batch['reconciliation']['decision_counts'], {'substitute-tested-glaze': 2})

    def test_distinct_actor_gets_distinct_slash_receipt(self):
        request = deepcopy(self.demo['slash_either_request'])
        first = self.desk.decide(request, self.actor)
        other = self.desk.decide(request, FiringOperator('second-desk', self.actor.roles, True))
        self.assertNotEqual(first['receipt'], other['receipt'])


class TestSlashHttp(CaseData):
    def start(self):
        instance = server(self.desk, credentials({}, self.demo), '127.0.0.1', 0)
        worker = Thread(target=instance.serve_forever, kwargs={'poll_interval': .02}, daemon=True)
        worker.start()
        self.addCleanup(instance.server_close)
        self.addCleanup(worker.join, 3)
        self.addCleanup(instance.shutdown)
        return instance

    def post(self, service, body, key='field-demo-local'):
        from urllib.request import Request, build_opener, ProxyHandler
        content = json.dumps(body).encode()
        target = Request(f'http://127.0.0.1:{service.server_port}{ENDPOINT}', data=content,
                         headers={'Content-Type': 'application/json', 'Authorization': f'Bearer {key}'})
        opener = build_opener(ProxyHandler({}))
        with opener.open(target, timeout=3) as response:
            return response.status, json.load(response)

    def test_http_either_response_contains_both_sides(self):
        service = self.start()
        status, body = self.post(service, deepcopy(self.demo['slash_either_request']))
        self.assertEqual(status, 200)
        self.assertEqual(body['status'], 'substitute-tested-glaze')
        self.assertEqual({item['id'] for item in body['items']}, {'glz-82', 'glz-83'})

    def test_http_conflicting_markers_return_400(self):
        service = self.start()
        request = deepcopy(self.demo['slash_either_request'])
        request['text'] = '灰蓝/Celadon 任选 整名'
        from urllib.error import HTTPError
        from urllib.request import Request, build_opener, ProxyHandler
        content = json.dumps(request).encode()
        target = Request(f'http://127.0.0.1:{service.server_port}{ENDPOINT}', data=content,
                         headers={'Content-Type': 'application/json',
                                  'Authorization': 'Bearer field-demo-local'})
        try:
            build_opener(ProxyHandler({})).open(target, timeout=3)
            self.fail('expected 400')
        except HTTPError as error:
            self.assertEqual(error.code, 400)
            self.assertIn('conflicting slash-name', json.load(error)['error'])
