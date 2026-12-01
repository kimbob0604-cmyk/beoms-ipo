"""지수 신규상장 특례 레이스 (거래소 방법론 8.2 — 범스보드 docs/research/ipo-index-rules-krx.md)

- 순위: 상장일부터 15매매거래일 일평균 시총이 코스피 보통주 50위(코스피200)·코스닥 30위(코스닥150)·두 시장 합산 50위(KRX300) 안
- 유동 조건: 일평균 유동시총 ≥ 문턱 순위 종목 시총 × 0.5. 유동비율은 1 − 최대주주 등 지분(신고서 매각제한 표 '최대주주 등 소계' 공모 후)으로
  근사한다. KIND 유통가능 비율(VC·기관 확약까지 뺀 값)로는 에임드바이오가 미달로 나와 실제(편입)와 어긋났다(2026-12-01)
- 편입일: 15거래일이 지난 뒤 처음 오는 코스피200 선물 최근월물 최종거래일(분기 3·6·9·12월 둘째 목요일, 휴장이면 그 앞 거래일)의 다음 거래일
- 비교 대상 평균: 같은 날들의 다른 보통주 일평균 시총(범스보드 history.db hp)
- 예상 유입: 추종 자금(신한식 1배 ETF + TR, 범스보드 rebal.json) × 편입 비중(유동시총 ÷ (지수 유동시총 T + 유동시총))
- 정기변경(6·12월): 심사기준일(4·10월 마지막 거래일) 현재 상장 6개월 미만은 제외 → 처음 심사받는 정기변경을 계산
검증: 에임드바이오(2025-12-04 상장) 코스닥150 특례 — 실제 2026-03-13 편입(한국경제 2026-02-27)
"""

import json
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

import dash

CUT = {'KOSPI': 50, 'KOSDAQ': 30}
IDX = {'KOSPI': ('K200', '코스피200'), 'KOSDAQ': ('KQ150', '코스닥150')}
REF = dash.ROOT / '.cache' / 'index_ref.json'


def index_ref() -> Dict:
    """지수별 추종 자금·지수 유동시총(T) — 범스보드 rebal.json 에서 읽고, 없어지면 마지막으로 받아 둔 값"""
    p = dash.DASH_PUBLIC / 'data' / 'rebal.json'
    try:
        d = json.loads(p.read_text(encoding='utf-8'))
        out = {k: {'aum': round((v['aum'].get('etf1') or 0) + (v['aum'].get('tr') or 0), 1), 'T': v.get('T'), 'asof': v['aum'].get('date'),
                   'new': {x['c']: x['n'] for x in v.get('new', [])}, 'event': d.get('event', {}).get('title'),
                   'effective': d.get('event', {}).get('effective')}
               for k, v in d.get('idx', {}).items()}
        REF.parent.mkdir(exist_ok=True)
        REF.write_text(json.dumps(out, ensure_ascii=False), encoding='utf-8')
        return out
    except (OSError, ValueError, KeyError):
        return json.loads(REF.read_text(encoding='utf-8')) if REF.exists() else {}


def trading_days(since: str) -> List[str]:
    h = dash.read_db('history.db')
    out = [r['date'] for r in h.execute('SELECT date FROM hday WHERE date>=? ORDER BY date', (since,))]
    h.close()
    return out


def _next_weekday(d: date) -> date:
    d += timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def expiry_after(day: str, tdays: set) -> str:
    """day 뒤 처음 오는 분기 선물 최종거래일(둘째 목요일, 휴장이면 그 앞 거래일 — 미래 휴일은 모르니 평일로 본다)"""
    d = datetime.strptime(day, '%Y-%m-%d').date()
    y, m = d.year, d.month
    for _ in range(8):
        if m in (3, 6, 9, 12):
            first = date(y, m, 1)
            thu2 = first + timedelta(days=(3 - first.weekday()) % 7 + 7)
            e = thu2
            while tdays and e.isoformat() <= max(tdays) and e.isoformat() not in tdays:
                e -= timedelta(days=1)
            if e > d:
                return e.isoformat()
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return None


def first_review(ld: str) -> Dict:
    """처음 심사받는 정기변경: 심사기준일(4·10월 말) 현재 상장 6개월 이상"""
    d = datetime.strptime(ld, '%Y-%m-%d').date()
    six = date(d.year + (d.month + 6 > 12), (d.month + 6 - 1) % 12 + 1, min(d.day, 28))
    y = six.year
    for cand in (date(y, 4, 30), date(y, 10, 31), date(y + 1, 4, 30)):
        if cand >= six:
            return {'base': cand.isoformat(), 'month': f'{cand.year}년 {6 if cand.month == 4 else 12}월', 'six': six.isoformat()}
    return {}


def race(listed: List[Dict], now_quotes: Dict, upto_days: int = 30, extra: List[str] = ()) -> Dict[str, Dict]:
    """상장 upto_days 거래일 안의 종목(+ extra 코드)마다 특례 레이스. listed 행은 build_listed 결과"""
    ref = index_ref()
    d = dash.read_db('dashboard.db')
    pmax = d.execute('SELECT max(date) m FROM price_daily').fetchone()['m']
    mk = {r['code']: r['market'] for r in d.execute('SELECT code, market FROM price_daily WHERE date=?', (pmax,))}
    d.close()
    h = dash.read_db('history.db')
    out = {}
    for x in listed:
        if not x.get('c') or not x.get('mk'):
            continue
        if (x.get('td') or 999) > upto_days and x['c'] not in extra:
            continue
        days = [r['date'] for r in h.execute('SELECT date FROM hday WHERE date>=? ORDER BY date LIMIT 15', (x['ld'],))]
        tset = set(trading_days(x['ld']))
        live = None
        q = now_quotes.get(x['c'])
        if len(days) < 15 and q and q[2] and q[2] not in days and q[2] >= x['ld']:
            live = (q[2], q[1])                       # 오늘 장중 시세(아직 hp 에 없는 날)
        if not days and not live:
            continue
        qs = ','.join('?' * len(days))
        avg = {r['code']: r['a'] for r in h.execute(f'SELECT code, avg(mcap) a FROM hp WHERE date IN ({qs}) GROUP BY code', days)} if days else {}
        if live:                                       # 오늘 값은 장중 시세로 평균에 넣는다(모든 종목)
            n0 = len(days)
            for c, v in now_quotes.items():
                if v[1] and v[2] == live[0]:
                    avg[c] = ((avg.get(c) or v[1]) * n0 + v[1]) / (n0 + 1) if n0 else v[1]
        me = avg.get(x['c'])
        if not me:
            continue
        nd = len(days) + (1 if live else 0)
        market = x['mk']
        peers = sorted((v for c, v in avg.items() if c != x['c'] and len(c) == 6 and c[5] == '0' and mk.get(c) == market and v), reverse=True)
        both = sorted((v for c, v in avg.items() if c != x['c'] and len(c) == 6 and c[5] == '0' and mk.get(c) in ('KOSPI', 'KOSDAQ') and v), reverse=True)
        cut = CUT[market]
        rank = 1 + sum(1 for v in peers if v > me)
        rank_all = 1 + sum(1 for v in both if v > me)
        cut_mc = peers[cut - 1] if len(peers) >= cut else None
        ffr = x.get('ffr') or x.get('float')            # 1 − 최대주주 등(신고서 공모 후) → 없으면 KIND 유통가능 비율(더 보수적)
        ff = me * ffr if ffr else None
        ok_rank, ok_ff = rank <= cut, (ff is not None and cut_mc is not None and ff >= 0.5 * cut_mc)
        day15 = days[14] if len(days) >= 15 else None
        if not day15:                                  # 아직 15거래일 전 — 남은 날을 평일로 세어 15번째 거래일을 어림한다
            dd = datetime.strptime(days[-1] if days else x['ld'], '%Y-%m-%d').date()
            for _ in range(15 - len(days)):
                dd = _next_weekday(dd)
            day15_est = dd.isoformat()
        exp = expiry_after(day15 or day15_est, tset)
        eff = _next_weekday(datetime.strptime(exp, '%Y-%m-%d').date()).isoformat() if exp else None
        ik, iname = IDX[market]
        r = ref.get(ik) or {}
        w = ff / (r['T'] + ff) if ff and r.get('T') else None
        inflow = round(r['aum'] * w, 1) if w and r.get('aum') else None
        out[x['c']] = {
            'n_days': nd, 'done': nd >= 15, 'avg': round(me, 1), 'rank': rank, 'cut': cut, 'cut_mc': round(cut_mc, 1) if cut_mc else None,
            'rank_all': rank_all, 'ff': round(ff, 1) if ff else None, 'ff_need': round(0.5 * cut_mc, 1) if cut_mc else None,
            'ok_rank': ok_rank, 'ok_ff': ok_ff, 'ok': ok_rank and ok_ff, 'ok_krx300': rank_all <= 50 and ok_ff,
            'index': iname, 'expiry': exp, 'effective': eff, 'day15': day15 or day15_est, 'day15_est': not day15,
            'ffr': ffr, 'ffr_src': '1 − 최대주주 등' if x.get('ffr') else ('KIND 유통가능' if x.get('float') else None),
            'inflow': inflow if ok_rank and ok_ff else None, 'inflow_if': inflow, 'w': round(w, 6) if w else None,
            'aum': r.get('aum'), 'aum_asof': r.get('asof'),
            'review': first_review(x['ld']), 'regular_new': x['c'] in (r.get('new') or {}), 'regular_event': r.get('event'),
            'regular_eff': r.get('effective'),
        }
    h.close()
    return out
