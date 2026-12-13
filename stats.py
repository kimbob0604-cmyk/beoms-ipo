"""5단계: 사후 통계 (docs/ipo-plan.md 3절 '사후 통계' 탭) → public/data/stats.json

표본: 2022-01 부터 상장한 국장 일반 IPO 전부(최근 1년 + collect.py --hist 로 받은 과거). 표본 수와 기간을 같이 적고 과장하지 않는다.
- 상장 후 수익률: 공모가 대비, 상장일·5·20·60·120·250거래일 뒤. 첫날은 종가 ÷ 공모가, 그 뒤는 시총 변화를 이어 붙인다
  (무상증자·액면분할이 흔해 종가로 이으면 틀린다 — 시총은 안 바뀜). 지수 대비 = 같은 기간 코스피·코스닥(상장 전날 기준)을 뺀 값.
- 조건별 구간: 기관 경쟁률 · 확약 비율 · 상장일 유통 비율 · 공모 금액 · 밴드 위치 · 청약 경쟁률 · 구주매출 · 시장 · 공모가 산정 방식 · 상장 연도.
- 해제 전후: 신고서 유통 사다리·실적보고서 기관 확약의 해제일 앞뒤 시총 변화(해제 전날 기준, 지수 대비) — 종류·크기별.
- 추정 달성률: 신고서 추정 연도가 끝난 회사의 실제(DART 연간) ÷ 추정 — 상장 연도로부터 몇 해 뒤 추정인지에 따라.
"""

import json
import statistics
from datetime import date, datetime
from pathlib import Path
from typing import Dict, List, Optional

import build
import dash
import fin
import kind

ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'public' / 'data' / 'stats.json'
FROM = '2022-01-01'
HOR = [('d0', 0), ('d5', 5), ('d20', 20), ('d60', 60), ('d120', 120), ('d250', 250)]


def med(v):
    v = [x for x in v if x is not None]
    return round(statistics.median(v), 4) if v else None


def q(v, p):
    v = sorted(x for x in v if x is not None)
    if not v:
        return None
    k = (len(v) - 1) * p
    lo = int(k)
    hi = min(lo + 1, len(v) - 1)
    return round(v[lo] + (v[hi] - v[lo]) * (k - lo), 4)


def code_map(rows):
    """KIND 회사코드+0 → 범스보드 hname 에 있으면 그것, 없으면 이름으로"""
    h = dash.read_db('history.db')
    hn = {r['code']: dict(r) for r in h.execute('SELECT * FROM hname')}
    h.close()
    byname = {}
    for c, r in hn.items():
        if len(c) == 6 and c[5] == '0':
            byname.setdefault(kind.norm_name(r['name'] or ''), c)
    out = {}
    for r in rows:
        c = (r['isur_cd'] or '') + '0'
        if c not in hn:
            c = byname.get(kind.norm_name(r['name']), c)
        out[r['name'] + '|' + r['list_date']] = (c, hn.get(c, {}).get('market'))
    return out


def series(codes):
    h = dash.read_db('history.db')
    out = {}
    q_ = ','.join('?' * len(codes))
    for r in h.execute(f'SELECT code, date, close, mcap FROM hp WHERE code IN ({q_}) AND date>=? ORDER BY date', (*codes, FROM)):
        out.setdefault(r['code'], []).append((r['date'], r['close'], r['mcap']))
    idx = {}
    for r in h.execute('SELECT code, date, close FROM hidx WHERE date>=? ORDER BY date', ('2021-10-01',)):
        idx.setdefault(r['code'], []).append((r['date'], r['close']))
    h.close()
    return out, idx


def idx_at(ix, d, before=False):
    """지수 종가 — d 당일(없으면 앞), before 면 d 전날까지의 마지막"""
    v = None
    for dd, c in ix:
        if dd > d or (before and dd == d):
            break
        v = c
    return v


def band_pos(price, band):
    return build.band_pos(price, band)


def returns(s, ld, price, ix):
    """{'d0': 공모가 대비, …}, {'d0': 지수 대비 초과, …}"""
    s = [x for x in s if x[0] >= ld and x[2]]
    if not s or not price or not s[0][1]:
        return {}, {}
    i0 = idx_at(ix, ld, before=True) if ix else None
    r, x = {}, {}
    first = s[0][1] / price
    for k, n in HOR:
        if n >= len(s):
            continue
        v = first * s[n][2] / s[0][2]
        r[k] = round(v - 1, 4)
        if i0:
            iv = idx_at(ix, s[n][0])
            if iv:
                x[k] = round(v / (iv / i0) - 1, 4)
    return r, x


def bucket(v, edges, labels):
    if v is None:
        return None
    for e, l in zip(edges, labels):
        if v < e:
            return l
    return labels[-1]


L4 = ['100:1 미만', '100~500', '500~1,000', '1,000:1 이상']
L5 = ['5% 미만', '5~15%', '15~30%', '30% 이상']
L6 = ['25% 미만', '25~35%', '35~45%', '45% 이상']
L7 = ['200억 미만', '200~500억', '500~1,000억', '1,000억 이상']
DIMS = [   # (키, 이름, 구간 함수, 구간 순서 — None 이면 이름순)
    ('inst', '기관 경쟁률', lambda r: bucket(r.get('inst'), [100, 500, 1000], L4), L4),
    ('commit', '의무보유 확약 비율(신청 수량 기준)', lambda r: bucket(r.get('commit'), [0.05, 0.15, 0.30], L5), L5),
    ('float', '상장일 유통 가능 비율', lambda r: bucket(r.get('float'), [0.25, 0.35, 0.45], L6), L6),
    ('amt', '공모 금액', lambda r: bucket(r.get('amt'), [200, 500, 1000], L7), L7),
    ('bpos', '공모가 밴드 위치', lambda r: r.get('bpos'), ['하단 미만', '하단', '밴드 안', '상단', '상단 초과']),
    ('sub', '일반 청약 경쟁률', lambda r: bucket(r.get('sub'), [100, 500, 1000], L4), L4),
    ('old', '구주매출', lambda r: None if r.get('old') is None else ('있음' if r['old'] > 0 else '없음'), ['없음', '있음']),
    ('mk', '시장', lambda r: {'KOSPI': '코스피', 'KOSDAQ': '코스닥'}.get(r.get('mk')), ['코스피', '코스닥']),
    ('basis', '공모가 산정', lambda r: r.get('basis'), ['추정 이익', '실적 PER', 'EV/EBITDA', 'PSR', 'PBR']),
    ('y', '상장 연도', lambda r: r.get('ld', '')[:4] or None, None),
]


def groups(rows, dims=None):
    out = []
    for key, label, f, order in dims or DIMS:
        by = {}
        for r in rows:
            k = f(r)
            if k is not None:
                by.setdefault(k, []).append(r)
        ks = [k for k in (order or sorted(by)) if k in by] + [k for k in sorted(by) if order and k not in order]
        bs = []
        for k in ks:
            g = by[k]
            nh = {h: sum(1 for r in g if r['r'].get(h) is not None) for h, _ in HOR}
            bs.append({'k': k, 'n': len(g), 'nh': nh,
                       'med': {h: med([r['r'].get(h) for r in g]) for h, _ in HOR},
                       'xmed': {h: med([r['x'].get(h) for r in g]) for h, _ in HOR},
                       'win': {h: round(sum(1 for r in g if (r['r'].get(h) if r['r'].get(h) is not None else -1) > 0) / nh[h], 3) if nh[h] else None
                               for h, _ in HOR}})
        out.append({'key': key, 'label': label, 'b': bs})
    return out


# ---------- 해제 전후 ----------
def unlock_events(rows, ser, idx):
    out = []
    for r in rows:
        v = r.pop('_doc', None)
        s = ser.get(r['c'])
        if not v or not s:
            continue
        lsh = r.get('lsh')
        ev = []
        for z in v.get('ladder') or []:
            if z['n'] and z.get('d') and z['add'] and lsh:
                mo = z['n'] * (12 if z['u'] == '년' else 1) if z['u'] in ('개월', '년') else z['n'] / 30
                kind_ = '상장 1개월' if mo <= 1.5 else '상장 3개월' if mo <= 4 else '상장 6개월' if mo <= 8 else '상장 1년 이상'
                ev.append((z['d'], kind_, z['add'] / lsh))
        for z in v.get('lock') or []:
            if z.get('d') and z['sh'] and lsh:
                kk = {'15일': '기관 15일', '1개월': '기관 1개월', '3개월': '기관 3개월', '6개월': '기관 6개월'}.get(z['k'], f"기관 {z['k']}")
                ev.append((z['d'], kk, z['sh'] / lsh))
        ix = idx.get(r.get('mk') or 'KOSDAQ') or []
        dates = [x[0] for x in s]
        for d, k, pct in ev:
            if pct < 0.005 or d > dates[-1]:
                continue
            i = next((j for j, dd in enumerate(dates) if dd >= d), None)
            if i is None or i < 6 or i + 5 >= len(s):
                continue
            base = s[i - 1][2]                       # 해제 전날 시총
            res = {}
            for name, j in (('pre5', i - 6), ('d0', i), ('d5', i + 5)):
                mc = s[j][2]
                i_b, i_j = idx_at(ix, s[i - 1][0]), idx_at(ix, s[j][0])
                raw = mc / base - 1 if name != 'pre5' else base / mc - 1          # pre5 = 5일 전 → 전날
                if i_b and i_j:
                    ir = i_j / i_b - 1 if name != 'pre5' else i_b / i_j - 1
                    res[name] = round((1 + raw) / (1 + ir) - 1, 4)
            if res:
                out.append({'c': r['c'], 'n': r['n'], 'd': d, 'k': k, 'pct': round(pct, 4), **res})
    return out


def unlock_groups(evs):
    def agg(g):
        return {'n': len(g), **{k: med([e.get(k) for e in g]) for k in ('pre5', 'd0', 'd5')},
                'neg5': round(sum(1 for e in g if (e.get('d5') or 0) < 0) / len(g), 3) if g else None}
    kinds = ['기관 15일', '기관 1개월', '상장 1개월', '기관 3개월', '상장 3개월', '기관 6개월', '상장 6개월', '상장 1년 이상']
    by_k = [{'k': k, **agg([e for e in evs if e['k'] == k])} for k in kinds if any(e['k'] == k for e in evs)]
    sizes = [('1% 미만', 0, 0.01), ('1~3%', 0.01, 0.03), ('3~10%', 0.03, 0.10), ('10% 이상', 0.10, 9)]
    by_s = [{'k': l, **agg([e for e in evs if lo <= e['pct'] < hi])} for l, lo, hi in sizes if any(lo <= e['pct'] < hi for e in evs)]
    return {'n': len(evs), 'by_kind': by_k, 'by_size': by_s}


# ---------- 추정 달성률 ----------
def achievement(rows, finrows, last_fy):
    out = []
    for r in rows:
        est = r.pop('_est', None)
        calc_y = r.get('calc_y')
        fr = finrows.get(r['c'])
        if not est or not fr:
            continue
        ly = int(r['ld'][:4])
        for i, z in enumerate(est.get('years') or []):
            y = z.get('y')
            if z.get('k') != 'E' or not y or y > last_fy or y < ly:
                continue
            a = fin.annual(fr, y)
            if not a:
                continue
            row = {'c': r['c'], 'n': r['n'], 'ld': r['ld'], 'y': y, 'off': y - ly, 'calc': y == calc_y, 'basis': r.get('basis')}
            for acc in ('sales', 'op', 'ni'):
                ev = (est.get(acc) or [None] * 99)[i]
                av = a.get(acc)
                if ev is None or av is None:
                    continue
                row[acc] = [round(ev, 1), round(av, 1), round(av / ev, 4) if ev > 0 else None]
            if len(row) > 7:
                out.append(row)
    return out


def ach_groups(ach):
    def agg(g):
        ni = [z['ni'] for z in g if z.get('ni') and z['ni'][0] > 0]
        sa = [z['sales'][2] for z in g if z.get('sales') and z['sales'][2] is not None]
        return {'n': len(g), 'n_ni': len(ni), 'ni_med': med([z[2] for z in ni]), 'ni_p25': q([z[2] for z in ni], 0.25), 'ni_p75': q([z[2] for z in ni], 0.75),
                'ni_hit': round(sum(1 for z in ni if z[1] >= z[0]) / len(ni), 3) if ni else None,
                'ni_loss': round(sum(1 for z in ni if z[1] <= 0) / len(ni), 3) if ni else None,
                'sales_med': med(sa), 'n_sales': len(sa), 'sales_hit': round(sum(1 for v in sa if v >= 1) / len(sa), 3) if sa else None}
    offs = sorted({z['off'] for z in ach})
    return {'by_off': [{'k': f'상장 {o}년 뒤' if o else '상장한 해', 'off': o, **agg([z for z in ach if z['off'] == o])} for o in offs],
            'calc': agg([z for z in ach if z['calc']]), 'all': agg(ach)}


def hor_table(ach, min_n: int = 10) -> Dict:
    """상장 몇 해 뒤 추정인지(연차)별 매출 달성률 — 목표 시총 달성률 기본값(2026-12-01 사용자 결정: 과거 기준으로 낮춤).
    표본이 min_n 보다 적은 연차는 앞 연차와 합친다(3년 뒤 4곳 → '2년 뒤 이상')"""
    offs = sorted({z['off'] for z in ach if z.get('sales') and z['sales'][2] is not None})
    out, cur = [], None
    for o in offs:
        v = [z['sales'][2] for z in ach if z['off'] == o and z.get('sales') and z['sales'][2] is not None]
        if cur is not None and len(v) < min_n:
            cur['offs'].append(o)
            continue
        cur = {'off': o, 'offs': [o]}
        out.append(cur)
    for b in out:
        g = [z for z in ach if z['off'] in b['offs']]
        v = [z['sales'][2] for z in g if z.get('sales') and z['sales'][2] is not None]
        ni = [z['ni'][2] for z in g if z.get('ni') and z['ni'][0] > 0 and z['ni'][2] is not None]
        b.update(n=len(v), med=med(v), p25=q(v, 0.25), p75=q(v, 0.75), n_ni=len(ni), ni_med=med(ni),
                 label=(f"상장 {b['off']}년 뒤" if b['off'] else '상장한 해') + (' 이상' if len(b['offs']) > 1 or b is out[-1] and b['off'] else ''))
    return {'by': out, 'max_off': out[-1]['off'] if out else 0}


# ---------- 모으기 ----------
def build_stats(con, today: str) -> Dict:
    lrows = [dict(r) for r in con.execute('SELECT * FROM kind_listing WHERE list_date>=? ORDER BY list_date', (FROM,))]
    lrows = [r for r in lrows if r['list_type'] == '신규상장' and not kind.is_spac(r['name']) and r['price'] is not None]
    cm = code_map(lrows)
    rows = []
    for r in lrows:
        c, mk = cm[r['name'] + '|' + r['list_date']]
        det = build.load(con, 'listed', f"{r['isur_cd']}|{r['bz_no']}") or {}
        cc, fl = build.filing_of(con, r['name'])
        fl = fl or {}
        fm = fl.get('formula') or {}
        book = fl.get('book') or {}
        sh_after = det.get('shares_after') or r['shares']
        lsh = kind.num(det.get('상장주식수')) or sh_after
        fsh = kind.num(det.get('유통가능주식수'))
        tot = (det.get('amount_합계') or {}).get('shares')
        old = (det.get('amount_매출') or {}).get('shares')
        inst = book.get('inst_ratio')
        kinst = ((det.get('alloc') or {}).get('기관투자자') or {}).get('shares')
        if not inst and book.get('qty') and kinst:
            inst = round(book['qty'] / kinst, 1)
        band = fm.get('band0') or fm.get('band')
        basis = fm.get('basis') or ''
        rows.append({
            'c': c, 'n': r['name'], 'ld': r['list_date'], 'mk': mk, 'price': r['price'],
            'sec': build.sector_of(r['name'], r['industry'], r['product']),
            'amt': round(r['amount_k'] / 1e5, 1) if r['amount_k'] else None,
            'omc': round(r['price'] * sh_after / 1e8, 1) if sh_after else None, 'lsh': lsh,
            'inst': inst, 'commit': book.get('commit'), 'sub': build.ratio_of(det.get('청약경쟁률')),
            'float': round(fsh / lsh, 4) if fsh and lsh else None,
            'old': round(old / tot, 4) if old and tot else 0 if tot else None,
            'bpos': build.band_pos(r['price'], band) if band else None,
            'basis': None if not fm.get('model') else '추정 이익' if '추정' in basis else '실적 PER' if fm['model'].startswith('PER')
            else fm['model'],
            'calc_y': (fl.get('calc') or {}).get('year'),
            '_doc': build.doc_view(fl, det, r['list_date'], r['price'], None, lsh) if fl else None,
            '_est': fl.get('est') if (fl.get('est') or {}).get('unit') else None,
        })
    codes = sorted({x['c'] for x in rows})
    ser, idx = series(codes)
    for x in rows:
        ix = idx.get(x.get('mk') or 'KOSDAQ') or []
        x['r'], x['x'] = returns(ser.get(x['c'], []), x['ld'], x['price'], ix)
    evs = unlock_events(rows, ser, idx)
    ty = date.fromisoformat(today).year
    finrows = fin.load(con, codes, min_year=2021)
    last_fy = ty - 1 if date.fromisoformat(today) >= date(ty, 4, 1) else ty - 2
    ach = achievement(rows, finrows, last_fy)
    have = [x for x in rows if x['r']]
    return {
        'asof': datetime.now().isoformat(timespec='seconds'), 'today': today, 'from': FROM, 'to': max(x['ld'] for x in rows),
        'n': len(rows), 'n_ret': len(have), 'by_year': {y: sum(1 for x in rows if x['ld'][:4] == y) for y in sorted({x['ld'][:4] for x in rows})},
        'hor': [h for h, _ in HOR],
        'overall': groups([{**x, 'all': '전체'} for x in have], [('all', '전체', lambda r: '전체', None)])[0]['b'][0],
        'groups': groups(have),
        'rows': [{k: x.get(k) for k in ('c', 'n', 'ld', 'mk', 'sec', 'amt', 'omc', 'inst', 'commit', 'sub', 'float', 'old', 'bpos', 'basis', 'r', 'x')} for x in rows],
        'unlock': {**unlock_groups(evs), 'events': evs[-400:]},
        'ach': {**ach_groups(ach), 'last_fy': last_fy, 'rows': ach, 'hor': hor_table(ach)},
        'cover': {'inst': sum(1 for x in rows if x.get('inst')), 'commit': sum(1 for x in rows if x.get('commit') is not None),
                  'float': sum(1 for x in rows if x.get('float') is not None), 'sub': sum(1 for x in rows if x.get('sub')),
                  'bpos': sum(1 for x in rows if x.get('bpos')), 'doc': sum(1 for x in rows if x.get('basis'))},
    }


def write(con, today: str) -> Dict:
    s = build_stats(con, today)
    OUT.write_text(json.dumps(s, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    return s
