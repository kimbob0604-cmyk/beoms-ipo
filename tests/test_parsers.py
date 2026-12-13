"""KIND 목록·상세와 DART 신고서 표 파서 — 2026-12-01 실제 응답을 저장한 tests/fixtures 로 시험

  cd ~/"Beom's IPO" && python3 -m unittest discover -s tests -t .
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import build  # noqa: E402
import filing  # noqa: E402
import fin  # noqa: E402
import flows  # noqa: E402
import alert  # noqa: E402
import stats  # noqa: E402
import target  # noqa: E402
import kind  # noqa: E402
import race  # noqa: E402

F = ROOT / 'tests' / 'fixtures'


def read(name):
    return (F / name).read_text(encoding='utf-8', errors='ignore')


class KindTest(unittest.TestCase):
    def test_review(self):
        rv = kind.parse_review(read('kind_review.html'))
        self.assertEqual(len(rv), 80)
        r = next(x for x in rv if x['name'] == '넥스아이')
        self.assertEqual((r['list_type'], r['req_date'], r['result_date'], r['status']), ('신규상장', '2026-07-21', '2026-09-17', '상장 승인'))

    def test_offer(self):
        of = kind.parse_offer(read('kind_offer.html'))
        r = next(x for x in of if x['name'] == '하나에어로')
        self.assertEqual((r['bb_from'], r['bb_to'], r['sub_from'], r['list_date'], r['price'], r['amount_m']),
                         ('2026-11-02', '2026-11-06', '2026-11-10', '2026-11-20', 5700, 25080))
        self.assertEqual(next(x for x in of if x['name'] == '이노보테라퓨틱스')['bz_no'], '20260127000410')

    def test_listing(self):
        ls = kind.parse_listing(read('kind_listing.html'))
        self.assertEqual(len(ls), 100)
        r = ls[0]
        self.assertEqual((r['name'], r['list_date'], r['price'], r['shares'], r['isur_cd'], r['bz_no']),
                         ('유캐스트', '2026-11-30', 19000, 5864910, '0175C', '20260318000614'))
        ipo = [x for x in ls if x['list_type'] == '신규상장' and not kind.is_spac(x['name']) and x['price'] is not None]
        self.assertEqual(len(ipo), 65)          # 1년 100건 = 일반 IPO 65 · 스팩 25 · 스팩합병 7 · 이전 1 · 재상장 2

    def test_detail(self):
        d = kind.parse_detail(read('kind_list_ovrvw.html'))
        d.update(kind.parse_detail(read('kind_list_pubofr.html')))
        self.assertEqual(d['유통가능주식수'], '1,820,978 주')
        self.assertEqual((d['shares_before'], d['shares_after']), (5064910, 5864910))
        self.assertEqual(d['amount_모집']['shares'], 800000)
        self.assertEqual(build.ratio_of(d['청약경쟁률']), 0.89)

    def test_names(self):
        self.assertEqual(kind.norm_name('(주)태석광학'), kind.norm_name('태석광학'))
        self.assertTrue(kind.is_spac('신영스팩12호'))
        self.assertTrue(kind.is_spac('우리투자제1호기업인수목적'))


class FilingTest(unittest.TestCase):
    def test_per_confirmed(self):
        r = filing.read(read('dart_alrobot_fix.xml'))
        f = r['formula']
        self.assertEqual(f['model'], 'PER')
        self.assertEqual((f['per_share'], f['band'], f['fixed'], f['shares']), (23076, [15700, 17600], 17600, 12485444))
        self.assertEqual(r['book']['n'], 2227)
        self.assertEqual(r['book']['inst_ratio'], 934.0)
        self.assertAlmostEqual(r['book']['commit'], 0.0113, places=4)
        self.assertAlmostEqual(r['float'], 0.3496, places=4)

    def test_ev_ebitda_layout(self):
        # 열 배치가 '구분·단위·수치·참고' 인 표 — 값이 '수치' 열에서 읽혀야 한다
        f = filing.read(read('dart_hanaaero_fix.xml'))['formula']
        self.assertEqual(f['model'], 'EV/EBITDA')
        self.assertEqual(f['items'][1]['value'], '17.89배')
        self.assertEqual((f['per_share'], f['band'], f['fixed'], f['shares']), (6950, [4700, 5700], 5700, 17729964))


def readgz(name):
    import gzip
    return gzip.decompress((F / name).read_bytes()).decode('utf-8', errors='ignore')


class ProspectusTest(unittest.TestCase):
    """2단계: 최종 투자설명서([기재정정]투자설명서)·증권발행실적보고서"""

    @classmethod
    def setUpClass(cls):
        cls.eu = filing.read(readgz('dart_eucast_prospectus.xml.gz'))
        cls.al = filing.read(readgz('dart_alrobot_prospectus.xml.gz'))

    def test_peers(self):
        p = self.eu['peers']
        self.assertEqual(p['names'], ['알에프에이치아이씨', '쏠리드', '인텔리안테크놀로지스', '와이어블'])
        self.assertEqual((p['values'][0], p['applied']), (37.65, 17.97))
        self.assertEqual(self.al['peers']['applied'], 37.17)          # 'x' 로 적힌 배수

    def test_calc_and_estimates(self):
        c = self.eu['calc']
        self.assertEqual((c['year'], c['raw'], c['rate'], c['pv']), (2028, '16,406 백만원', 0.2, '10,401 백만원'))
        e = self.eu['est']
        self.assertEqual(e['unit'], '억원')
        self.assertEqual([y['y'] for y in e['years']], [2025, 2026, 2027, 2028])
        self.assertEqual((e['sales'][0], e['op'][0], e['ni'][-1]), (59.3, -18.3, 164.1))   # 천원 → 억, (괄호) = 음수

    def test_ladder_two_layouts(self):
        lu = self.eu['ladder']                                     # 서식 1: 누적 | 선택권 포함 누적
        self.assertEqual((lu[0]['n'], lu[0]['sh'], lu[0]['sh_opt']), (0, 2167869, 2198869))
        self.assertEqual((lu[1]['n'], lu[1]['unit']), (15, '일'))
        la = self.al['ladder']                                     # 서식 2: 추가 | 누적
        self.assertEqual((la[1]['n'], la[1]['unit'], la[1]['sh']), (1, '개월', 5098844))
        self.assertEqual((la[-1]['n'], la[-1]['sh'], la[-1]['pct']), (36, 12065688, 1.0))

    def test_major_holder(self):
        self.assertEqual(self.eu['major'], {'pre': 0.2341, 'post': 0.2013})     # 유캐스트 최대주주 등 소계(정정 후 표) 23.41% → 공모 후 20.13%

    def test_ladder_incremental(self):
        # 서식 3(니어스랩): 시점마다 새로 풀리는 수량만 적힌 표 → 더해서 누적으로
        rows = [['구분', '주식수', '유통가능 주식수비율'], ['상장일 유통가능', '2,146,145주', '37.15%'],
                ['상장 후 15일 뒤 유통가능', '642,522주', '11.12%'], ['상장 후 1개월 뒤 유통가능', '569,622주', '9.86%']]
        lad = filing.ladder([rows])
        self.assertEqual([s['sh'] for s in lad], [2146145, 2788667, 3358289])
        self.assertAlmostEqual(lad[-1]['pct'], 0.5813, places=4)

    def test_result_report(self):
        r = filing.result_report(filing.tables(readgz('dart_eucast_result.xml.gz')))
        self.assertEqual(r['alloc'], {'우리사주조합': 0, '기관투자자': 600000, '일반투자자': 88553, '인수회사': 111447, '계': 800000})
        self.assertEqual((r['lock']['6개월확약'], r['lock']['미확약'], r['lock']['계']), (235434, 364556, 600000))

    def test_add_period(self):
        self.assertEqual(build.add_period('2026-11-30', 3, '개월'), '2027-03-01')     # 달 끝(2/28) → 일요일이라 다음 평일
        self.assertEqual(build.add_period('2026-11-18', 15, '일'), '2026-12-03')
        self.assertEqual(build.add_period('2026-11-18', 3, '년'), '2029-11-19')       # 2029-11-18 일요일 → 월요일
        self.assertEqual(build.add_period('2026-11-17', 3, '개월'), '2027-02-17')


class RaceTest(unittest.TestCase):
    def test_expiry_quarterly(self):
        # 에임드바이오: 15번째 거래일 2025-12-24 → 다음 분기 선물 만기 2026-03-12(둘째 목요일) → 편입 3/13 (실제와 같음)
        self.assertEqual(race.expiry_after('2025-12-24', set()), '2026-03-12')
        self.assertEqual(race.expiry_after('2026-11-27', set()), '2026-12-10')
        self.assertEqual(race.expiry_after('2026-12-18', set()), '2027-03-11')

    def test_first_review(self):
        self.assertEqual(race.first_review('2025-12-04')['month'], '2026년 12월')     # 6개월 = 2026-06 → 심사기준일 10월 말
        self.assertEqual(race.first_review('2026-11-30')['month'], '2027년 12월')     # 6개월 = 2027-05-30 > 4월 말


class BuildTest(unittest.TestCase):
    def test_band_pos(self):
        self.assertEqual(build.band_pos(7000, [9600, 11700]), '하단 미만')
        self.assertEqual(build.band_pos(17600, [15700, 17600]), '상단')
        self.assertEqual(build.band_pos(19000, [19000, 23000]), '하단')

    def test_sector(self):
        self.assertEqual(build.sector_of('에이엘로봇', '특수 목적용 기계 제조업', '로봇용 힘/토크센서, 융합 제어장치'), '로봇·자동화')
        self.assertEqual(build.sector_of('유캐스트', '통신 및 방송 장비 제조업', 'LTE 및 5G 통신장비'), '통신·네트워크')
        self.assertEqual(build.sector_of('하나에어로', '항공기,우주선 및 부품 제조업', '항공기 치공구'), '방산·항공우주')

class TargetTest(unittest.TestCase):
    """4단계 목표 시총 — 식·달성률·LTM·유사기업 표 서식"""
    INP = {'m': 35.32, 'e': 116.8, 'a': 0.9279, 'y': 2028, 'd': 0.1, 'h': 1.0, 'r': 0.2, 'dil': 0.0, 'today': '2026-12-01'}

    def test_compute(self):
        # 에이엘로봇 2026-12-01: 2028년 말까지 761일 = 2.08년 → 기본은 1.08년만 10%, 엄격은 2.08년 20%
        t = target.years_to(2028, '2026-12-01')
        self.assertAlmostEqual(t, 761 / 365.25, 6)
        r = target.compute(self.INP)
        core = 35.32 * 116.8 * 0.9279
        self.assertEqual(r['base'], round(core / 1.1 ** (t - 1), 1))
        self.assertEqual(r['strict'], round(core / 1.2 ** t, 1))
        self.assertEqual(target.compute({**self.INP, 'y': None, 'dil': 0.05})['strict'], round(core / 1.05, 1))   # 실적 기준: 할인 없음
        self.assertEqual(target.compute({**self.INP, 'e': None}), {'base': None, 'strict': None})

    def test_js_same(self):
        """화면(target.js)과 서버(target.py)가 같은 값을 낸다"""
        import json
        import shutil
        import subprocess
        if not shutil.which('node'):
            self.skipTest('node 없음')
        cases = [self.INP, {**self.INP, 'y': 2030, 'a': 0.4897, 'r': 0.25, 'dil': 0.0726}, {**self.INP, 'y': 2026},
                 {**self.INP, 'y': None, 'dil': 0.0203}, {**self.INP, 'h': 0.5, 'd': 0.15, 'today': '2027-03-02'}]
        js = (ROOT / 'public' / 'js' / 'target.js').read_text(encoding='utf-8')
        prog = ("global.window={};global.U={};global.localStorage={getItem:()=>null};" + js +
                f";console.log(JSON.stringify({json.dumps(cases)}.map(c=>{{const r=window.Target.compute(c);return [r.base,r.strict]}})))")
        out = json.loads(subprocess.run(['node', '-e', prog], capture_output=True, text=True, check=True).stdout)
        for c, (b, s_) in zip(cases, out):
            r = target.compute(c)
            self.assertAlmostEqual(r['base'], b, delta=0.11)
            self.assertAlmostEqual(r['strict'], s_, delta=0.11)

    def test_eok_anchor(self):
        self.assertAlmostEqual(target.eok_of('16,406 백만원'), 164.06)
        self.assertAlmostEqual(target.eok_of('5,202,396,820원'), 52.0239682)
        self.assertAlmostEqual(target.eok_of('5,363(백만원)'), 53.63)
        self.assertEqual(fin.anchor_of('2026년도 상반기 기준 과거 12개월(LTM) 당기순이익', 249.2), (249.2, 2026, 2))
        self.assertEqual(fin.anchor_of('2026년 1분기 기준 LTM 지배기업지분조정 당기순이익', 211.65), (211.65, 2026, 1))
        self.assertEqual(fin.anchor_of('2025년도 온기조정 당기순이익', 172.8), (172.8, 2025, 4))
        self.assertIsNone(fin.anchor_of('2025년 3분기 연환산 조정 당기순이익', 10.0))

    def test_ltm(self):
        # 원 단위 → 억: load 가 1e8 로 나누므로 여기서는 억 그대로 (cur, cur_add, prev, prev_add)
        rows = {(2025, '11011'): {'ni': (100.0, None, 80.0, None)}, (2026, '11014'): {'ni': (-23.8, 32.8, 91.9, 126.2)}}
        self.assertAlmostEqual(fin.ltm(rows, 'ni')['v'], 100 + 32.8 - 126.2)
        # 작년 연간이 없는 새내기(크리에이츠): 신고서 반기 LTM 249.2 + 3분기 − 작년 3분기
        new = {(2026, '11014'): {'ni': (-23.8, 32.8, 91.9, 126.2)}}
        lt = fin.ltm(new, 'ni', anchor=(249.2, 2026, 2))
        self.assertAlmostEqual(lt['v'], 249.2 - 23.8 - 91.9)
        self.assertEqual(lt['via'], 'anchor')
        self.assertEqual(fin.ltm({}, 'ni', anchor=(50.0, 2026, 2))['via'], 'filing')

    def test_rate(self):
        ytd = lambda est, act, prog, share: {'est': est, 'act': act, 'prog': prog, 'share': share, 'ratio': prog / share}
        avs = [{'y': 2026, 'kind': '3분기 누적', 'acc': {'sales': ytd(308.4, 298.8, 0.969, 0.7087), 'ni': ytd(101.4, 17.8, 0.1751, 0.4966)}}]
        # 공모가에 쓴 해(2026) 실적이 나왔고 순이익 추정이 흑자 → 순이익 달성률 (페스카로)
        self.assertEqual(target.own_rate(avs, 2026)['basis'], 'ni')
        self.assertAlmostEqual(target.own_rate(avs, 2026)['a'], round(0.1751 / 0.4966, 4))
        # 먼 해(2028) → 매출 달성률, 100% 상한 + 마진 경고
        r = target.own_rate(avs, 2028)
        self.assertEqual((r['basis'], r['a']), ('sales', 1.0))
        self.assertIn('마진', r['warn'])

    def test_hist_default(self):
        """달성률 기본값 = 과거 연차별 매출 달성률 × (자기 ÷ 과거 같은 연차), 100% 상한 (2026-12-01 사용자 결정)"""
        hor = {'by': [{'off': 0, 'label': '상장한 해', 'med': 0.76, 'p25': 0.53, 'p75': 0.90, 'n': 87},
                      {'off': 1, 'label': '상장 1년 뒤', 'med': 0.40, 'p25': 0.24, 'p75': 0.56, 'n': 55},
                      {'off': 2, 'label': '상장 2년 뒤 이상', 'med': 0.20, 'p25': 0.12, 'p75': 0.38, 'n': 34}], 'max_off': 2}
        self.assertEqual(target.hist_at(hor, 5)['off'], 2)
        base = lambda own: {'kind': '추정', 'own': own, 'note': [], 'mc': 100.0, 'ms': {},                   # noqa: E731
                            'inp': {**self.INP, 'y': 2028, 'a': None, 'e': 100.0}}
        tg = target.finish(base(None), hor, 2026, None, {})
        self.assertEqual(tg['inp']['a'], 0.2)                        # 실적 없음 → 2년 뒤 이상 중앙
        own = {'basis': 'sales', 'raw': 1.14, 'a': 1.0, 'src': '2026 3분기 누적 매출 달성률 (100% 상한)'}
        tg = target.finish(base(own), hor, 2026, None, {})
        self.assertAlmostEqual(tg['inp']['a'], round(0.2 * 1.14 / 0.76, 4))   # 상장한 해 과거보다 1.5배 잘함
        self.assertEqual((tg['a_lo'], tg['a_hi']), (round(0.12 * 1.5, 4), round(0.38 * 1.5, 4)))
        self.assertEqual(tg['scen']['bear']['a'], tg['a_lo'])

    def test_peer_code(self):
        idx = {'LIG디펜스앤에어로스페이스': '079550', 'MDS테크': '086960', '이지케어텍': '099750'}
        idx = {flows.peer_key(k): v for k, v in idx.items()}
        self.assertEqual(flows.peer_code('엘아이지디펜스앤에어로스페이스', idx), '079550')
        self.assertEqual(flows.peer_code('엠디에스테크', idx), '086960')
        self.assertEqual(flows.peer_code('이지케어텍 주3)', idx), '099750')
        self.assertIsNone(flows.peer_code('산식', idx))

    def test_peer_tables(self):
        # '한계' 설명 표는 건너뛰고, '평균' 줄만 따로 있는 표(래블업)·머리 칸이 빈 표(삼진식품)·'PER 거래배수'(동원파츠)를 읽는다
        limits = [['구분', '한계'], ['PER가치평가', 'PER는 ...'], ['PER 결정요인은', ''], ['평균 PER', '']]
        labl = [['구분', '산식', '와이즈넛', '슈어소프트테크', 'NUTANIX'], ['적용 당기순이익', 'A', '3,238백만원', '11,402백만원', '276백만달러'],
                ['PER', 'E = D÷C', '22.4배', '18.6배', '59.8배'], ['평균', '33.6배']]
        self.assertEqual(filing.peers([labl, limits]), filing.peers([labl]))
        p = filing.peers([labl, limits])
        self.assertEqual((p['names'], p['values'], p['applied']), (['와이즈넛', '슈어소프트테크', 'NUTANIX'], [22.4, 18.6, 59.8], 33.6))
        sam = [['', 'CJ씨푸드', '한성기업', '사조씨푸드'], ['시가총액(백만원)', '98,810', '33,566', '151,868'],
               ['E. 최종 PER (D/C)', '24.43', '22.77', '10.30'], ['평균 PER', '19.17']]
        self.assertEqual(filing.peers([sam])['applied'], 19.17)
        dw = [['구분', '산식', '티씨케이', '하나머티리얼즈'], ['적용주식수(주)', '(B)', '11,179,416', '19,777,674'],
              ['PER', '(E) = (D) / (C)', '34.86', '16.33'], ['PER 거래배수', '22.91']]
        p = filing.peers([dw])
        self.assertEqual((p['values'], p['applied']), ([34.86, 16.33], 22.91))


class StatsAlertTest(unittest.TestCase):
    """5단계 — 사후 수익률(시총으로 잇기)·구간·알림 글"""

    def test_returns_bonus_issue(self):
        # 공모가 10,000 · 첫날 종가 15,000(시총 150억) · 5거래일 뒤 1:1 무상증자로 종가 반 토막이지만 시총 165억 → +65%
        s = [('2026-01-05', 15000, 150.0)] + [(f'2026-01-{6 + i:02d}', 15000, 150.0) for i in range(4)] + [('2026-01-12', 8250, 165.0)]
        ix = [('2026-01-02', 1000.0), ('2026-01-05', 1000.0), ('2026-01-12', 1100.0)]
        r, x = stats.returns(s, '2026-01-05', 10000, ix)
        self.assertEqual(r['d0'], 0.5)
        self.assertEqual(r['d5'], 0.65)
        self.assertAlmostEqual(x['d5'], 1.65 / 1.1 - 1, 4)          # 지수 +10% 를 뺀다
        self.assertNotIn('d20', r)

    def test_bucket_groups(self):
        self.assertEqual(stats.bucket(99, [100, 500, 1000], stats.L4), '100:1 미만')
        self.assertEqual(stats.bucket(1000, [100, 500, 1000], stats.L4), '1,000:1 이상')
        rows = [{'inst': v, 'r': {'d0': rr}, 'x': {}} for v, rr in ((50, 0.1), (700, 0.5), (800, -0.2), (2000, 1.0))]
        g = stats.groups(rows, [stats.DIMS[0]])[0]['b']
        self.assertEqual([b['k'] for b in g], ['100:1 미만', '500~1,000', '1,000:1 이상'])
        self.assertEqual(g[1]['n'], 2)
        self.assertEqual(g[1]['win']['d0'], 0.5)

    def test_alert_text(self):
        from datetime import date
        self.assertEqual(alert.next_bday(date(2026, 12, 4)), date(2026, 12, 7))      # 금 → 월
        x = {'n': '가나', 'band': [10000, 12000], 'mc_band': [800, 960], 'price': 9000, 'mc_fixed': 720, 'inst': 120.5, 'commit': 0.031}
        t = alert.pipe_card(x, '발행조건 확정')
        self.assertIn('밴드 하단 미만', t)
        self.assertIn('기관 120:1', t)
        self.assertNotIn('<i></i>', t)

    def test_close_card(self):
        from datetime import date
        L = [{'n': f'종목{i}', 'ld': '2026-11-0{}'.format(i % 9 + 1), 'td': 10 if i < 2 else 100, 'ch': c, 'chd': '2026-12-01', 'mc': 500.0, 'ret': -0.3}
             for i, c in enumerate([3.0, -6.2, 12.5, -1.0, 0.4, 7.1])]
        data = {'listed': L, 'index_chg': {'KOSDAQ': {'d': '2026-12-01', 'ch': -0.66}}}
        t = alert.close_card(data, date(2026, 12, 1))
        self.assertIn('6종목', t)
        self.assertIn('코스닥 -0.66%', t)
        self.assertIn('<b>-6.2%</b> 종목1', t)                     # ±5% 넘으면 굵게
        rest = t.split('나머지')[1]
        self.assertLess(rest.index('+12.5%'), rest.index('+7.1%'))  # 나머지는 등락률 순
        self.assertEqual(alert.close_card({'listed': [{**x, 'chd': '2026-11-28'} for x in L]}, date(2026, 12, 1)), '')   # 오늘 시세 없으면 안 보냄


class HolderTest(unittest.TestCase):
    """주주별 보유·매각제한·평단 (2026-12-03) — 티앤이코리아 투자설명서 표 서식"""
    T = [['구분', '주주명', '회사와의 관계', '공모전 보유주식', '공모 후', '매각제한기간 (상장일 기준)', '매각제한사유'],
         ['보유주식(A)', '매각제한물량(B)', '유통가능물량(A-B)'],
         ['주식수', '지분율', '주식수', '지분율', '주식수', '지분율', '주식수', '지분율'],
         ['최대주주등', '박기철', '대표이사', '1,330,000', '14.97%', '1,330,000', '11.72%', '1,330,000', '11.72%', '-', '0.00%', '36개월', '주1)'],
         ['소계', '1,330,000', '14.97%', '1,330,000', '11.72%', '1,330,000', '11.72%', '-', '0.00%', '-', '-'],
         ['5% 이상소유주주', '엘리스파트너스 11호 벤처투자조합', '벤처금융', '913,185', '10.28%', '913,185', '8.04%', '456,593', '4.02%', '-', '0.00%', '2개월', '주3)'],
         ['456,592', '4.02%', '3개월', '주3)'],
         ['씨케이디-비에스 스타트업 벤처투자조합', '벤처금융', '906,500', '10.20%', '906,500', '7.99%', '340,326', '3.00%', '225,850', '1.99%', '1개월', '주4)'],
         ['170,162', '1.50%', '2개월', '주4)'], ['170,162', '1.50%', '3개월', '주4)'],
         ['장원선', '등기임원', '469,680', '5.40%', '469,680', '4.57%', '469,680', '4.57%', '-', '-', '상장일로부터 1년', '(주2)'],
         ['469,680', '5.40%', '469,680', '4.57%', '469,680', '4.57%', '', '', '상장일로부터 3년', '(주1)']]
    ISS = [['발행일자', '발행형태 및 방식', '주식종류', '총 발행수량', '주당발행가액', '발행후 총 유통주식수', '발행 관련 중요 계약 조건', '주요 투자자 및 행사자'],
           ['보통주', '우선주', '합계'],
           ['2023-03-31', '유상증자', '보통주', '50,000', '40,000', '758,810', '356,960', '1,115,770', '코메스 20-1 소재부품장비 투자조합'],
           ['2023-07-12', '전환상환우선주보통주 전환', '보통주', '16,666', '-', '825,476', '306,960', '1,132,436', '-'],
           ['2025-12-10', '유상증자', '보통주', '45,455', '55,000', '945,931', '306,960', '1,269,391', '앨리스파트너스 11호 벤처투자조합'],
           ['2026-04-10', '무상증자', '보통주', '5,774,586', '-', '6,737,017', '1,933,890', '8,885,737', '-']]

    def test_holders(self):
        h = filing.holders([self.T])
        by = {r['n']: r for r in h['rows']}
        self.assertEqual(len(h['rows']), 4)                                   # 소계 줄은 뺀다
        self.assertEqual([(t['sh'], t['n']) for t in by['엘리스파트너스 11호 벤처투자조합']['tr']], [(456593, 2), (456592, 3)])
        ck = by['씨케이디-비에스 스타트업 벤처투자조합']
        self.assertEqual((ck['free'], [t['n'] for t in ck['tr']]), (225850, [1, 2, 3]))
        self.assertTrue(all(r['ok'] for r in h['rows']))
        self.assertEqual(by['장원선']['tr'], [{'sh': 469680, 'n': 3, 'u': '년'}])   # 1년 + 3년 겹침 → 긴 쪽
        self.assertEqual(filing.period_of('상장일로부터 2년6개월'), {'n': 30, 'u': '개월'})
        self.assertIsNone(filing.period_of('주3)'))

    def test_issues_avg(self):
        iss = filing.issues([self.ISS])
        self.assertEqual([i['adj'] for i in iss], [5714.3, None, 7857.1, None])       # 무상증자 1:6 (총 주식 7배) 반영
        a = build.avg_cost('엘리스파트너스 11호 벤처투자조합', iss)                       # 앨리스 ↔ 엘리스
        self.assertEqual((a['v'], a['src']), (7857.1, '계산'))
        self.assertEqual(build.avg_cost('코메스 2022-1 소재부품장비 투자조합', iss)['v'], 5714.3)   # 20-1 ↔ 2022-1
        self.assertIsNone(build.avg_cost('박기철', iss))

    def test_unlock_card(self):
        data = {'listed': [{'c': '0000A0', 'n': '가나', 'tv20': 10.0, 'mc': 1000.0, 'ret': -0.2}]}
        evs = [{'d': '2026-12-29', 'c': '0000A0', 'n': '가나', 'k': '상장 2개월 뒤', 'sh': 100000, 'val': 30.0, 'pct': 0.05,
                'who': [{'n': '어느조합', 'sh': 60000, 'avg': 5000.0, 'mult': 2.5}]},
               {'d': '2026-12-29', 'c': '0000A0', 'n': '가나', 'k': '기관 1개월 확약', 'sh': 20000, 'val': 6.0, 'pct': 0.01}]
        t = alert.unlock_card(evs, data, 'H')
        self.assertIn('상장 2개월 뒤 + 기관 1개월 확약', t)
        self.assertIn('120,000주', t)
        self.assertIn('<b>3.6배</b>', t)                                      # 36억 ÷ 20일 평균 10억
        self.assertIn('평단 5,000원 · 지금 2.5배', t)


if __name__ == '__main__':
    unittest.main()
