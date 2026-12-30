"""ETF 편입을 범스보드 저장소(etf_shadow.db)에서 읽는 규칙. 네트워크와 실제 DB 를 쓰지 않는다."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import dash
import flows


class EtfSnapshot(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.p = mock.patch.object(dash, 'DASH_DB', Path(self.dir.name))
        self.p.start()

    def tearDown(self):
        self.p.stop()
        self.dir.cleanup()

    def db(self, holds, assets=(), funds=(('A', 'T1', '에이'), ('B', 'T2', '비'), ('C', 'T3', '씨'))):
        c = sqlite3.connect(Path(self.dir.name) / flows.ETF_DB)
        c.executescript('CREATE TABLE fund(fund_id,ticker,name); CREATE TABLE etf_daily(ticker,trade_date,net_assets);'
                        'CREATE TABLE holding(fund_id,basis_date,stock_code,weight_pct);')
        c.executemany('INSERT INTO fund VALUES(?,?,?)', funds)
        c.executemany('INSERT INTO holding VALUES(?,?,?,?)', holds)
        c.executemany('INSERT INTO etf_daily VALUES(?,?,?)', assets)
        c.commit()
        c.close()

    def snap(self, *a, **k):
        return flows.etf_snapshot(*a, log=lambda *_: None, **k)

    def test_no_store_is_none(self):
        self.assertIsNone(self.snap(['1'], {}))

    def test_latest_per_fund_and_old_funds_out(self):
        """운용사마다 하루 늦다 → ETF 마다 가장 늦은 PDF. 오래 멈춘 ETF 는 지금 보유가 아니다"""
        self.db([('A', '2026-12-30', '1', 2.0), ('A', '2026-12-29', '1', 9.0), ('B', '2026-12-29', '1', 3.0),
                 ('C', '2026-12-02', '1', 5.0)],
                [('T1', '2026-12-29', 1000), ('T1', '2026-12-30', 0), ('T2', '2026-12-29', 100)])
        s = self.snap(['1'], {})
        self.assertEqual(s['asof'], '2026-12-30')
        self.assertEqual([(h['t'], h['wt'], h['val']) for h in s['hold']['1']], [('T1', 2.0, 20.0), ('T2', 3.0, 3.0)])

    def test_sold_out_fund_is_gone(self):
        self.db([('A', '2026-12-29', '1', 2.0), ('A', '2026-12-30', '2', 2.0)])
        self.assertEqual(self.snap(['1'], {})['hold']['1'], [])

    def test_first_seen_keeps_older_record(self):
        self.db([('A', '2026-10-20', '1', 2.0), ('A', '2026-12-30', '1', 2.0), ('B', '2026-12-28', '1', 1.0)])
        prev = {'first': {'1': '2026-10-16', '9': '2026-10-16'}, 'hold': {'1': [{'t': 'T1', 'first': '2026-10-16'}]}}
        s = self.snap(['1'], {}, prev)
        self.assertEqual(s['first'], {'1': '2026-10-16'})
        self.assertEqual({h['t']: h['first'] for h in s['hold']['1']}, {'T1': '2026-10-16', 'T2': '2026-12-28'})

    def test_peer_candidates(self):
        self.db([('A', '2026-12-30', 'p1', 4.0), ('A', '2026-12-30', 'p2', 1.0), ('B', '2026-12-30', 'p1', 9.0)])
        self.assertEqual([(p['f'], p['k'], p['held']) for p in self.snap(['1'], {'1': ['p1', 'p2']})['peer']['1']],
                         [('A', 2, False)])


if __name__ == '__main__':
    unittest.main()
