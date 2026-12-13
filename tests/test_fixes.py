"""2026-12-13 에 고친 오류 다섯 건의 회귀 테스트. 값은 모두 DART 원문을 사람이 대조해 확인한 것이다.

  cd ~/"Beom's IPO" && python3 -m unittest tests.test_fixes

  ① 신청 단계 의무보유 확약 비율   신고서 '의무보유 확약기간별 수요예측 참여내역' 의 합계 열(국내 + 외국)
       하나에어로 투자설명서 20261109000166: 미확약 3,325,160,000 / 전체 3,469,561,000 → 확약 4.16%
       인터엑스 [기재정정]투자설명서 20261208000139: 미확약 150,729,500 / 전체 150,852,500 → 0.08%
       다비오 [기재정정]투자설명서 20261208000293: 확약 5,000 / 전체 47,355,000 → 0.01%
  ② 하나에어로 배정 의무보유 확약   증권발행실적보고서 20261113000458: 6개월 597,478 + 3개월 15,824 + 1개월 91,275 + 15일 1,694,200
       + 미확약 901,223 = 계 3,300,000 → 배정 기준 확약 72.69%
  ③ 다비오 상장 유통물량           [기재정정]투자설명서 정정 후 주주별 표 합계: 유통가능 3,172,710 / 상장 예정 8,401,071 = 37.77%
       (전에는 정정 전 문단의 '1개월 뒤 누적 49.74%' 를 읽었다)
  ④ 엠비디 주주 합계              투자설명서 20261110000261 주주별 표: 공모 후 합계 14,342,238 (공모주주 2,000,000 포함)
       (전에는 '소 계(9인)' 줄을 주주로 읽고 '기타 65인' 줄이 한 칸 밀려 15,408,691.96)
  ⑤ 다비오, 인터엑스 시가총액      공모가 × 상장 예정 주식수: 다비오 10,000 × 8,401,071 = 840.1억, 인터엑스 8,000 × 14,004,955 = 1,120.4억
       (전에는 공모가 산정표의 희석 포함 적용 주식수 8,925,821 / 14,124,955 를 곱해 892.6억 / 1,130.0억)
"""
import gzip
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import build  # noqa: E402
import filing  # noqa: E402

F5 = ROOT / 'tests' / 'fixtures' / 'fix5'
API = ROOT / 'tests' / 'fixtures' / 'dart_api'


def gz(p: Path) -> str:
    return gzip.decompress(p.read_bytes()).decode('utf-8', errors='ignore')


DOC = {}


def doc(name: str) -> dict:
    """픽스처 하나를 읽은 결과(한 번만 읽는다)"""
    if name not in DOC:
        src = {'dabio': API / '20261208000293.xml.gz', 'dabio_fix': API / '20261208000291.xml.gz',
               'dabio_before': API / '20261125000586.xml.gz'}.get(name) or F5 / f'{name}.xml.gz'
        DOC[name] = filing.read(gz(src))
    return DOC[name]


class Fix1CommitAtApply(unittest.TestCase):
    """① 신청 단계 확약 비율 = 1 − 미확약 ÷ 전체 신청 수량 (합계 열)"""

    def test_hanaaero(self):
        b = doc('hanaaero_book')['book']
        self.assertEqual(b['qty'], 3469561000)
        self.assertEqual(b['commit_qty'], 144401000)             # 3,469,561,000 − 3,325,160,000
        self.assertAlmostEqual(b['commit'], 0.0416, places=4)
        self.assertEqual(b['commit_src'], '합계 열')
        self.assertTrue(b['commit_ok'])                          # 기간별 + 미확약 = 합계

    def test_interx(self):
        b = doc('interx')['book']
        self.assertEqual((b['qty'], b['commit_qty']), (150852500, 123000))
        self.assertAlmostEqual(b['commit'], 0.0008, places=4)

    def test_dabio(self):
        b = doc('dabio')['book']
        self.assertEqual((b['qty'], b['commit_qty']), (47355000, 5000))
        self.assertAlmostEqual(b['commit'], 0.0001, places=4)

    def test_mbd_zero(self):
        b = doc('mbd')['book']
        self.assertEqual(b['commit'], 0.0)
        self.assertTrue(b['commit_ok'])

    def test_never_guess(self):
        """전체 신청 수량과 맞는 열을 못 찾으면 비율을 내지 않는다(일부 표만으로 어림하지 않는다)"""
        tbs = [[['구분', '국내', '국내'], ['6개월', '10', '1,000'], ['미확약', '90', '9,000'], ['합계', '100', '10,000']]]
        self.assertIsNone(filing.commit_ratio(tbs, 55555)['commit'])
        self.assertAlmostEqual(filing.commit_ratio(tbs, 10000)['commit'], 0.1, places=4)

    def test_foreign_not_double_counted(self):
        """국내 표 뒤에 (외국 + 합계) 표가 이어질 때 합계 묶음을 한 번만 센다. 전에는 유형 열을 다 더해 외국과 합계가 겹쳤다"""
        dom = [['구분', '운용사', '운용사'], ['건수', '수량'], ['3개월', '1', '100'], ['미확약', '9', '900'], ['합계', '10', '1,000']]
        frn = [['외국', '외국', '합계', '합계'], ['건수', '수량', '건수', '수량'], ['0', '0', '1', '100'], ['5', '500', '14', '1,400'], ['5', '500', '15', '1,500']]
        r = filing.commit_ratio([dom, frn], 1500)
        self.assertAlmostEqual(r['commit'], round(100 / 1500, 4), places=4)


class Fix2AllocLock(unittest.TestCase):
    """② 배정 단계 확약: 줄 이름이 '6개월', '15일' 뿐인 실적보고서도 읽는다"""

    def test_hanaaero(self):
        r = filing.result_report(filing.tables(gz(F5 / 'hanaaero_result.xml.gz')))
        self.assertEqual(r['lock'], {'6개월확약': 597478, '3개월확약': 15824, '1개월확약': 91275, '15일확약': 1694200, '미확약': 901223, '계': 3300000})
        self.assertTrue(r['lock_ok'])
        self.assertAlmostEqual(r['lock_commit'], 0.7269, places=4)          # 1 − 901,223 ÷ 3,300,000

    def test_mbd_all_free(self):
        r = filing.result_report(filing.tables(gz(F5 / 'mbd_result.xml.gz')))
        self.assertEqual((r['lock']['미확약'], r['lock']['계'], r['lock_commit']), (1500000, 1500000, 0.0))

    def test_screen_rows(self):
        """화면용: 기간별 줄 4개, 미확약, 배정 기준 비율이 같이 나간다"""
        res = filing.result_report(filing.tables(gz(F5 / 'hanaaero_result.xml.gz')))
        v = build.doc_view({'result': res}, None, '2026-11-20', 5700, None, 17729964)
        self.assertEqual([(x['k'], x['sh']) for x in v['lock']], [('15일', 1694200), ('1개월', 91275), ('3개월', 15824), ('6개월', 597478)])
        self.assertEqual((v['lock_total'], v['lock_free'], v['lock_commit'], v['lock_ok']), (3300000, 901223, 0.7269, True))

    def test_two_ratios_are_separate(self):
        """신청 기준과 배정 기준은 이름이 다른 칸으로 나간다(하나에어로 4.16% 와 72.69%)"""
        fl = {'book': doc('hanaaero_book')['book'], 'result': filing.result_report(filing.tables(gz(F5 / 'hanaaero_result.xml.gz')))}
        c = build.commit_view(fl)
        self.assertEqual((c['commit'], c['commit_alloc'], c['commit_chk']), (0.0416, 0.7269, False))

    def test_unreadable_is_flagged(self):
        c = build.commit_view({'book': {'n': 10, 'qty': 1000, 'commit': None}})
        self.assertEqual((c['commit'], c['commit_chk']), (None, True))


class Fix3Float(unittest.TestCase):
    """③ 상장일 유통 물량: 정정 후 표가 먼저, 누적 문장은 읽지 않는다"""

    def test_dabio(self):
        r = doc('dabio')
        fi = r['float_info']
        self.assertEqual((fi['sh'], fi['total'], fi['src']), (3172710, 8401071, '주주별 표 합계'))
        self.assertAlmostEqual(r['float'], 0.3777, places=4)
        self.assertFalse(fi['conflict'])
        self.assertEqual(set(fi['cands'].values()), {0.3777})                # 주주별 표, 유통 사다리, 문장이 모두 같은 값

    def test_old_bug_text_is_in_fixture(self):
        """고치기 전에 잡히던 정정 전 문단('누적 49.74%')이 픽스처에 그대로 있다 → 그래도 37.77% 가 나와야 한다"""
        x = gz(API / '20261208000293.xml.gz')
        self.assertIn('49.74', filing.clean(x))
        self.assertNotIn(0.4974, [round(o['ratio'], 4) for o in filing.float_sentences(x)])

    def test_before_fix_version(self):
        """확정 전 판본은 그때의 값(공모 1,000,000주 기준 38.88%)"""
        r = doc('dabio_before')
        self.assertAlmostEqual(r['float'], 0.3888, places=4)
        self.assertEqual(r['list_sh']['sh'], 8547071)

    def test_bad_total_row_is_not_used(self):
        """합계 줄이 어긋난 표(매각제한 + 유통가능 ≠ 보유)는 근거로 쓰지 않는다"""
        hold = {'total': {'pre': 100, 'post': 1000, 'rst': 900, 'free': 2183}}
        self.assertIsNone(filing.float_info('', None, hold))
        lad = [{'n': 0, 'unit': '일', 'sh': 300, 'pct': 0.3}, {'n': 1, 'unit': '년', 'sh': 1000, 'pct': 1.0}]
        self.assertEqual(filing.float_info('', lad, hold)['src'], '유통 사다리 표')


class Fix4HolderSum(unittest.TestCase):
    """④ 주주 합계: 읽은 주주 줄(공모주주 포함)의 공모 후 보유 합 = 표의 '합계' 줄"""

    def check(self, name, total, pub, n=None):
        h = doc(name)['holders']
        self.assertEqual(h['total']['post'], total)
        self.assertEqual(h['sum_post'], total)
        self.assertEqual(h['pub_post'], pub)
        self.assertTrue(h['sum_ok'])
        self.assertEqual(h['ok'], len(h['rows']))                             # 줄마다 유통가능 + 매각제한 = 보유
        if n:
            self.assertEqual(len(h['rows']), n)
        return h

    def test_mbd(self):
        h = self.check('mbd', 14342238, 2000000)
        names = [r['n'] for r in h['rows']]
        self.assertFalse([n for n in names if '소' in n and '계' in n])       # '소 계(9인)' 은 주주가 아니다
        etc = next(r for r in h['rows'] if r['n'].startswith('기타 65인'))
        self.assertEqual(etc['post'], 1466182)                                # 전에는 지분율 11.96 이 주식수로 읽혔다
        v = build.holder_view({'holders': h}, '2026-11-21', 7000, 14342238, None)
        self.assertEqual((v['sum'], v['pub'], v['total'], v['sum_ok']), (12342238, 2000000, 14342238, True))

    def test_dabio(self):
        h = self.check('dabio', 8401071, 850000)
        pub = next(r for r in h['rows'] if r['pub'])
        self.assertEqual((pub['n'], pub['rel'], pub['post']), ('공모주주', '신주모집', 850000))      # 전에는 한 칸 밀려 0주로 읽혔다

    def test_interx(self):
        h = self.check('interx', 14004955, 2400000)
        uw = next(r for r in h['rows'] if r['n'] == '한국투자증권' and r['rel'] == '의무인수분')
        self.assertEqual(uw['post'], 96000)                                   # 의무인수 72,000(3개월) + 추가 24,000(6개월)
        self.assertEqual([(t['sh'], t['n'], t['u']) for t in uw['tr']], [(72000, 3, '개월'), (24000, 6, '개월')])

    def test_subtotal_rows(self):
        for lead in (['소 계(9인)'], ['소계 (22인)'], ['최대주주등 소계'], ['소 계']):
            self.assertEqual(filing.sub_kind(lead), 'sub', lead)
        for lead in (['합계'], ['공모 후 합계'], ['총 계']):
            self.assertEqual(filing.sub_kind(lead), 'total', lead)
        self.assertIsNone(filing.sub_kind(['기타 65인']))

    def test_mismatch_is_flagged(self):
        self.assertIs(filing._sum_ok(900, {'post': 1000, 'rst': 700, 'free': 300}), False)
        self.assertIsNone(filing._sum_ok(900, {'post': 1000, 'rst': 700, 'free': 999}))      # 합계 줄 자체가 어긋남: 대조 못 함
        self.assertIsNone(filing._sum_ok(900, None))
        self.assertIs(filing._sum_ok(1000, {'post': 1000, 'rst': 0, 'free': 0}), True)


class Fix5MarketCap(unittest.TestCase):
    """⑤ 상장 전 시가총액 = 공모가 × 상장 예정 주식수 (희석 포함 적용 주식수가 아니다)"""

    def view(self, name, price, band, pre=None):
        r = doc(name)
        fl = {'list_sh': r['list_sh'], 'versions': [{'stage': '정정', 'list_sh': pre}] if pre else []}
        return build.mcap_view(fl, {'shares': (r['formula'] or {}).get('shares')}, band, price)

    def test_dabio(self):
        m = self.view('dabio', 10000, [12300, 16600], pre=8547071)
        self.assertEqual((m['sh'], m['sh_src']), (8401071, '주주별 표 합계'))
        self.assertEqual(m['mc_fixed'], 840.1)
        self.assertEqual(m['mc_band'], [1051.3, 1418.8])                      # 밴드는 확정 전 판본의 8,547,071주로

    def test_interx(self):
        m = self.view('interx', 8000, [10000, 13000], pre=14598955)
        self.assertEqual((m['sh'], m['mc_fixed']), (14004955, 1120.4))
        self.assertEqual(m['mc_band'], [1459.9, 1897.9])

    def test_listing_shares_sources_agree(self):
        for name, sh in (('dabio', 8401071), ('interx', 14004955), ('mbd', 14342238)):
            ls = doc(name)['list_sh']
            self.assertEqual(ls['sh'], sh, name)
            self.assertGreaterEqual(ls['agree'], 2, name)                     # 주주별 표와 유통 사다리 표가 같은 값

    def test_fallback_is_labelled(self):
        """상장 예정 주식수를 못 읽으면 적용 주식수로 대신하되 출처에 그렇게 적는다(화면에 '확인 필요')"""
        m = build.mcap_view({}, {'shares': 8925821}, None, 10000)
        self.assertEqual(m['mc_fixed'], 892.6)
        self.assertIn('희석', m['sh_src'])

    def test_offer_terms(self):
        """확정 뒤 공모 조건: 다비오 850,000주 × 10,000원 = 85억(KIND 공모금액과 같다), 인터엑스 2,400,000주 × 8,000원 = 192억"""
        o = doc('dabio')['offer']
        self.assertEqual((o['sec']['shares'], o['sec']['price'], o['sec']['amount']), (850000, 10000, 8500000000))
        self.assertEqual((o['sched']['sub_from'], o['sched']['sub_to'], o['sched']['pay']), ('2026-12-09', '2026-12-10', '2026-12-14'))
        self.assertEqual((o['alloc']['일반청약자']['sh'], o['alloc']['기관투자자']['sh'], o['alloc_ok']), ([212500, 212500], [637500, 637500], True))
        o = doc('interx')['offer']
        self.assertEqual((o['sec']['shares'], o['sec']['price'], o['sec']['amount']), (2400000, 8000, 19200000000))
        self.assertEqual((o['sched']['sub_from'], o['sched']['sub_to']), ('2026-12-09', '2026-12-10'))      # '2026.12.9(수)~12.10(목)'


if __name__ == '__main__':
    unittest.main()
