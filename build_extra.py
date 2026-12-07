#!/usr/bin/env python3
"""S7 IPO 보강 빌드: public/data/ipo.json(build.py 가 먼저) + ipo.db flow + 범스보드 hp → public/data/extra.json

  python3 build_extra.py

테마 매핑 · 락업 뒤 편입 후보 · 외국인 매집 · 매수 클라이맥스 (계산은 extra.py). 화면은 flow.html 아래 칸(public/js/extra.js).
범스보드 DB 는 읽기만(dash.read_db). 새 외부 수집은 없다 — 외국인 순매수는 collect.py --flow 가 쌓은 db/ipo.db flow.
"""

import gzip
import json
from pathlib import Path

import dash
import db
import extra

ROOT = Path(__file__).resolve().parent
SRC = ROOT / 'public' / 'data' / 'ipo.json'
OUT = ROOT / 'public' / 'data' / 'extra.json'
TEXT_CACHE = ROOT / '.cache' / 'theme_text.json'
DART_CACHE = ROOT / '.cache' / 'dart'
THEMES = json.loads((ROOT / 'theme_map.json').read_text(encoding='utf-8'))['themes']


def biz_of(rcept, cache):
    """신고서 사업 글(접수번호별로 한 번만 읽어 .cache/theme_text.json 에 둔다)"""
    if not rcept:
        return ''
    if rcept in cache:
        return cache[rcept]
    f = DART_CACHE / f'{rcept}.xml.gz'
    t = extra.biz_text(gzip.decompress(f.read_bytes()).decode('utf-8', errors='ignore')) if f.exists() else ''
    cache[rcept] = t
    return t


def read_hp(codes, since):
    h = dash.read_db('history.db')
    q = ','.join('?' * len(codes))
    ser = {}
    for r in h.execute(f'SELECT code, date, mcap, tv FROM hp WHERE code IN ({q}) AND date>=? ORDER BY date', (*codes, since)):
        ser.setdefault(r['code'], []).append((r['date'], r['mcap'], r['tv']))
    idx = {}
    for r in h.execute("SELECT code, date, close FROM hidx WHERE code IN ('KOSPI','KOSDAQ') AND date>=? ORDER BY date", (since,)):
        idx.setdefault(r['code'], []).append((r['date'], r['close']))
    h.close()
    return ser, idx


def market_caps():
    """시장별 시총 내림차순(억) — 문턱 순위의 시총을 구하는 데 쓴다"""
    import build
    rows, _, _ = build.market_now()
    out = {}
    for mk in ('KOSPI', 'KOSDAQ'):
        out[mk] = sorted((v[1] for c, v in rows.items() if v[3] == mk and v[1] and len(c) == 6 and c[5] == '0'), reverse=True)
    return out


def por_of(x):
    """POR = 시총 ÷ 영업이익 — 영업이익은 target.py 의 por1(추정 연도 × 달성률 또는 최근 4개 분기). 적자·없음이면 None"""
    p = ((x.get('tg') or {}).get('por1')) or {}
    op, mc = p.get('op'), x.get('mc') or (x.get('tg') or {}).get('mc')
    if op is None or not mc:
        return None
    return {'op': round(op, 1), 'y': p.get('y'), 'por': round(mc / op, 1) if op > 0 else None}


def build_themes(listed, pipeline, chg, cache):
    tagged = {}
    for x in listed:
        rc = (x.get('doc') or {}).get('full_rcept')
        tagged[('L', x['c'])] = extra.match_themes(x.get('prod') or '', biz_of(rc, cache), THEMES)
    for x in pipeline:
        if x['stage'] == '철회':
            continue
        rc = (x.get('doc') or {}).get('full_rcept')
        if rc:
            tagged[('P', x['n'])] = extra.match_themes('', biz_of(rc, cache), THEMES)
    rows = []
    for th in THEMES:
        ls = [x for x in listed if any(t['theme'] == th for t in tagged.get(('L', x['c'])) or [])]
        ps = [x for x in pipeline if x['stage'] != '철회' and any(t['theme'] == th for t in tagged.get(('P', x['n'])) or [])]
        if not ls and not ps:
            continue
        mem = [{'c': x['c'], 'n': x['n'], 'mc': x.get('mc'), 'td': x.get('td'), 'chg': chg.get(x['c'], {}),
                'kws': next(t['kws'] for t in tagged[('L', x['c'])] if t['theme'] == th)} for x in ls]
        h = extra.theme_heat(mem)
        rows.append({'theme': th, **h, 'mc_sum': round(sum(m['mc'] or 0 for m in mem), 1),
                     'listed': [{'c': m['c'], 'n': m['n'], 'mc': m['mc'], 'por': por_of(next(x for x in listed if x['c'] == m['c'])), 'c20': m['chg'].get(20), 'c60': m['chg'].get(60), 'kws': m['kws']}
                                for m in sorted(mem, key=lambda m: -(m['mc'] or 0))],
                     'pipe': [{'n': x['n'], 'stage': x['stage'], 'kws': next(t['kws'] for t in tagged[('P', x['n'])] if t['theme'] == th)} for x in ps]})
    rows.sort(key=lambda r: (-(r['n20'] >= extra.HEAT_MIN_N), -(r['med20'] if r['med20'] is not None else -9), r['theme']))
    none = [x['n'] for x in listed if not tagged.get(('L', x['c']))]
    none_p = [x['n'] for x in pipeline if x['stage'] != '철회' and ('P', x['n']) in tagged and not tagged[('P', x['n'])]]
    return {'rows': rows, 'n_listed': len(listed), 'n_tagged': len(listed) - len(none), 'none': none, 'none_pipe': none_p,
            'n_pipe': sum(1 for k in tagged if k[0] == 'P'),
            'by_company': {c: [t['theme'] for t in v] for (k, c), v in tagged.items() if k == 'L'}}


def main():
    d = json.loads(SRC.read_text(encoding='utf-8'))
    listed, pipeline, today = d['listed'], d['pipeline'], d['today']
    since = min(x['ld'] for x in listed)
    ser, idx = read_hp([x['c'] for x in listed], since)
    hp_last = max((s[-1][0] for s in ser.values() if s), default=None)
    chg = {c: {w: extra.mc_change([(a, b) for a, b, _ in s], w) for w in extra.HEAT_WINDOWS} for c, s in ser.items()}

    # 기준선: 같은 기간 코스피·코스닥 지수 변화, 상장 1년 전체 중앙값
    ref = {'all': {}, 'idx': {}}
    for w in extra.HEAT_WINDOWS:
        v = [chg[x['c']].get(w) for x in listed if x['c'] in chg and chg[x['c']].get(w) is not None]
        ref['all'][w] = {'n': len(v), 'med': round(extra.med(v), 4) if v else None}
        ref['idx'][w] = {k: (round(s[-1][1] / s[-1 - w][1] - 1, 4) if len(s) > w else None) for k, s in idx.items()}
    cache = json.loads(TEXT_CACHE.read_text(encoding='utf-8')) if TEXT_CACHE.exists() else {}
    n0 = len(cache)
    themes = build_themes(listed, pipeline, chg, cache)
    if len(cache) != n0:
        TEXT_CACHE.parent.mkdir(exist_ok=True)
        TEXT_CACHE.write_text(json.dumps(cache, ensure_ascii=False), encoding='utf-8')
    themes['ref'] = {'all': {str(k): v for k, v in ref['all'].items()}, 'idx': {str(k): v for k, v in ref['idx'].items()}}
    themes['windows'] = list(extra.HEAT_WINDOWS)

    # 2. 락업 뒤 편입 후보
    caps = market_caps()
    por = {x['c']: por_of(x) for x in listed}
    lock_rows = []
    for x in listed:
        ls = extra.lock_state((x.get('doc') or {}).get('ladder'), today)
        cand = extra.lockup_candidate(ls, x.get('rank'), x.get('rank_cut'))
        cut_mc = extra.cut_cap(caps, x['mk'], x['rank_cut']) if x.get('rank_cut') and x.get('mk') else None
        lock_rows.append({'c': x['c'], 'n': x['n'], 'mk': x['mk'], 'mc': x.get('mc'), 'por': por[x['c']], 'rank': x.get('rank'), 'cut': x.get('rank_cut'),
                          'cut_mc': round(cut_mc, 1) if cut_mc else None,
                          'to_cut': round(cut_mc / x['mc'] - 1, 4) if cut_mc and x.get('mc') and cut_mc > x['mc'] else 0.0 if cut_mc and x.get('mc') else None,
                          'lock': ls, 'etf_n': (x.get('etf') or {}).get('n'), 'etf_val': (x.get('etf') or {}).get('val'),
                          'c20': chg.get(x['c'], {}).get(20), 'td': x.get('td'), **cand})
    lockup = {'rows': sorted((r for r in lock_rows if r['ok']), key=lambda r: r['rank'] or 9999),
              'n_all': len(lock_rows), 'n_lock': sum(r['lock_ok'] for r in lock_rows), 'n_near': sum(r['near_ok'] for r in lock_rows),
              'n_nolock': sum(1 for r in lock_rows if not r['lock']),
              'near_only': sorted(({k: r[k] for k in ('c', 'n', 'mk', 'mc', 'rank', 'cut')} | {'remain': (r['lock'] or {}).get('remain')}
                                   for r in lock_rows if r['near_ok'] and not r['lock_ok']), key=lambda r: r['rank'] or 9999)}

    # 3. 외국인 매집
    con = db.connect()
    has_flow = bool(con.execute("SELECT 1 FROM sqlite_master WHERE name='flow'").fetchone()) and \
        bool(con.execute('SELECT 1 FROM flow LIMIT 1').fetchone())
    f_rows = []
    if has_flow:
        for x in listed:
            fr = [(r['date'], r['frgn']) for r in con.execute('SELECT date, frgn FROM flow WHERE code=? AND date>=? ORDER BY date', (x['c'], x['ld']))]
            ratio = x.get('ffr') if x.get('ffr') else x.get('float')
            fmc = x['mc'] * ratio if x.get('mc') and ratio else None
            fs = extra.foreign_stats(fr, fmc)
            if not fs:
                continue
            f_rows.append({'c': x['c'], 'n': x['n'], 'mc': x.get('mc'), 'por': por[x['c']], 'ratio': ratio, 'ratio_src': 'ffr' if x.get('ffr') else 'float',
                           'float_mc': round(fmc, 1) if fmc else None, 'ld': x['ld'], 'td': x.get('td'),
                           'full': fs['from'] <= x['ld'], 'flag': extra.foreign_flag(fs), **fs})
        extra.rank_by(f_rows, 'pct_float', 'rk_pct')
        extra.rank_by(f_rows, 'up_ratio', 'rk_up')
        f_rows.sort(key=lambda r: r.get('rk_pct') or 999)
    foreign = {'available': has_flow, 'rows': f_rows, 'n_all': len(listed), 'flow_to': max((r['to'] for r in f_rows), default=None),
               'n_partial': sum(1 for r in f_rows if not r['full'])}

    # 4. 매수 클라이맥스
    cl_rows = []
    for x in listed:
        s = [r for r in ser.get(x['c'], []) if r[0] >= x['ld']]
        c = extra.climax(s)
        if c:
            cl_rows.append({'c': x['c'], 'n': x['n'], 'ld': x['ld'], 'mc': x.get('mc'), 'por': por[x['c']], **c})
    cl_rows.sort(key=lambda r: r['d'], reverse=True)

    out = {'asof': d['asof'], 'today': today, 'price_date': hp_last, 'ipo_asof': d['asof'],
           'themes': themes, 'lockup': lockup, 'foreign': foreign, 'climax': {'rows': cl_rows},
           'const': {k: getattr(extra, k) for k in dir(extra) if k.isupper()}}
    OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    print(f"extra.json: 테마 {len(themes['rows'])}개(상장 {themes['n_tagged']}/{themes['n_listed']}곳·예정 {themes['n_pipe']}곳) · "
          f"락업 뒤 후보 {len(lockup['rows'])}곳 · 외국인 {len(f_rows)}곳({'수집 안 됨' if not has_flow else foreign['flow_to']}) · 클라이맥스 {len(cl_rows)}곳 · 시세 기준 {hp_last}")


if __name__ == '__main__':
    main()
