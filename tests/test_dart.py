"""DART 증권신고서 자동 수집 테스트: 호출 규칙(dart_ipo), 수집 규칙(dart_sync), 저장된 응답으로 도는 전체 흐름(collect.collect_dart).
네트워크와 인증키를 쓰지 않는다. tests/fixtures/dart_api 가 OpenDART 응답 자리를 대신한다.

  cd ~/"Beom's IPO" && python3 -m unittest tests.test_dart
"""
import io
import json
import os
import sqlite3
import sys
import unittest
import zipfile
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import requests  # noqa: E402

import collect  # noqa: E402
import dart_ipo  # noqa: E402
import dart_sync  # noqa: E402
import db  # noqa: E402
import kind  # noqa: E402

API = ROOT / 'tests' / 'fixtures' / 'dart_api'
FAKE = 'k' * 40          # 진짜 키가 아닌 자리 채움 글자


def mem():
    con = sqlite3.connect(':memory:')
    con.row_factory = sqlite3.Row
    con.executescript(db.SCHEMA)
    return con


class Resp:
    def __init__(self, status=200, j=None, content=b'', headers=None):
        self.status_code, self._j, self.content, self.headers = status, j, content, headers or {}

    def json(self):
        if self._j is None:
            raise ValueError('no json')
        return self._j


class Sess:
    """정해 둔 응답을 차례로 돌려주는 가짜 세션. 예외 객체를 넣으면 던진다"""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, dict(params or {})))
        a = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(a, Exception):
            raise a
        return a(params) if callable(a) else a


class NoNet(unittest.TestCase):
    """기다림 없이, 픽스처 환경 변수 없이"""

    def setUp(self):
        self.sleeps = []
        self._sleep = dart_ipo._state['sleep']
        dart_ipo._state['sleep'] = self.sleeps.append
        dart_ipo.reset_stats()
        self._env = os.environ.pop(dart_ipo.FIXTURE_ENV, None)

    def tearDown(self):
        dart_ipo._state['sleep'] = self._sleep
        os.environ.pop(dart_ipo.FIXTURE_ENV, None)
        if self._env is not None:
            os.environ[dart_ipo.FIXTURE_ENV] = self._env


class RequestRules(NoNet):
    def call(self, s, **kw):
        return dart_ipo._request(s, 'list.json', {'crtfc_key': FAKE, **kw})

    def test_ok(self):
        self.assertEqual(self.call(Sess(Resp(j={'status': '000', 'list': []})))['status'], '000')
        self.assertEqual(dart_ipo.stats(), {'calls': 1, 'retries': 0})

    def test_no_data_is_empty(self):
        self.assertIsNone(self.call(Sess(Resp(j={'status': '013', 'message': '조회된 데이타가 없습니다.'}))))

    def test_retry_then_ok(self):
        """연결 실패, 429, 5xx, 점검(800)은 기다렸다가 다시 부른다"""
        s = Sess(requests.ConnectionError('x'), Resp(429, headers={'Retry-After': '3'}), Resp(503), Resp(j={'status': '000'}))
        self.assertEqual(self.call(s)['status'], '000')
        self.assertEqual(dart_ipo.stats(), {'calls': 4, 'retries': 3})
        waits = [w for w in self.sleeps if w >= 1]
        self.assertEqual(len(waits), 3)
        self.assertTrue(2 <= waits[0] < 2.6 and 3 <= waits[1] < 3.6 and 8 <= waits[2] < 8.6, waits)      # 2초, Retry-After 3초, 8초

    def test_gives_up(self):
        s = Sess(Resp(j={'status': '800', 'message': '점검'}))
        with self.assertRaises(dart_ipo.DartError) as e:
            self.call(s)
        self.assertEqual(len(s.calls), dart_ipo.RETRIES)
        self.assertNotIsInstance(e.exception, (dart_ipo.DartAuth, dart_ipo.DartQuota))

    def test_auth_is_not_retried(self):
        for st in ('010', '011', '012', '901'):
            s = Sess(Resp(j={'status': st, 'message': 'x'}))
            with self.assertRaises(dart_ipo.DartAuth):
                self.call(s)
            self.assertEqual(len(s.calls), 1, st)

    def test_quota_is_not_retried(self):
        s = Sess(Resp(j={'status': '020', 'message': '요청 제한을 초과'}))
        with self.assertRaises(dart_ipo.DartQuota):
            self.call(s)
        self.assertEqual(len(s.calls), 1)

    def test_run_cap(self):
        with mock.patch.object(dart_ipo, 'RUN_CAP', 2):
            s = Sess(Resp(j={'status': '000'}))
            self.call(s), self.call(s)
            with self.assertRaises(dart_ipo.DartQuota):
                self.call(s)
            self.assertEqual(len(s.calls), 2)

    def test_min_gap(self):
        s = Sess(Resp(j={'status': '000'}))
        self.call(s), self.call(s)
        self.assertTrue(any(0 < w <= dart_ipo.MIN_GAP for w in self.sleeps), self.sleeps)

    def test_no_key(self):
        with self.assertRaises(dart_ipo.DartAuth):
            dart_ipo._request(Sess(Resp(j={'status': '000'})), 'list.json', {'crtfc_key': ''})

    def test_key_never_in_messages(self):
        self.assertEqual(dart_ipo.mask(f'https://x/api/list.json?crtfc_key={FAKE}&bgn_de=20260101'), 'https://x/api/list.json?crtfc_key=***&bgn_de=20260101')
        self.assertNotIn(FAKE, str(dart_ipo.DartError(f'GET /list.json?crtfc_key={FAKE} failed')))
        s = Sess(requests.ConnectionError(f'HTTPSConnectionPool: /api/list.json?crtfc_key={FAKE}'))
        with self.assertRaises(dart_ipo.DartError) as e:
            self.call(s)
        self.assertNotIn(FAKE, str(e.exception))

    def test_document_error_body(self):
        """원문 요청이 zip 대신 오류 XML 을 돌려줄 때 상태를 읽는다"""
        xml = '<?xml version="1.0"?><result><status>020</status><message>요청 제한</message></result>'.encode()
        with self.assertRaises(dart_ipo.DartQuota):
            dart_ipo._request(Sess(Resp(content=xml)), 'document.xml', {'crtfc_key': FAKE, 'rcept_no': '1'}, binary=True)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z:
            z.writestr('a.xml', '<DOCUMENT/>')
        self.assertEqual(dart_ipo._request(Sess(Resp(content=buf.getvalue())), 'document.xml', {'crtfc_key': FAKE, 'rcept_no': '1'}, binary=True)[:2], b'PK')


class ListPaging(NoNet):
    ROW = lambda self, i: {'rcept_no': f'2026120100{i:04d}', 'rcept_dt': '20261201', 'corp_code': f'{i:08d}', 'corp_name': f'회사{i}',      # noqa: E731
                           'stock_code': '', 'corp_cls': 'E', 'report_nm': '증권신고서(지분증권)', 'flr_nm': f'회사{i}'}

    def test_pages_and_dedupe(self):
        """250건을 100건씩 세 쪽으로. 쪽을 넘기는 사이 새 공시가 끼어들어 한 줄이 두 쪽에 걸쳐도 접수번호로 한 번만"""
        rows = [self.ROW(i) for i in range(250)]

        def page(params):
            n, pc = int(params['page_no']), int(params['page_count'])
            chunk = rows[(n - 1) * pc:n * pc]
            if n == 2:
                chunk = [rows[99]] + chunk                 # 앞 쪽의 마지막 줄이 다시 나온다
            return Resp(j={'status': '000', 'total_page': 3, 'total_count': 250, 'list': chunk})
        s = Sess(page)
        got = dart_ipo.list_c001(s, FAKE, date(2026, 12, 1), date(2026, 12, 5), log=lambda *a: None)
        self.assertEqual(len(got), 250)
        self.assertEqual(len({r['rcept_no'] for r in got}), 250)
        self.assertEqual([c[1]['page_no'] for c in s.calls], [1, 2, 3])
        self.assertEqual({c[1]['pblntf_detail_ty'] for c in s.calls}, {'C001'})
        self.assertEqual({c[1]['page_count'] for c in s.calls}, {100})

    def test_windows_cover_every_day_once(self):
        """회사를 안 주면 3개월 제한 → 89일 창으로 자른다. 빈 날도 겹친 날도 없다"""
        a, b = date(2025, 1, 1), date(2026, 12, 13)
        ws = list(dart_ipo.windows(a, b))
        self.assertEqual((ws[0][0], ws[-1][1]), (a, b))
        for (_, e), (n, _) in zip(ws, ws[1:]):
            self.assertEqual(n, e + timedelta(days=1))
        self.assertTrue(all((e - s).days <= 89 for s, e in ws))

    def test_empty_window(self):
        s = Sess(Resp(j={'status': '013', 'message': '없음'}))
        self.assertEqual(dart_ipo.list_c001(s, FAKE, date(2026, 1, 1), date(2026, 1, 5), log=lambda *a: None), [])

    def test_stage(self):
        for nm, st in (('증권신고서(지분증권)', '신고서'), ('[기재정정]증권신고서(지분증권)', '정정'), ('[발행조건확정]증권신고서(지분증권)', '확정'),
                       ('[첨부정정]증권신고서(지분증권)', '정정'), ('투자설명서', '투자설명서'), ('[기재정정]투자설명서', '투자설명서'),
                       ('증권발행실적보고서', '발행실적'), ('[기재정정]증권발행실적보고서', '발행실적'), ('철회신고서', '철회')):
            self.assertEqual(dart_ipo.stage_of(nm), st, nm)


def F(no, nm, cc='00000001', name='가나다', code='', dt=None):
    return {'rcept_no': no, 'rcept_dt': dt or no[:8], 'corp_code': cc, 'corp_name': name, 'stock_code': code, 'corp_cls': 'E', 'report_nm': nm, 'flr_nm': name}


class SyncRules(unittest.TestCase):
    def test_overlap(self):
        """목록은 저장된 마지막 접수일보다 7일 앞에서 다시 받는다(늦게 올라온 정정, 지난 회차에 실패한 날)"""
        start, today = date(2025, 6, 1), date(2026, 12, 13)
        self.assertEqual(dart_sync.list_from(None, start, today), start)
        self.assertEqual(dart_sync.list_from('20261210', start, today), date(2026, 12, 3))
        self.assertEqual(dart_sync.list_from('20250603', start, today), start)              # 시작일보다 앞으로 가지 않는다
        self.assertEqual(dart_sync.list_from('20270101', start, today), today)              # 시계가 어긋나도 오늘을 넘지 않는다

    def test_upsert_filings_idempotent(self):
        con = mem()
        rows = [F('20261201000001', '증권신고서(지분증권)'), F('20261205000002', '[기재정정]증권신고서(지분증권)')]
        self.assertEqual(dart_sync.upsert_filings(con, rows + rows[:1]), {'new': 2, 'changed': 0, 'same': 0})      # 같은 줄이 두 번 와도 한 번
        self.assertEqual(dart_sync.upsert_filings(con, rows), {'new': 0, 'changed': 0, 'same': 2})
        rows[0] = {**rows[0], 'stock_code': '123450', 'corp_cls': 'K'}                       # 상장하면 종목코드와 법인구분이 바뀐다
        self.assertEqual(dart_sync.upsert_filings(con, rows), {'new': 0, 'changed': 1, 'same': 1})
        self.assertEqual(con.execute('SELECT count(*) FROM dart_filing').fetchone()[0], 2)

    def test_match_by_code_then_name_then_old(self):
        con = mem()
        dart_sync.upsert_filings(con, [
            F('20260301000001', '증권신고서(지분증권)', '00000011', '새이름', '111110'),          # 상장 전에 이름을 바꾼 회사: 종목코드로 잡힌다
            F('20200101000001', '증권신고서(지분증권)', '00000021', '동명'),                     # 같은 이름의 옛 회사
            F('20261101000001', '증권신고서(지분증권)', '00000022', '동명'),
            F('20261001000001', '증권신고서(지분증권)', '00000031', '바뀐뒤')])
        con.execute("INSERT INTO kind_detail VALUES ('corp', '바뀌기전', ?, '')", (json.dumps({'corp_code': '00000031'}),))
        want = {'옛이름': {'name': '옛이름', 'since': '2026-06-01', 'code': '111110'}, '동명': {'name': '동명', 'since': '2026-11-20'},
                '바뀌기전': {'name': '바뀌기전', 'since': '2026-10-10'}, '없는회사': {'name': '없는회사', 'since': '2026-10-10'}}
        got = dart_sync.match_corp(con, want, lambda x: x)
        self.assertEqual(got, {'옛이름': {'corp_code': '00000011', 'by': '종목코드'}, '동명': {'corp_code': '00000022', 'by': '이름'},
                               '바뀌기전': {'corp_code': '00000031', 'by': '기존'}})

    def test_pick_latest_amendment(self):
        """정정본 우선: 전문은 마지막 것, 확정은 마지막 [발행조건확정], 첨부정정은 본문이 없어 전문으로 쓰지 않는다"""
        fl = [F('20261101000001', '증권신고서(지분증권)'), F('20261110000002', '[기재정정]증권신고서(지분증권)'),
              F('20261120000003', '[발행조건확정]증권신고서(지분증권)'), F('20261120000004', '[기재정정]투자설명서'),
              F('20261121000005', '[첨부정정]증권신고서(지분증권)'), F('20261125000006', '증권발행실적보고서')]
        p = dart_sync.pick_docs(list(reversed(fl)))                                         # 순서가 섞여 와도 접수번호 순으로
        self.assertEqual({k: v['rcept_no'][-1] for k, v in p['pick'].items()}, {'full': '4', 'fix': '3', 'res': '6'})
        self.assertEqual([v['rcept_no'][-1] for v in p['vers']], ['1', '2', '3'])
        self.assertNotEqual(p['sig'], dart_sync.pick_docs(fl[:4])['sig'])                   # 새 공시가 오면 서명이 바뀌어 다시 읽는다
        self.assertEqual(p['sig'], dart_sync.pick_docs(fl)['sig'])

    def test_pick_after_withdrawal(self):
        """철회 뒤 다시 낸 회사: 앞 회차의 확정과 실적이 새 신고서와 섞이지 않는다"""
        fl = [F('20260301000001', '증권신고서(지분증권)'), F('20260320000002', '[발행조건확정]증권신고서(지분증권)'), F('20260325000003', '철회신고서'),
              F('20261101000004', '증권신고서(지분증권)'), F('20261110000005', '[기재정정]증권신고서(지분증권)')]
        p = dart_sync.pick_docs(fl)
        self.assertEqual((p['pick']['full']['rcept_no'][-1], p['pick']['fix'], p['pick']['res']), ('5', None, None))
        self.assertEqual(dart_sync.pick_docs(fl[:3])['pick']['fix']['rcept_no'][-1], '2')   # 철회가 마지막이면 그 회차 그대로

    def test_pick_result_report_of_this_offer(self):
        """실적보고서는 이 공모의 것만: 고른 문서 뒤 첫 보고서와 45일 안의 정정본. 몇 해 뒤 다른 증자의 보고서는 아니다"""
        fl = [F('20220601000001', '증권신고서(지분증권)'), F('20220620000002', '[발행조건확정]증권신고서(지분증권)'),
              F('20220630000003', '증권발행실적보고서'), F('20220705000004', '[기재정정]증권발행실적보고서'),
              F('20250301000005', '증권신고서(지분증권)'), F('20250320000006', '증권발행실적보고서')]
        self.assertEqual(dart_sync.pick_docs(fl, upto='20220701')['pick']['res']['rcept_no'][-1], '4')
        self.assertEqual(dart_sync.pick_docs(fl, upto='20220701')['pick']['full']['rcept_no'][-1], '1')
        late = dart_sync.pick_docs(fl)['pick']                                              # 날짜 제한 없이 보면 마지막 최초 신고서(2025)부터가 한 공모
        self.assertEqual((late['full']['rcept_no'][-1], late['fix'], late['res']['rcept_no'][-1]), ('5', None, '6'))

    def test_upsert_json_only_on_change(self):
        con = mem()
        self.assertTrue(dart_sync.upsert_json(con, 'filing', 'a', {'x': 1, 'y': [1, 2]}, now='t1'))
        self.assertFalse(dart_sync.upsert_json(con, 'filing', 'a', {'y': [1, 2], 'x': 1}, now='t2'))       # 키 순서만 다른 것은 같은 내용
        self.assertEqual(con.execute("SELECT fetched_at FROM kind_detail WHERE key='a'").fetchone()[0], 't1')
        self.assertTrue(dart_sync.upsert_json(con, 'filing', 'a', {'x': 2, 'y': [1, 2]}, now='t3'))

    def test_facts_marks_unknown(self):
        """못 읽은 값과 원문끼리 안 맞는 값은 어림하지 않고 unknown 에 이름을 남긴다"""
        f = dart_sync.facts({'book': {'n': 10, 'qty': 1000, 'commit': None}, 'float_info': {'ratio': 0.3, 'conflict': True},
                             'holders': {'rows': [{}], 'sum_post': 90, 'total': {'post': 100}, 'sum_ok': False}}, None)
        for k in ('청약일', '납입일', '상장 예정일', '희망 공모가', '공모 주식수', '배정', '확약 비율(신청)', '유통 가능 물량', '주주 구성', '상장 예정 주식수'):
            self.assertIn(k, f['unknown'])
        self.assertIsNone(f['mcap']['fixed'])


class FixtureFlow(unittest.TestCase):
    """키 없이 저장된 응답으로 전체 흐름: 목록 → 저장 → 회사 잇기 → 정정본 고르기 → 원문 읽기 → 반영. 두 번 돌려도 같은 결과"""

    def setUp(self):
        self._env = os.environ.get(dart_ipo.FIXTURE_ENV)
        os.environ[dart_ipo.FIXTURE_ENV] = str(API)
        dart_ipo.reset_stats()
        self.con = mem()
        self.con.execute("INSERT INTO kind_offer (name, filed, bb_from, bb_to, sub_from, sub_to, pay_date, price, amount_m, list_date, underwriter) "
                         "VALUES ('다비오', '2026-10-30', '2026-12-01', '2026-12-05', '2026-12-09', '2026-12-10', '2026-12-14', 10000, 8500, '2026-12-18', '키움증권')")
        self.patches = [mock.patch.object(collect, 'TODAY', date(2026, 12, 13)), mock.patch.object(collect, 'YEAR_AGO', date(2025, 12, 12)),
                        mock.patch.object(collect, 'log', lambda *a: None), mock.patch.object(collect.dash, 'env', lambda *a, **k: ''),
                        mock.patch.object(sys, 'argv', ['collect.py'])]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        os.environ.pop(dart_ipo.FIXTURE_ENV, None)
        if self._env is not None:
            os.environ[dart_ipo.FIXTURE_ENV] = self._env

    def snapshot(self):
        return [tuple(r) for r in self.con.execute("SELECT kind, key, data, fetched_at FROM kind_detail WHERE kind IN ('filing', 'ver', 'corp') ORDER BY kind, key")]

    def test_end_to_end(self):
        collect.collect_dart(self.con)
        self.assertEqual(self.con.execute('SELECT count(*) FROM dart_filing').fetchone()[0], 3)
        corp = json.loads(self.con.execute("SELECT data FROM kind_detail WHERE kind='corp' AND key=?", (kind.norm_name('다비오'),)).fetchone()[0])
        self.assertEqual(corp['corp_code'], '01706509')
        d = json.loads(self.con.execute("SELECT data FROM kind_detail WHERE kind='filing' AND key='01706509'").fetchone()[0])
        self.assertEqual((d['full_rcept'], d['rcept_no'], d['stage']), ('20261208000293', '20261208000293', '투자설명서'))      # 정정본 우선
        self.assertIn('20261208000291', d['sig'])                                                      # 확정 신고서도 읽었다
        f = d['facts']
        self.assertEqual(f['schedule']['sub'], ['2026-12-09', '2026-12-10'])
        self.assertEqual((f['schedule']['pay'], f['schedule']['list'], f['schedule']['src']['list']), ('2026-12-14', '2026-12-18', 'KIND'))
        self.assertEqual((f['price']['band'], f['price']['fixed']), ([12300, 16600], 10000))
        self.assertEqual((f['offer']['shares'], f['offer']['amount']), (850000, 8500000000))
        self.assertEqual(f['offer']['alloc']['기관투자자'], [637500, 637500])
        self.assertEqual((f['commit']['apply'], f['commit']['alloc']), (0.0001, None))                   # 실적보고서 전: 배정 기준은 아직 없다
        self.assertEqual((f['float']['sh'], f['float']['ratio'], f['float']['conflict']), (3172710, 0.3777, False))
        self.assertEqual((f['holders']['sum_post'], f['holders']['total_post'], f['holders']['sum_ok']), (8401071, 8401071, True))
        self.assertEqual((f['mcap']['sh'], f['mcap']['fixed'], f['mcap']['band']), (8401071, 840.1, [1051.3, 1418.8]))
        self.assertEqual(f['unknown'], [])
        self.assertEqual([v['stage'] for v in d['versions']], ['정정', '확정'])
        log_ = [tuple(r) for r in self.con.execute("SELECT step, ok FROM collect_log")]
        self.assertIn(('dart_list', 1), log_)
        self.assertIn(('dart_docs', 1), log_)

    def test_second_run_writes_nothing(self):
        collect.collect_dart(self.con)
        a = self.snapshot()
        collect.collect_dart(self.con)
        self.assertEqual(self.snapshot(), a)                                                # fetched_at 까지 그대로
        with mock.patch.object(sys, 'argv', ['collect.py', '--reparse']):
            collect.collect_dart(self.con)                                                  # 다시 읽어도 내용이 같으면 안 쓴다
        self.assertEqual(self.snapshot(), a)
        self.assertEqual(self.con.execute('SELECT count(*) FROM dart_filing').fetchone()[0], 3)

    def test_fixture_mode_does_not_touch_cache(self):
        with mock.patch.object(dart_ipo, 'CACHE', ROOT / 'tests' / '_no_such_cache'):
            self.assertIn('DOCUMENT', dart_ipo.document(None, 'fixture', '20261208000293')[:200])
            self.assertFalse((ROOT / 'tests' / '_no_such_cache').exists())

    def test_no_key_no_fixture_skips(self):
        os.environ.pop(dart_ipo.FIXTURE_ENV, None)
        collect.collect_dart(self.con)
        self.assertEqual(self.con.execute('SELECT count(*) FROM dart_filing').fetchone()[0], 0)
        r = self.con.execute("SELECT ok, msg FROM collect_log WHERE step='dart_list'").fetchone()
        self.assertEqual((r['ok'], r['msg']), (0, 'DART_API_KEY 없음'))

    def test_fixtures_hold_no_key(self):
        """픽스처에 인증키처럼 보이는 글(40자 16진수)이나 crtfc_key 가 없다"""
        import gzip
        import re
        for p in sorted(API.iterdir()) + sorted((ROOT / 'tests' / 'fixtures' / 'fix5').iterdir()):
            t = (gzip.decompress(p.read_bytes()) if p.suffix == '.gz' else p.read_bytes()).decode('utf-8', 'ignore')
            self.assertNotIn('crtfc_key', t, p.name)
            self.assertIsNone(re.search(r'(?<![0-9a-fA-F])[0-9a-f]{40}(?![0-9a-fA-F])', t), p.name)


if __name__ == '__main__':
    unittest.main()
