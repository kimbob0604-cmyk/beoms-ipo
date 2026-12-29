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
import filing  # noqa: E402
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
        self.assertEqual(dart_ipo.stats(), {'calls': 1, 'retries': 0, 'list_mismatch': 0})

    def test_no_data_is_empty(self):
        self.assertIsNone(self.call(Sess(Resp(j={'status': '013', 'message': '조회된 데이타가 없습니다.'}))))

    def test_retry_then_ok(self):
        """연결 실패, 429, 5xx 는 기다렸다가 다시 부른다"""
        s = Sess(requests.ConnectionError('x'), Resp(429, headers={'Retry-After': '3'}), Resp(503), Resp(j={'status': '000'}))
        self.assertEqual(self.call(s)['status'], '000')
        self.assertEqual(dart_ipo.stats(), {'calls': 4, 'retries': 3, 'list_mismatch': 0})
        waits = [w for w in self.sleeps if w >= 1]
        self.assertEqual(len(waits), 3)
        self.assertTrue(2 <= waits[0] < 2.6 and 3 <= waits[1] < 3.6 and 8 <= waits[2] < 8.6, waits)      # 2초, Retry-After 3초, 8초

    def test_900_limited_retry_then_gives_up(self):
        """900(알 수 없는 오류): 정해진 횟수만 다시 부르고, 그래도 안 되면 상태를 달아 넘긴다(부른 쪽이 격리한다)"""
        s = Sess(Resp(j={'status': '900', 'message': '정의되지 않은 오류'}))
        with self.assertRaises(dart_ipo.DartError) as e:
            self.call(s)
        self.assertEqual(len(s.calls), dart_ipo.RETRIES)
        self.assertEqual(e.exception.status, '900')
        self.assertNotIsInstance(e.exception, (dart_ipo.DartAuth, dart_ipo.DartQuota, dart_ipo.DartMaintenance, dart_ipo.DartParam))

    def test_maintenance_is_not_retried(self):
        """800(점검): 짧게 다시 부르지 않는다. 회차를 멈추고 뒤로 미룬다"""
        s = Sess(Resp(j={'status': '800', 'message': '점검'}))
        with self.assertRaises(dart_ipo.DartMaintenance):
            self.call(s)
        self.assertEqual(len(s.calls), 1)
        self.assertEqual([w for w in self.sleeps if w >= 1], [])

    def test_param_error_is_not_retried(self):
        """100, 101, 021(요청 값 오류): 다시 불러도 같다"""
        for st in ('100', '101', '021'):
            s = Sess(Resp(j={'status': st, 'message': 'corp_code가 없는 경우 검색기간은 3개월만 가능합니다.'}))
            with self.assertRaises(dart_ipo.DartParam):
                self.call(s)
            self.assertEqual(len(s.calls), 1, st)

    def test_no_file(self):
        """014(파일 없음): 그 원문만 건너뛸 수 있게 따로 알린다"""
        xml = '<?xml version="1.0"?><result><status>014</status><message>파일이 존재하지 않습니다.</message></result>'.encode()
        s = Sess(Resp(content=xml))
        with self.assertRaises(dart_ipo.DartNoFile):
            dart_ipo._request(s, 'document.xml', {'crtfc_key': FAKE, 'rcept_no': '1'}, binary=True)
        self.assertEqual(len(s.calls), 1)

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

    def test_bot_token_not_printed_when_alert_fails(self):
        """텔레그램 연결이 실패해도 토큰이 기록에 남지 않고, 못 보낸 것은 보낸 것으로 적지 않는다 (실제로 보내지 않음, 토큰은 지어낸 값)"""
        import contextlib
        import io
        import sqlite3
        import tempfile
        from pathlib import Path
        from unittest import mock

        import alert
        tok = '12345678:' + 'A' * 35
        con = sqlite3.connect(':memory:')
        con.execute(alert.SCHEMA)
        con.execute("INSERT INTO alert_sent VALUES ('init','','')")
        err = requests.ConnectionError(f"Max retries exceeded with url: /bot{tok}/sendMessage (Caused by X)")
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()) as out:
            data = Path(d) / 'a.json'
            data.write_text('{}')
            with mock.patch.object(alert, 'DATA', data), mock.patch.object(alert, 'target', lambda: (tok, '1', True)), \
                    mock.patch.object(alert, 'events', lambda *a: [('k', '글')]), \
                    mock.patch.object(alert.db, 'connect', return_value=con), mock.patch.object(alert.sys, 'argv', ['alert.py']), \
                    mock.patch.object(alert.requests, 'post', side_effect=err) as post:
                self.assertEqual(alert.main(), 0)
        self.assertEqual(post.call_count, 1)
        self.assertNotIn('A' * 35, out.getvalue())
        self.assertIn('k 실패: Max retries exceeded with url: /bot12345678:***/sendMessage', out.getvalue())
        self.assertIsNone(con.execute("SELECT 1 FROM alert_sent WHERE key='k'").fetchone())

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

    def test_request_params(self):
        """지분증권(C001) + 정정 이력 포함(last_reprt_at=N). 회사는 안 준다.
        pblntf_ty=C 는 같이 보내지 않는다: 실제 응답에서 둘을 함께 보내면 C001 이 무시되고 발행공시 전체(같은 열흘에 24건이 아니라 757건)가 왔다"""
        s = Sess(Resp(j={'status': '000', 'total_page': 1, 'total_count': 1, 'list': [self.ROW(1)]}))
        dart_ipo.list_c001(s, FAKE, date(2026, 12, 1), date(2026, 12, 5), log=lambda *a: None)
        q = s.calls[0][1]
        self.assertEqual((q['pblntf_detail_ty'], q['last_reprt_at'], q['page_count']), ('C001', 'N', 100))
        self.assertNotIn('pblntf_ty', q)
        self.assertEqual((q['bgn_de'], q['end_de']), ('20261201', '20261205'))
        self.assertNotIn('corp_code', q)

    def test_company_query_drops_c001(self):
        """후속 공시 조회: 회사 고유번호 + 발행공시(C), C001 필터 없음. 회사를 주면 기간을 나누지 않는다"""
        rows = [F('20260301000001', '증권신고서(지분증권)'), F('20260410000002', '[발행조건확정]증권신고서(지분증권)'),
                F('20260412000003', '투자설명서'), F('20260425000004', '증권발행실적보고서')]
        s = Sess(Resp(j={'status': '000', 'total_page': 1, 'total_count': 4, 'list': rows}))
        got = dart_ipo.list_company(s, FAKE, '00000001', date(2025, 1, 1), date(2026, 12, 13))
        self.assertEqual(len(got), 4)
        self.assertEqual(len(s.calls), 1)                                   # 2년 가까운 기간도 한 번에
        q = s.calls[0][1]
        self.assertEqual((q['corp_code'], q['pblntf_ty'], q['last_reprt_at']), ('00000001', 'C', 'N'))
        self.assertNotIn('pblntf_detail_ty', q)

    def test_total_count_cross_check(self):
        """받은 접수번호 수가 total_count 와 다르면 그 구간을 한 번 더 받는다. 그래도 다르면 세어 두고 로그에 남긴다"""
        rows = [self.ROW(i) for i in range(250)]
        state = {'pass': 0}

        def page(params, drop_first_pass=True):
            n, pc = int(params['page_no']), int(params['page_count'])
            if n == 1:
                state['pass'] += 1
            chunk = rows[(n - 1) * pc:n * pc]
            if n == 3 and state['pass'] == 1:
                chunk = chunk[:-1]                         # 첫 순회에서 한 줄이 빠진다
            return Resp(j={'status': '000', 'total_page': 3, 'total_count': 250, 'list': chunk})
        s, logs = Sess(page), []
        got = dart_ipo.list_c001(s, FAKE, date(2026, 12, 1), date(2026, 12, 5), log=lambda *a: logs.append(' '.join(map(str, a))))
        self.assertEqual(len(got), 250)                                     # 두 번째 순회에서 채워졌다
        self.assertEqual(len(s.calls), 6)
        self.assertEqual(dart_ipo.stats()['list_mismatch'], 0)

        short = Sess(lambda params: Resp(j={'status': '000', 'total_page': 1, 'total_count': 5, 'list': rows[:4]}))
        got = dart_ipo.list_c001(short, FAKE, date(2026, 12, 1), date(2026, 12, 5), log=lambda *a: logs.append(' '.join(map(str, a))))
        self.assertEqual(len(got), 4)
        self.assertEqual(len(short.calls), 2)                               # 한 번만 더 받고 끝낸다(끝없이 돌지 않는다)
        self.assertEqual(dart_ipo.stats()['list_mismatch'], 1)
        self.assertTrue(any('total_count 5건' in x for x in logs), logs)

    def test_window_saved_before_quota(self):
        """구간을 받을 때마다 저장 함수를 부른다 → 020 으로 멈춰도 앞 구간은 남는다"""
        def page(params):
            if params['bgn_de'] == '20260101':
                return Resp(j={'status': '000', 'total_page': 1, 'total_count': 2, 'list': [self.ROW(1), self.ROW(2)]})
            return Resp(j={'status': '020', 'message': '요청 제한을 초과'})
        saved = []
        with self.assertRaises(dart_ipo.DartQuota):
            dart_ipo.list_c001(Sess(page), FAKE, date(2026, 1, 1), date(2026, 6, 30), log=lambda *a: None,
                               on_window=lambda rows, a, b: saved.append((len(rows), a, b)))
        self.assertEqual(saved, [(2, *next(dart_ipo.windows(date(2026, 1, 1), date(2026, 6, 30))))])    # 첫 구간만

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


class ReviewRules(unittest.TestCase):
    """2026-12-13 검토 반영: 후속 공시 잇기, 받은 데까지와 격리, 원문 해시, 값 단위 반영"""

    def test_followups_only_this_equity_offer(self):
        have = [F('20260301000001', '증권신고서(지분증권)'), F('20260405000002', '[기재정정]증권신고서(지분증권)')]
        rows = have + [F('20260410000003', '[발행조건확정]증권신고서(지분증권)'), F('20260412000004', '투자설명서'),
                       F('20260425000005', '증권발행실적보고서'), F('20260501000006', '철회신고서'),
                       F('20260415000007', '증권신고서(채무증권)'), F('20260416000008', '증권신고서(합병)'),
                       F('20240102000009', '투자설명서'), F('20270301000010', '증권발행실적보고서')]
        got = [r['rcept_no'][-2:] for r in dart_sync.followups(rows, have)]
        self.assertEqual(got, ['01', '02', '03', '04', '05', '06'])          # 채무증권, 합병, 날짜 범위 밖의 투자설명서와 실적보고서는 뺀다
        self.assertEqual(dart_sync.followups(rows[4:6], []), [])             # 지분증권 신고서가 하나도 없으면 잇지 않는다

    def test_checkpoint_and_quarantine(self):
        con = mem()
        now = collect.datetime(2026, 12, 14, 8, 20)
        cp = dart_sync.checkpoint(con)
        self.assertEqual(cp, {'quarantine': {}})
        dart_sync.quarantine(cp, 'corp:00000001', 'estkRs.json: 900 정의되지 않은 오류 (4번 시도)', now)
        self.assertTrue(dart_sync.quarantined(cp, 'corp:00000001', now + timedelta(hours=23)))
        self.assertFalse(dart_sync.quarantined(cp, 'corp:00000001', now + timedelta(hours=25)))          # 하루 뒤 다시 본다
        dart_sync.quarantine(cp, 'corp:00000001', 'x', now)
        self.assertTrue(dart_sync.quarantined(cp, 'corp:00000001', now + timedelta(hours=47)))           # 거듭 실패하면 배로
        cp['retry_after'] = (now + timedelta(hours=3)).isoformat(timespec='seconds')
        dart_sync.save_checkpoint(con, cp)
        back = dart_sync.checkpoint(con)
        self.assertEqual(back['quarantine']['corp:00000001']['n'], 2)
        self.assertIsNotNone(dart_sync.hold_until(back, now + timedelta(hours=1)))
        self.assertIsNone(dart_sync.hold_until(back, now + timedelta(hours=4)))
        dart_sync.release(back, 'corp:00000001')
        self.assertEqual(back['quarantine'], {})

    def test_doc_hash(self):
        a, b = dart_sync.doc_meta('<DOCUMENT>가</DOCUMENT>'), dart_sync.doc_meta('<DOCUMENT>나</DOCUMENT>')
        self.assertEqual(len(a['sha256']), 64)
        self.assertNotEqual(a['sha256'], b['sha256'])
        self.assertEqual(a, dart_sync.doc_meta('<DOCUMENT>가</DOCUMENT>'))

    def test_merge_latest_wins_per_field(self):
        """정정본은 값 단위로: 값마다 그 값을 가진 가장 늦은 판본. 늦은 판본에 없는 값은 앞 판본에서 가져오고(carried),
        발행조건확정보다 앞선 값은 stale 로 표시한다(밴드는 예외: 확정 전 판본에만 있는 것이 정상)"""
        f = lambda v, st='read': {'v': v, 'st': st}                                                   # noqa: E731
        chain = [{'rcept_no': '20260301000001', 'stage': '신고서', 'fields': {'band': f([10000, 12000]), 'offer_sh': f(1000000, 'ok'), 'list_sh': f(9000000, 'ok'), 'pay': f('2026-04-20')}},
                 {'rcept_no': '20260405000002', 'stage': '정정', 'fields': {'band': f([11000, 13000]), 'offer_sh': f(1000000, 'ok'), 'list_sh': f(9000000, 'ok')}},
                 {'rcept_no': '20260410000003', 'stage': '확정', 'fields': {'fixed': f(13000, 'ok'), 'offer_sh': f(850000, 'ok'), 'commit_apply': f(0.12, 'ok')}},
                 {'rcept_no': '20260425000005', 'stage': '발행실적', 'fields': {'commit_alloc': f(0.61, 'ok')}}]
        m = dart_sync.merge_fields(chain, fix_no='20260410000003')
        self.assertEqual((m['band']['v'], m['band']['rcept_no'], m['band']['stale']), ([11000, 13000], '20260405000002', False))     # 정정본의 밴드
        self.assertEqual((m['offer_sh']['v'], m['offer_sh']['carried'], m['offer_sh']['stale']), (850000, False, False))            # 확정본의 공모 주식수
        self.assertEqual((m['list_sh']['v'], m['list_sh']['carried'], m['list_sh']['stale']), (9000000, True, True))                # 확정 전 값만 있다 → 쓰지 않는다
        self.assertEqual((m['pay']['rcept_no'], m['pay']['stale']), ('20260301000001', True))
        self.assertEqual((m['commit_apply']['v'], m['commit_alloc']['v']), (0.12, 0.61))                                           # 신청과 배정은 다른 칸, 다른 출처
        self.assertEqual((m['commit_apply']['stage'], m['commit_alloc']['stage']), ('확정', '발행실적'))
        # stale 값은 확정 계산에 쓰지 않고 사유를 남긴다
        facts = {'price': {'band': None, 'fixed': 13000}, 'schedule': {'sub': None, 'pay': None}, 'offer': {'shares': 850000, 'alloc': None},
                 'mcap': {'sh': None, 'band': None}, 'unknown': ['희망 공모가', '상장 예정 주식수']}
        out = dart_sync.apply_fields(facts, m)
        self.assertEqual(out['price']['band'], [11000, 13000])
        self.assertIsNone(out['mcap']['sh'])
        self.assertEqual(sorted(out['unknown']), ['납입일(확정 전 판본 값만 있음)', '상장 예정 주식수(확정 전 판본 값만 있음)'])

    def test_merge_conflict_falls_back_to_checked_value(self):
        f = lambda v, st: {'v': v, 'st': st}                                                          # noqa: E731
        chain = [{'rcept_no': '20260410000003', 'stage': '확정', 'fields': {'holders': f({'n': 12}, 'ok'), 'float': f({'ratio': 0.31}, 'ok')}},
                 {'rcept_no': '20260412000004', 'stage': '투자설명서', 'fields': {'holders': f({'n': 11}, 'conflict'), 'float': f({'ratio': 0.30}, 'read')}}]
        m = dart_sync.merge_fields(chain, fix_no='20260410000003')
        self.assertEqual((m['holders']['v'], m['holders']['st'], m['holders']['rcept_no']), ({'n': 12}, 'ok', '20260410000003'))     # 합계가 안 맞는 최신본 대신 확인된 앞 판본
        self.assertEqual(m['float']['v'], {'ratio': 0.30})                                                                         # 대조 못 한 것뿐이면 최신본 그대로

    def test_old_sale_is_not_added_to_listed_shares(self):
        """구주매출은 이미 있는 주식을 파는 것 → 상장 예정 주식수 = 공모 전 + 신주(+ 의무인수). 범한메카텍: 27,607,070 + 4,800,000 + 43,859"""
        ok = dart_sync.share_bridge(27607070, 32450929, 8700000, 3900000)
        self.assertEqual((ok['new'], ok['calc'], ok['gap'], ok['ok']), (4800000, 32407070, 43859, True))
        twice = dart_sync.share_bridge(27607070, 32450929 + 3900000, 8700000, 3900000)                 # 구주매출을 한 번 더 더한 값
        self.assertIs(twice['ok'], False)
        self.assertEqual(dart_sync.share_bridge(93556048, 101876048, 10920000, 2600000)['gap'], 0)     # 바이오노트(KIND 상장 전후 주식수)
        self.assertIsNone(dart_sync.share_bridge(1000, 5000, 1000, 0)['ok'])                           # 전환, 행사로 늘어난 경우: 대조 못 함
        self.assertIsNone(dart_sync.share_bridge(None, 5000, 1000, 0))
        ek = {'증권의종류': [{'stkcnt': '8,700,000'}], '매출인에관한사항': [{'slstk': '3,900,000'}]}
        self.assertEqual(dart_sync.old_sale_of(ek, 8700000), 3900000)
        self.assertIsNone(dart_sync.old_sale_of(ek, 8000000))            # 주요정보가 확정을 반영하지 않아 수량이 다르면 쓰지 않는다
        self.assertEqual(dart_sync.old_sale_of({'증권의종류': [{'stkcnt': '850,000'}]}, 850000), 0)
        self.assertIsNone(dart_sync.old_sale_of(None, 850000))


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
        self.con.close()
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

    def filing(self):
        r = self.con.execute("SELECT data FROM kind_detail WHERE kind='filing' AND key='01706509'").fetchone()
        return json.loads(r[0]) if r else None

    def test_keeps_hash_parser_and_field_states(self):
        collect.collect_dart(self.con)
        d = self.filing()
        self.assertEqual(d['parser'], filing.PARSER_VERSION)
        self.assertEqual(sorted(d['docs']), ['20261208000291', '20261208000293'])
        self.assertTrue(all(len(x['sha256']) == 64 and x['len'] > 1000 for x in d['docs'].values()))
        fs = d['fields']
        self.assertEqual(fs['fixed']['v'], 10000)
        self.assertIn(fs['fixed']['st'], ('ok', 'read'))
        self.assertEqual((fs['band']['v'], fs['band']['rcept_no'], fs['band']['carried'], fs['band']['stale']), ([12300, 16600], '20261208000293', False, False))     # 마지막 문서(투자설명서)에도 밴드가 남아 있다
        self.assertEqual((fs['holders']['st'], fs['list_sh']['v'], fs['float']['st']), ('ok', 8401071, 'ok'))
        self.assertNotIn('commit_alloc', fs)                                                 # 실적보고서 전: 배정 기준 값은 아직 없다
        self.assertEqual(fs['commit_apply']['v'], 0.0001)
        v = json.loads(self.con.execute("SELECT data FROM kind_detail WHERE kind='ver' AND key='20261125000586'").fetchone()[0])
        self.assertEqual((v['parser'], len(v['sha256'])), (filing.PARSER_VERSION, 64))
        self.assertIn('band', v['fields'])

    def test_parser_version_change_rereads(self):
        collect.collect_dart(self.con)
        a = self.snapshot()
        with mock.patch.object(filing, 'PARSER_VERSION', 'test-next'):
            collect.collect_dart(self.con)                                                  # --reparse 없이도 다시 읽는다
        self.assertEqual(self.filing()['parser'], 'test-next')
        self.assertNotEqual(self.snapshot(), a)

    def test_followup_linked_by_corp_code(self):
        """C001 목록에 없던 후속 공시(실적보고서)를 회사 고유번호 조회로 잇는다. 원문이 아직 없으면(014) 그 문서만 건너뛴다"""
        extra = F('20261216000111', '증권발행실적보고서', cc='01706509', name='다비오')
        real = dart_ipo.list_company
        with mock.patch.object(dart_ipo, 'list_company', lambda s, key, cc, frm, to: real(s, key, cc, frm, to) + [extra]):
            collect.collect_dart(self.con)
        self.assertEqual(self.con.execute('SELECT count(*) FROM dart_filing').fetchone()[0], 4)
        d = self.filing()
        self.assertIn('20261216000111', d['sig'])                                            # 고른 문서에 들어갔다
        self.assertNotIn('20261216000111', d['docs'])                                        # 원문은 없어서 못 읽었다
        self.assertIsNone(d['facts']['commit']['alloc'])
        self.assertEqual(d['facts']['mcap']['fixed'], 840.1)                                 # 나머지 값은 그대로

    def test_quota_stops_and_keeps_what_it_has(self):
        collect.collect_dart(self.con)
        a = self.snapshot()
        with mock.patch.object(dart_ipo, 'list_c001', side_effect=dart_ipo.DartQuota('list.json: 020 요청 제한 초과', '020')):
            collect.collect_dart(self.con)
        cp = dart_sync.checkpoint(self.con)
        self.assertEqual(cp['stopped']['status'], '020')
        self.assertEqual(self.snapshot(), a)                                                 # 받아 둔 것은 그대로
        self.assertEqual(self.con.execute("SELECT ok FROM collect_log WHERE step='dart_list' ORDER BY rowid DESC LIMIT 1").fetchone()[0], 0)
        collect.collect_dart(self.con)                                                       # 다음 회차: 다시 부르고 표시를 지운다
        self.assertNotIn('stopped', dart_sync.checkpoint(self.con))

    def test_maintenance_defers_next_runs(self):
        with mock.patch.object(dart_ipo, 'list_c001', side_effect=dart_ipo.DartMaintenance('list.json: 800 시스템 점검', '800')):
            collect.collect_dart(self.con)
        cp = dart_sync.checkpoint(self.con)
        self.assertEqual(cp['stopped']['status'], '800')
        self.assertIn('retry_after', cp)
        with mock.patch.object(dart_ipo, 'list_c001') as lst, mock.patch.object(dart_ipo, 'list_company') as lc:
            collect.collect_dart(self.con)                                                   # 미뤄 둔 시각 전: DART 를 부르지 않는다
        lst.assert_not_called()
        lc.assert_not_called()
        cp['retry_after'] = '2000-01-01T00:00:00'
        dart_sync.save_checkpoint(self.con, cp)
        collect.collect_dart(self.con)                                                       # 시각이 지나면 다시 부른다
        self.assertIsNotNone(self.filing())
        self.assertNotIn('retry_after', dart_sync.checkpoint(self.con))

    def test_900_quarantines_one_company(self):
        with mock.patch.object(dart_ipo, 'estk', side_effect=dart_ipo.DartError('estkRs.json: 900 정의되지 않은 오류 (4번 시도)', '900')):
            collect.collect_dart(self.con)
        self.assertIsNone(self.filing())
        cp = dart_sync.checkpoint(self.con)
        self.assertEqual(cp['quarantine']['corp:01706509']['n'], 1)
        with mock.patch.object(dart_ipo, 'estk') as ek:
            collect.collect_dart(self.con)                                                   # 격리 기간: 이 회사는 건너뛴다
        ek.assert_not_called()
        cp['quarantine']['corp:01706509']['until'] = '2000-01-01T00:00:00'
        dart_sync.save_checkpoint(self.con, cp)
        collect.collect_dart(self.con)                                                       # 기간이 지나 성공하면 격리에서 뺀다
        self.assertIsNotNone(self.filing())
        self.assertEqual(dart_sync.checkpoint(self.con)['quarantine'], {})

    def test_param_error_is_logged_not_retried(self):
        with mock.patch.object(dart_ipo, 'list_c001', side_effect=dart_ipo.DartParam('list.json: 100 부적절한 필드 값', '100')) as lst:
            collect.collect_dart(self.con)
        self.assertEqual(lst.call_count, 1)
        self.assertEqual(self.con.execute("SELECT ok FROM collect_log WHERE step='dart_list'").fetchone()[0], 0)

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
