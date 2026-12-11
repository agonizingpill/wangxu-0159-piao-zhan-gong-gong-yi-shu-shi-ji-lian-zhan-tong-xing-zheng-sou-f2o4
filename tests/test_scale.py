"""The day-12 roving shift at story scale: 160 passes, 40 same-slot queries."""
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from runtime.dispatch import invoke
from runtime.errors import BusinessError

DAY = 12


class ScaleCase(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(prefix="service-scale-")
        self.addCleanup(directory.cleanup)
        self.database = str(Path(directory.name) / "scale.sqlite3")
        self.build()

    def build(self):
        db = self.database
        invoke('publish-fair', {'record_id': 'FA', 'name': '版画周', 'start_day': 10, 'end_day': 16, 'status': 'published'}, 'admin', db)
        for venue_id, name in (('VA', '木纹馆'), ('VB', '云石馆'), ('VC', '纸刻间'), ('VD', '织染馆')):
            invoke('add-venue', {'record_id': venue_id, 'fair_id': 'FA', 'name': name, 'district': 'east', 'status': 'open'}, 'admin', db)
        for record_id, venue_id in (('HA', 'VA'), ('HB', 'VB')):
            invoke('publish-hours', {'record_id': record_id, 'venue_id': venue_id, 'day': DAY, 'start': 11, 'end': 12, 'status': 'published'}, 'operator', db)
        # 纸刻间明天还有班；织染馆今天收展，这一小时尚无班。
        invoke('publish-hours', {'record_id': 'HC-next', 'venue_id': 'VC', 'day': DAY + 1, 'start': 11, 'end': 12, 'status': 'published'}, 'operator', db)
        for i in range(120):
            invoke('register-pass', {'record_id': f'PC{i:03d}', 'fair_id': 'FA', 'venues': 'VA,VB,VC', 'cost': 40, 'stock': 1, 'status': 'active'}, 'operator', db)
        for i in range(40):
            invoke('register-pass', {'record_id': f'PD{i:03d}', 'fair_id': 'FA', 'venues': 'VA,VB,VD', 'cost': 40, 'stock': 1, 'status': 'active'}, 'operator', db)
        for i in range(40):
            invoke('find-pass-request', {'record_id': f'Q{i:02d}', 'fair_id': 'FA', 'venues': 'VA,VB', 'day': DAY, 'start': 11, 'end': 12, 'budget': 50}, 'operator', db)

    def search(self, index=0):
        return invoke('search-passes', {'record_id': f'Q{index:02d}'}, 'viewer', self.database)

    def extra_histogram(self, result):
        histogram = {}
        for candidate in result['candidates']:
            histogram[candidate['extra']] = histogram.get(candidate['extra'], 0) + 1
        return histogram

    def test_unstaffed_extra_venues_report_zero(self):
        result = self.search()
        self.assertEqual(len(result['candidates']), 160)
        self.assertEqual(self.extra_histogram(result), {0: 160})

    def test_shift_for_the_hall_closing_today(self):
        # 机动班派给今天收展的织染馆；纸刻间的余票明天仍可用上加逛。
        result = invoke('publish-hours', {'record_id': 'SHIFT-1', 'venue_id': 'VD', 'day': DAY, 'start': 11, 'end': 12, 'status': 'published'}, 'operator', self.database)
        self.assertEqual(result['venue_id'], 'VD')
        listed = invoke('list-hours', {'venue_id': 'VD'}, 'viewer', self.database)
        self.assertEqual([(item['day'], item['start'], item['end']) for item in listed['items']], [(DAY, 11, 12)])
        result = self.search()
        self.assertEqual(len(result['candidates']), 160)
        self.assertEqual(self.extra_histogram(result), {0: 120, 1: 40})
        for candidate in result['candidates']:
            self.assertEqual(candidate['extra'], 1 if candidate['pass'].startswith('PD') else 0)

    def test_forty_queries_answer_within_ten_ms(self):
        elapsed = []
        for i in range(40):
            started = time.perf_counter()
            result = self.search(i)
            elapsed.append((time.perf_counter() - started) * 1000)
            self.assertEqual(len(result['candidates']), 160)
        within = sum(1 for value in elapsed if value < 10)
        self.assertGreaterEqual(within, 38, f'only {within}/40 queries answered within 10ms: {sorted(elapsed)[-5:]}')

    def test_racing_managers_open_one_venue_only(self):
        outcomes = []

        def submit(venue_id):
            body = {'record_id': 'SHIFT-1', 'venue_id': venue_id, 'day': DAY, 'start': 11, 'end': 12, 'status': 'published'}
            try:
                outcomes.append(('ok', invoke('publish-hours', body, 'operator', self.database)))
            except BusinessError as rejected:
                outcomes.append(('error', rejected))

        threads = [threading.Thread(target=submit, args=('VC',)), threading.Thread(target=submit, args=('VD',))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        winners = [record for kind, record in outcomes if kind == 'ok']
        losers = [error for kind, error in outcomes if kind == 'error']
        self.assertEqual(len(winners), 1, outcomes)
        self.assertEqual(len(losers), 1, outcomes)
        self.assertEqual((losers[0].status, losers[0].code), (409, 'duplicate'))
        # 没收到回音，拿同一班号重试不重复开班。
        replay = invoke('publish-hours', {'record_id': 'SHIFT-1', 'venue_id': winners[0]['venue_id'], 'day': DAY, 'start': 11, 'end': 12, 'status': 'published'}, 'operator', self.database)
        self.assertEqual(replay['revision'], 1)
        # 落选馆仍空班，它的票照卖，加逛数是零。
        loser_venue = 'VD' if winners[0]['venue_id'] == 'VC' else 'VC'
        listed = invoke('list-hours', {'venue_id': loser_venue}, 'viewer', self.database)
        self.assertEqual([item for item in listed['items'] if item['day'] == DAY], [])
        result = self.search()
        self.assertEqual(len(result['candidates']), 160)
        loser_prefix = 'PD' if loser_venue == 'VD' else 'PC'
        for candidate in result['candidates']:
            if candidate['pass'].startswith(loser_prefix):
                self.assertEqual(candidate['extra'], 0)


if __name__ == '__main__':
    unittest.main()
