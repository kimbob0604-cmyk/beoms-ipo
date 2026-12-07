"""S7 IPO 보강(extra.py) — 테마 매핑·락업 뒤 편입 후보·외국인 매집·매수 클라이맥스

  cd ~/"Beom's IPO" && python3 -m unittest tests.test_extra
"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import extra  # noqa: E402

THEMES = {'로봇': ['로봇', '토크센서'], 'AI': ['생성형 AI', 'AI'], '수소': ['수소']}


class ThemeTest(unittest.TestCase):
    def test_biz_text_picks_last_overview(self):
        xml = '<P>목차 사업의 개요 ...</P><TITLE>사업의 개요</TITLE><P>가. 개요 당사는 로봇 센서를 만든다</P>' + 'x' * 50
        t = extra.biz_text(xml, 40)
        self.assertTrue(t.startswith('사업의 개요 가. 개요'))
        self.assertIn('로봇', t)
        self.assertEqual(extra.biz_text('내용 없음'), '')

    def test_match_threshold(self):
        # 사업 글에서 한 테마 키워드가 3번 이상 → 엮음
        r = extra.match_themes('', '로봇 로봇 토크센서 설명', THEMES)
        self.assertEqual([x['theme'] for x in r], ['로봇'])
        self.assertEqual(r[0]['hits'], 3)
        # 2번이면 안 엮임
        self.assertEqual(extra.match_themes('', '로봇 로봇', THEMES), [])
        # 제품 칸에 한 번이라도 있으면 엮임
        r = extra.match_themes('수소 충전기', '', THEMES)
        self.assertTrue(r[0]['in_prod'])

    def test_english_keyword_boundary(self):
        # MAIN 안의 AI 는 세지 않는다
        self.assertEqual(extra.match_themes('', 'MAIN MAIN MAIN', {'AI': ['AI']}), [])
        self.assertEqual(len(extra.match_themes('', 'AI AI 와 AI', {'AI': ['AI']})), 1)

    def test_max_themes(self):
        th = {f't{i}': [f'k{i}'] for i in range(6)}
        r = extra.match_themes(' '.join(f'k{i}' for i in range(6)), '', th)
        self.assertEqual(len(r), extra.THEME_MAX)

    def test_mc_change_and_heat(self):
        s = [(f'd{i}', 100.0 + i) for i in range(30)]
        self.assertAlmostEqual(extra.mc_change(s, 20), 129 / 109 - 1)
        self.assertIsNone(extra.mc_change(s, 30))
        mem = [{'chg': {20: 0.2, 60: None}}, {'chg': {20: 0.1, 60: 0.3}}, {'chg': {20: 0.4, 60: None}}, {'chg': {20: None, 60: None}}]
        h = extra.theme_heat(mem)
        self.assertEqual((h['n20'], h['med20'], h['n60'], h['label']), (3, 0.2, 1, '최근 오름'))
        self.assertEqual(extra.heat_label(0.5, 2), '표본 부족')
        self.assertEqual(extra.heat_label(-0.2, 5), '최근 빠짐')
        self.assertEqual(extra.heat_label(0.0, 5), '보합권')


class LockTest(unittest.TestCase):
    LADDER = [{'n': 0, 'u': '일', 'd': '2026-01-01', 'pct': 0.3}, {'n': 3, 'u': '개월', 'd': '2026-04-01', 'pct': 0.6},
              {'n': 6, 'u': '개월', 'd': '2026-07-01', 'pct': 0.8}, {'n': 1, 'u': '년', 'd': '2027-01-01', 'pct': 1.0}]

    def test_state(self):
        s = extra.lock_state(self.LADDER, '2026-08-01')
        self.assertAlmostEqual(s['unlocked'], 0.8)
        self.assertAlmostEqual(s['remain'], 0.2)
        self.assertEqual(s['passed'], 2)
        self.assertAlmostEqual(s['big']['add'], 0.3)          # 3개월 때 +30%
        self.assertEqual(s['next']['d'], '2027-01-01')
        self.assertIsNone(extra.lock_state(None, '2026-08-01'))
        # 아직 아무것도 안 풀린 날: 상장일 행(n=0)은 단계로 세지 않는다
        s0 = extra.lock_state(self.LADDER, '2026-01-02')
        self.assertEqual(s0['passed'], 0)
        self.assertIsNone(s0['big'])

    def test_candidate(self):
        s = extra.lock_state(self.LADDER, '2026-08-01')
        self.assertTrue(extra.lockup_candidate(s, 100, 30)['ok'])             # 100 ≤ 30×4, 남은 20% ≤ 35%
        self.assertFalse(extra.lockup_candidate(s, 130, 30)['near_ok'])       # 120 초과
        s_early = extra.lock_state(self.LADDER, '2026-05-01')                 # 남은 40% > 35%
        self.assertFalse(extra.lockup_candidate(s_early, 50, 30)['lock_ok'])
        self.assertFalse(extra.lockup_candidate(None, 50, 30)['ok'])

    def test_cut_cap(self):
        self.assertEqual(extra.cut_cap({'KOSDAQ': [900, 800, 700]}, 'KOSDAQ', 2), 800)
        self.assertIsNone(extra.cut_cap({'KOSDAQ': [900]}, 'KOSDAQ', 5))


class ForeignTest(unittest.TestCase):
    def test_stats(self):
        rows = [('d1', 1000.0), ('d2', -200.0), ('d3', 0.0), ('d4', None), ('d5', 500.0)]
        s = extra.foreign_stats(rows, 100.0)
        self.assertEqual(s['days'], 4)                            # None 은 뺌
        self.assertEqual(s['up'], 2)
        self.assertAlmostEqual(s['cum'], 13.0)                 # 1300백만원 = 13억
        self.assertAlmostEqual(s['pct_float'], 0.13)
        self.assertAlmostEqual(s['up_ratio'], 0.5)
        self.assertIsNone(extra.foreign_stats([], 100.0))
        self.assertIsNone(extra.foreign_stats([('d1', 1.0)], None)['pct_float'])

    def test_flag_and_rank(self):
        mk = lambda n, cum, r: {'days': n, 'cum': cum, 'up_ratio': r}
        self.assertEqual(extra.foreign_flag(mk(10, 5, 0.9)), '기간 짧음')
        self.assertEqual(extra.foreign_flag(mk(30, 5, 0.6)), '꾸준한 순매수')
        self.assertEqual(extra.foreign_flag(mk(30, 5, 0.4)), '순매수 우위(날 비율 낮음)')
        self.assertEqual(extra.foreign_flag(mk(30, -5, 0.9)), '순매도 우위')
        rows = [{'a': 0.1}, {'a': 0.3}, {'a': None}, {'a': 0.2}]
        extra.rank_by(rows, 'a', 'rk')
        self.assertEqual([r.get('rk') for r in rows], [3, 1, None, 2])


class ClimaxTest(unittest.TestCase):
    def test_climax(self):
        s = [(f'd{i}', 1000.0 - i * 10, tv) for i, tv in enumerate([50, 400, 200, 100, 80, 60, 40, 30, 20, 10])]
        c = extra.climax(s)
        self.assertEqual((c['d'], c['tv'], c['idx']), ('d1', 400.0, 1))
        self.assertTrue(c['early'])                             # 두 번째 날 = 초반
        self.assertEqual(c['days_after'], 8)
        self.assertAlmostEqual(c['chg'], 910 / 990 - 1, places=4)
        self.assertAlmostEqual(c['rec5'], (60 + 40 + 30 + 20 + 10) / 5)
        self.assertAlmostEqual(c['rec_pct'], 32 / 400)
        self.assertIsNone(extra.climax([('d', 1.0, 1.0)]))
        late = extra.climax([(f'd{i}', 100.0, tv) for i, tv in enumerate([1, 1, 1, 1, 1, 1, 9, 2])])
        self.assertFalse(late['early'])


class BuiltFileTest(unittest.TestCase):
    """build_extra.py 가 만든 JSON(있을 때만): 칸 네 개와 문턱 상수가 들어 있다"""

    def test_shape(self):
        f = ROOT / 'public' / 'data' / 'extra.json'
        if not f.exists():
            self.skipTest('extra.json 없음 (python3 build_extra.py)')
        d = json.loads(f.read_text(encoding='utf-8'))
        for k in ('themes', 'lockup', 'foreign', 'climax', 'const', 'price_date'):
            self.assertIn(k, d)
        self.assertEqual(d['const']['NEAR_RANK_MULT'], extra.NEAR_RANK_MULT)
        for t in d['themes']['rows']:
            self.assertGreaterEqual(t['n20'], 0)
            self.assertIn(t['label'], ('최근 오름', '최근 빠짐', '보합권', '표본 부족'))
        for r in d['lockup']['rows']:
            self.assertTrue(r['lock_ok'] and r['near_ok'])


if __name__ == '__main__':
    unittest.main()
