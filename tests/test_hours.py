from runtime.dispatch import invoke
from runtime.errors import BusinessError
from tests.support import ServiceCase, contains


class HoursTests(ServiceCase):
    def test_racing_shift_number_opens_one_window(self):
        import threading
        body = {'record_id': 'H9', 'day': 13, 'start': 11, 'end': 12, 'status': 'published'}
        outcomes = []

        def submit(venue_id):
            try:
                outcomes.append(('ok', invoke('publish-hours', {'venue_id': venue_id, **body}, 'operator', self.database)))
            except BusinessError as rejected:
                outcomes.append(('error', rejected))

        threads = [threading.Thread(target=submit, args=('V1',)), threading.Thread(target=submit, args=('V3',))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        winners = [record for kind, record in outcomes if kind == 'ok']
        losers = [error for kind, error in outcomes if kind == 'error']
        self.assertEqual(len(winners), 1, outcomes)
        self.assertEqual(len(losers), 1, outcomes)
        self.assertEqual(losers[0].status, 409)
        self.assertEqual(losers[0].code, 'duplicate')
        contains(self, winners[0], {'record_id': 'H9', 'revision': 1})
        replay = invoke('publish-hours', {'venue_id': winners[0]['venue_id'], **body}, 'operator', self.database)
        contains(self, replay, {'record_id': 'H9', 'revision': 1})
        result = invoke('list-hours', {'venue_id': winners[0]['venue_id']}, 'viewer', self.database)
        opened = [item for item in result['items'] if item['record_id'] == 'H9']
        self.assertEqual(len(opened), 1)

    def test_source_record_saved(self):
        result = invoke('publish-hours', {'record_id': 'H4', 'venue_id': 'V1', 'day': 13, 'start': 9, 'end': 16, 'status': 'published'}, 'operator', self.database)
        contains(self, result, {'record_id': 'H4', 'venue_id': 'V1', 'day': 13, 'start': 9, 'end': 16, 'status': 'published'})

    def test_source_replay_is_idempotent(self):
        result = invoke('publish-hours', {'record_id': 'H4', 'venue_id': 'V1', 'day': 13, 'start': 9, 'end': 16, 'status': 'published'}, 'operator', self.database)
        contains(self, result, {'revision': 1})
        result = invoke('publish-hours', {'record_id': 'H4', 'venue_id': 'V1', 'day': 13, 'start': 9, 'end': 16, 'status': 'published'}, 'operator', self.database)
        contains(self, result, {'revision': 1})

    def test_invalid_source_value(self):
        with self.assertRaises(BusinessError) as rejected:
            invoke('publish-hours', {'record_id': 'H4', 'venue_id': 'V1', 'day': 13, 'start': 16, 'end': 16, 'status': 'published'}, 'operator', self.database)
        self.assertEqual(rejected.exception.status, 422)
        self.assertEqual(rejected.exception.code, 'hours')

    def test_source_write_requires_editor(self):
        with self.assertRaises(BusinessError) as rejected:
            invoke('publish-hours', {'record_id': 'H4-denied', 'venue_id': 'V1', 'day': 13, 'start': 9, 'end': 16, 'status': 'published'}, 'viewer', self.database)
        self.assertEqual(rejected.exception.status, 403)
        self.assertEqual(rejected.exception.code, 'forbidden')

    def test_overlapping_windows_rejected(self):
        with self.assertRaises(BusinessError) as rejected:
            invoke('publish-hours', {'record_id': 'overlap', 'venue_id': 'V1', 'day': 12, 'start': 15, 'end': 18, 'status': 'published'}, 'operator', self.database)
        self.assertEqual(rejected.exception.status, 409)
        self.assertEqual(rejected.exception.code, 'overlap')

    def test_window_can_close(self):
        result = invoke('close-hours', {'record_id': 'H1', 'expected': 1}, 'operator', self.database)
        contains(self, result, {'status': 'closed', 'revision': 2})

    def test_day_outside_fair_rejected(self):
        with self.assertRaises(BusinessError) as rejected:
            invoke('publish-hours', {'record_id': 'outside', 'venue_id': 'V1', 'day': 17, 'start': 9, 'end': 16, 'status': 'published'}, 'operator', self.database)
        self.assertEqual(rejected.exception.status, 422)
        self.assertEqual(rejected.exception.code, 'hours')

    def test_history_requires_write_role(self):
        with self.assertRaises(BusinessError) as rejected:
            invoke('history-hours', {'record_id': 'H4'}, 'viewer', self.database)
        self.assertEqual(rejected.exception.status, 403)
        self.assertEqual(rejected.exception.code, 'forbidden')

    def test_new_record_has_history(self):
        result = invoke('publish-hours', {'record_id': 'H4', 'venue_id': 'V1', 'day': 13, 'start': 9, 'end': 16, 'status': 'published'}, 'operator', self.database)
        contains(self, result, {'record_id': 'H4', 'revision': 1})
        result = invoke('history-hours', {'record_id': 'H4'}, 'operator', self.database)
        contains(self, result, {'revision': 1, 'next_revision': None, 'history': [{'revision': 1, 'snapshot': {'venue_id': 'V1', 'day': 13, 'start': 9, 'end': 16, 'status': 'published'}}]})
        result = invoke('history-hours', {'record_id': 'H4', 'after_revision': 1}, 'operator', self.database)
        contains(self, result, {'history': []})

    def test_partition_filter_rejects_non_value(self):
        with self.assertRaises(BusinessError) as rejected:
            invoke('list-hours', {'venue_id': True}, 'viewer', self.database)
        self.assertEqual(rejected.exception.status, 400)
        self.assertEqual(rejected.exception.code, 'input')
        result = invoke('list-hours', {'venue_id': 'V1', 'after': 'zzzz'}, 'viewer', self.database)
        contains(self, result, {'items': [], 'next': None})

    def test_query_cursor_rejects_boolean(self):
        with self.assertRaises(BusinessError) as rejected:
            invoke('list-hours', {'limit': True}, 'viewer', self.database)
        self.assertEqual(rejected.exception.status, 400)
        self.assertEqual(rejected.exception.code, 'input')
        with self.assertRaises(BusinessError) as rejected:
            invoke('list-hours', {'after': []}, 'viewer', self.database)
        self.assertEqual(rejected.exception.status, 400)
        self.assertEqual(rejected.exception.code, 'input')

    def test_read_missing_record_denied(self):
        with self.assertRaises(BusinessError) as rejected:
            invoke('history-hours', {'record_id': 'unregistered-id'}, 'operator', self.database)
        self.assertEqual(rejected.exception.status, 404)
        self.assertEqual(rejected.exception.code, 'not_found')

    def test_history_page_boundary(self):
        result = invoke('publish-hours', {'record_id': 'H4', 'venue_id': 'V1', 'day': 13, 'start': 9, 'end': 16, 'status': 'published'}, 'operator', self.database)
        contains(self, result, {'revision': 1})
        result = invoke('history-hours', {'record_id': 'H4', 'limit': 1}, 'operator', self.database)
        contains(self, result, {'next_revision': None})
        with self.assertRaises(BusinessError) as rejected:
            invoke('history-hours', {'record_id': 'H4', 'after_revision': 2}, 'operator', self.database)
        self.assertEqual(rejected.exception.status, 400)
        self.assertEqual(rejected.exception.code, 'input')

    def test_source_id_cannot_be_reassigned(self):
        result = invoke('publish-hours', {'record_id': 'H4', 'venue_id': 'V1', 'day': 13, 'start': 9, 'end': 16, 'status': 'published'}, 'operator', self.database)
        contains(self, result, {'revision': 1})
        with self.assertRaises(BusinessError) as rejected:
            invoke('publish-hours', {'record_id': 'H4', 'venue_id': 'V1', 'day': 14, 'start': 9, 'end': 16, 'status': 'published'}, 'operator', self.database)
        self.assertEqual(rejected.exception.status, 409)
        self.assertEqual(rejected.exception.code, 'duplicate')

