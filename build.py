#!/usr/bin/env python3
"""db/ipo.db + 범스보드 시세 → public/data/ipo.json (화면 세 장이 같이 읽는다)

  python3 build.py

- listed    최근 1년 일반 IPO: 공모 시총 → 첫날 → 지금 시총, 공모가 대비, 청약·기관 경쟁률, 확약·유통 비율, 밴드 위치,
            주관사 식(할인 전 평가 시총), 시장 내 시총 순위, 상장 뒤 거래일 수, 시총 흐름
- pipeline  진행 중: 예심 청구 → 승인 → 신고서 → 수요예측 → 청약 → 상장 대기 (철회도 남김)
- calendar  지난 7일 ~ 앞으로 30일 일정(수요예측·청약·납입·상장·예심 결과)
- changes   최근 14일 바뀐 것(예심 상태, 공모가 확정, 신고서·철회, 상장) — 처음 모은 날의 것은 뺀다
- sectors   섹터별 개수·공모 금액·수익률 중앙값
- tg        (행마다) 4단계 목표 시총 — target.py. target = 달성률 표본·여력 중앙값
시총은 억원. 주가는 작게만 쓴다(사용자 선호: 시총 기준).
"""

import json
import re
import statistics
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, Optional

import dart_ipo
import dash
import db
import filing
import flows
import kind
import race
import target

ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'public' / 'data' / 'ipo.json'
TODAY = date.today()
YEAR_AGO = TODAY - timedelta(days=366)
SECTORS = json.loads((ROOT / 'sector_map.json').read_text(encoding='utf-8'))
# 지수 신규상장 특례 순위 문턱(거래소 방법론 8.2 — docs/research/ipo-index-rules-krx.md). 유동시총 0.5배 조건은 3단계에서 계산
SPECIAL_RANK = {'KOSPI': 50, 'KOSDAQ': 30}


def sector_of(name, industry, product) -> str:
    if name in SECTORS.get('overrides', {}):
        return SECTORS['overrides'][name]
    for text in (product or '', industry or ''):
        for sec, kws in SECTORS['rules']:
            if any(k in text for k in kws):
                return sec
    return '기타'


def ratio_of(s):
    """'834.73 : 1' → 834.73"""
    m = re.search(r'([\d,]+(?:\.\d+)?)\s*:\s*1', s or '')
    return float(m.group(1).replace(',', '')) if m else None


def band_pos(price, band):
    if not price or not band or not band[0]:
        return None
    lo, hi = band
    if price > hi:
        return '상단 초과'
    if price == hi:
        return '상단'
    if price == lo:
        return '하단'
    if price < lo:
        return '하단 미만'
    return '밴드 안'


def med(v):
    v = [x for x in v if x is not None]
    return round(statistics.median(v), 4) if v else None


def market_now():
    """종목별 (종가, 시총 억, 날짜, 시장) — 장중 시세(quote_live)가 일별 종가보다 새로우면 그것"""
    d = dash.read_db('dashboard.db')
    pd_max = d.execute('SELECT max(date) m FROM price_daily').fetchone()['m']
    rows = {r['code']: (r['close'], r['mcap'], r['date'], r['market'])
            for r in d.execute('SELECT code, close, mcap, date, market FROM price_daily WHERE date=?', (pd_max,))}
    for r in d.execute('SELECT code, close, mcap, date, market FROM quote_live'):
        if r['date'] and r['date'] >= pd_max and r['close']:
            rows[r['code']] = (r['close'], r['mcap'], r['date'], r['market'] or rows.get(r['code'], (0, 0, 0, None))[3])
    d.close()
    ranks = {}
    for mk in ('KOSPI', 'KOSDAQ'):
        cs = sorted((c for c, v in rows.items() if v[3] == mk and v[1] and len(c) == 6 and c[5] == '0'), key=lambda c: -rows[c][1])
        ranks.update({c: (i + 1, mk) for i, c in enumerate(cs)})
    return rows, ranks, max((v[2] for v in rows.values() if v[2]), default=pd_max)


def changes_now():
    """종목별 오늘 등락률(%) {코드: (날짜, 등락률)} — 장중·장 마감 시세(quote_live)가 일별 종가보다 새로우면 그것. 지수는 index_daily"""
    d = dash.read_db('dashboard.db')
    pd_max = d.execute('SELECT max(date) m FROM price_daily').fetchone()['m']
    out = {r['code']: (r['date'], r['change_pct']) for r in d.execute('SELECT code, date, change_pct FROM price_daily WHERE date=?', (pd_max,))}
    for r in d.execute('SELECT code, date, change_pct FROM quote_live'):
        if r['date'] and r['date'] >= pd_max and r['change_pct'] is not None:
            out[r['code']] = (r['date'], r['change_pct'])
    im = d.execute("SELECT max(date) m FROM index_daily WHERE code IN ('KOSPI','KOSDAQ')").fetchone()['m']
    idx = {r['code']: {'d': r['date'], 'ch': r['change_pct'], 'close': r['close']}
           for r in d.execute("SELECT * FROM index_daily WHERE date=? AND code IN ('KOSPI','KOSDAQ')", (im,))}
    d.close()
    return out, idx


def name_codes():
    """이름 → 종목코드 (범스보드 일별 시세의 최근 날짜). KIND 회사코드 + '0' 이 안 맞는 외국 기업(예: 테라뷰) 대비"""
    d = dash.read_db('dashboard.db')
    m = d.execute('SELECT max(date) m FROM price_daily').fetchone()['m']
    out = {kind.norm_name(r['name']): r['code'] for r in d.execute('SELECT code, name FROM price_daily WHERE date=?', (m,)) if r['name']}
    d.close()
    return out


def kdates(s):
    """'2026년 11월 06일 ~ 2026년 11월 09일' → ['2026-11-06', '2026-11-09']"""
    d = [f'{a}-{int(b):02d}-{int(c):02d}' for a, b, c in re.findall(r'(\d{4})\s*년\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일', s or '')]
    return [d[0], d[-1]] if d else None


def history(codes, since):
    """종목별 [(날짜, 종가, 시총, 거래대금 억)] — 범스보드 history.db hp"""
    h = dash.read_db('history.db')
    out = {}
    q = ','.join('?' * len(codes))
    for r in h.execute(f'SELECT code, date, close, mcap, tv FROM hp WHERE code IN ({q}) AND date>=? ORDER BY date', (*codes, since)):
        out.setdefault(r['code'], []).append((r['date'], r['close'], r['mcap'], r['tv']))
    days = [r['date'] for r in h.execute('SELECT date FROM hday WHERE date>=? ORDER BY date', (since,))]
    h.close()
    return out, days


def load(con, kind_, key):
    r = con.execute('SELECT data FROM kind_detail WHERE kind=? AND key=?', (kind_, key)).fetchone()
    return json.loads(r['data']) if r and r['data'] else None


def filing_of(con, name):
    corp = load(con, 'corp', kind.norm_name(name))
    if not corp:
        return None, None
    return corp['corp_code'], load(con, 'filing', corp['corp_code'])


def formula_view(f):
    """화면에 쓸 주관사 식 요약"""
    if not f or not f.get('formula'):
        return None
    fm = f['formula']
    band = fm.get('band0') or fm.get('band')            # 정정 전 밴드(확정 신고서 마지막 표는 밴드가 확정가로 접히기도 한다)
    fixed = fm.get('fixed') or (fm['band'][0] if fm.get('band') and fm['band'][0] == fm['band'][1] and band != fm['band'] else None)
    return {'model': fm.get('model'), 'basis': fm.get('basis'), 'items': fm.get('items'), 'per_share': fm.get('per_share'),
            'band': band, 'fixed': fixed, 'shares': fm.get('shares'),
            'fair_mc': round(fm['per_share'] * fm['shares'] / 1e8, 1) if fm.get('per_share') and fm.get('shares') else None,
            'rcept_no': f.get('rcept_no'), 'title': f.get('title'), 'rcept_dt': f.get('rcept_dt')}


def commit_view(fl) -> Dict:
    """의무보유 확약 비율 두 가지를 이름을 나눠 준다(2026-12-13 전에는 신청 단계 값 하나를 '확약' 으로만 보여 배정 값과 헷갈렸다).
      commit        수요예측 신청 수량 기준(신고서 '의무보유 확약기간별 수요예측 참여내역', 국내 + 외국 전체). 못 읽으면 None
      commit_alloc  기관 배정 수량 기준(증권발행실적보고서 확약 기간별 배정) = 1 − 미확약 ÷ 계. 보고서가 아직 없으면 None"""
    book, res = (fl or {}).get('book') or {}, (fl or {}).get('result') or {}
    ok = book.get('commit_ok')
    return {'commit': book.get('commit') if ok is not False else None, 'commit_src': book.get('commit_src'),
            'commit_chk': ok is False or (bool(book) and book.get('commit') is None),          # 표를 못 읽었거나 원문 줄이 안 맞음 → 화면에 '확인 안 됨'
            'commit_alloc': res.get('lock_commit') if res.get('lock_ok') is not False else None}


def float_view(fl, kind_sh=None, listed_sh=None) -> Dict:
    """상장일 유통 가능 비율. 기관 확약 배정분은 딱 한 번만 뺀다.
      KIND 상장일 유통가능주식수가 있으면 그 값 그대로 쓴다: 이미 확약 배정분이 빠진 값이다(하나에어로 신고서 30.8% − 확약 배정 13.5% = KIND 17.3%.
        상장 표본 155곳 가운데 144곳이 1%p 안에서 '신고서 − 확약 배정' = KIND). 여기서 확약을 또 빼면 이중 차감이다.
      KIND 값이 없으면(상장 전) 신고서 값이 float(확약 배정 전). 실적보고서가 나와 확약 배정 수량을 알면 그만큼 뺀 값을 float_net 으로 따로 준다"""
    fl = fl or {}
    fi = fl.get('float_info') or {}
    if kind_sh and listed_sh:
        return {'float': round(kind_sh / listed_sh, 4), 'float_src': 'KIND', 'float_chk': False, 'float_net': None}
    res = fl.get('result') or {}
    lock = res.get('lock') or {}
    commit = sum(v for k, v in lock.items() if k not in ('미확약', '계')) if res.get('lock_ok') else None
    net = None
    if commit and fi.get('sh') and fi.get('total') and not fi.get('conflict') and commit <= fi['sh']:
        net = round((fi['sh'] - commit) / fi['total'], 4)
    return {'float': fl.get('float'), 'float_src': fi.get('src') or ('신고서' if fl.get('float') else None),
            'float_chk': bool(fi.get('conflict')), 'float_net': net}


def mcap_view(fl, fv, band, price) -> Dict:
    """상장 전 시가총액 = 공모가 × 상장 예정 주식수(공모 후 발행주식 총수).
    2026-12-13 전에는 공모가 산정표의 '적용 주식수'(주식매수선택권 같은 희석 주식 포함, 확정 전 공모 주식수 기준)를 곱해
    다비오 892.6억(바른 값 840.1억), 인터엑스 1,130.0억(1,120.4억)으로 크게 나왔다.
      sh      상장 예정 주식수(마지막 문서), sh_src 그 출처. 신고서에서 못 읽으면 적용 주식수로 대신하고 sh_src 에 그렇게 적는다
      mc_band 밴드 × 확정 전 마지막 판본의 상장 예정 주식수(확정 때 공모 주식수가 바뀌면 달라진다. 없으면 sh)
      mc_dil  희석 주식까지 넣은 값(공모가 × 적용 주식수): 참고용"""
    ls = (fl or {}).get('list_sh') or {}
    sh_dil = fv.get('shares') if fv else None
    sh, src = ls.get('sh'), ls.get('src')
    if not sh and sh_dil:
        sh, src = sh_dil, '공모가 산정표 적용 주식수(희석 포함)'
    sh_band = next((v.get('list_sh') for v in reversed((fl or {}).get('versions') or []) if v.get('stage') != '확정' and v.get('list_sh')), None) or sh
    return {'sh': sh, 'sh_src': src, 'sh_dil': sh_dil,
            'mc_band': [round(band[0] * sh_band / 1e8, 1), round(band[1] * sh_band / 1e8, 1)] if band and sh_band else None,
            'mc_fixed': round(price * sh / 1e8, 1) if price and sh else None,
            'mc_dil': round(price * sh_dil / 1e8, 1) if price and sh_dil else None}


def add_period(d0: str, n: int, unit: str) -> Optional[str]:
    """상장일 + n일/개월/년 (달력 기준, 달 끝은 그 달 마지막 날로)"""
    if not d0:
        return None
    d = datetime.strptime(d0, '%Y-%m-%d').date()
    if unit == '일':
        out = d + timedelta(days=n)
        while out.weekday() >= 5:
            out += timedelta(days=1)
        return out.isoformat()
    months = n * 12 if unit == '년' else n
    y, m = divmod(d.month - 1 + months, 12)
    y, m = d.year + y, m + 1
    last = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).day
    out = date(y, m, min(d.day, last))
    while out.weekday() >= 5:                 # 주말이면 다음 평일(그날부터 팔 수 있다)
        out += timedelta(days=1)
    return out.isoformat()


def doc_view(fl, det=None, ld=None, price=None, tv20=None, listed_sh=None):
    """신고서에서 읽은 것(2단계) → 화면용: 공모 구조·유사기업·추정 손익·추정 현가·보호예수 사다리·기관 확약 배정·잠재 주식·자금 용도·정정 이력"""
    if not fl:
        return None
    det = det or {}
    est = fl.get('estk') or {}
    pe = dict(fl['peers']) if fl.get('peers') else None
    two = next((it['value'] for it in ((fl.get('formula') or {}).get('items') or []) if re.search(r'PER|EV/EBITDA|PBR|PSR', it['name'])), None)
    if pe and pe.get('applied') and two:
        m2 = re.search(r'\d+(?:\.\d+)?(?=\s*(?:배|x|X)?\s*$)', two.strip()) or re.search(r'\d+\.\d+', two)
        pe['formula_mult'] = float(m2.group(0)) if m2 else None
        pe['match'] = pe['formula_mult'] is not None and abs(pe['applied'] - pe['formula_mult']) < 0.015
    view = {'peers': pe, 'calc': fl.get('calc'), 'est': fl.get('est') if (fl.get('est') or {}).get('unit') else None,
            'full_rcept': fl.get('full_rcept'), 'result_rcept': fl.get('result_rcept')}
    # 공모 구조: KIND 상세(상장 종목) → 없으면 estkRs
    uw = est.get('인수인정보') or []
    amt = sum(kind.num(x.get('udtamt')) or 0 for x in uw)
    fee = sum(kind.num(x.get('udtprc')) or 0 for x in uw)
    sellers = [{'n': x.get('hdr'), 'rel': x.get('rl_cmp'), 'sh': kind.num(x.get('slstk'))} for x in est.get('매출인에관한사항') or []
               if x.get('hdr') not in (None, '-', '')]
    view['struct'] = {
        'new': (det.get('amount_모집') or {}).get('shares'), 'old': (det.get('amount_매출') or {}).get('shares'),
        'alloc': {k: v.get('shares') for k, v in (det.get('alloc') or {}).items()} or None,
        'fee': round(fee / 1e8, 1) if fee else None, 'fee_pct': round(fee / amt, 4) if fee and amt else None,
        'uw': [x.get('actnmn') for x in uw if x.get('actnmn')], 'sellers': sellers or None,
        'funds': [{'k': x.get('se'), 'v': round((kind.num(x.get('amt')) or 0) / 1e8, 1)} for x in est.get('자금의사용목적') or []] or None,
    }
    res = fl.get('result') or {}
    view['under'] = (res.get('alloc') or {}).get('인수회사') or None        # 청약 미달로 주관사가 떠안은 주식
    # 보호예수 사다리(신고서, 기관 확약 배정 전) + 기관 확약 배정(실적보고서)
    lad = fl.get('ladder') or []
    rows, prev = [], 0
    for s_ in lad:
        add = (s_['sh'] or 0) - prev
        prev = s_['sh'] or prev
        d = add_period(ld, s_['n'], s_['unit']) if ld else None
        val = add * price / 1e8 if price and add > 0 else None
        rows.append({'n': s_['n'], 'u': s_['unit'], 'd': d, 'sh': s_['sh'], 'pct': s_['pct'], 'add': add if add > 0 else 0,
                     'val': round(val, 1) if val else None, 'days': round(val / tv20, 1) if val and tv20 else None})
    view['ladder'] = rows or None
    if rows and listed_sh and rows[-1]['sh'] and listed_sh - rows[-1]['sh'] > listed_sh * 0.01:
        view['rest'] = {'sh': listed_sh - rows[-1]['sh'], 'pct': round(1 - rows[-1]['sh'] / listed_sh, 4)}   # 표의 마지막 시점 뒤에도 묶인 물량
    if lad and lad[-1].get('sh_opt') and lad[-1].get('sh'):
        view['opt'] = {'sh': lad[-1]['sh_opt'] - lad[-1]['sh'], 'pct': round((lad[-1]['sh_opt'] - lad[-1]['sh']) / (listed_sh or lad[-1]['sh']), 4)}
    lock = res.get('lock') or {}
    lk = []
    for k, v in lock.items():
        m = re.fullmatch(r'(\d+)(일|주|개월|년)확약', k)
        if m and v:
            n_, u_ = (int(m.group(1)) * 7, '일') if m.group(2) == '주' else (int(m.group(1)), m.group(2))
            d = add_period(ld, n_, u_) if ld else None
            val = v * price / 1e8 if price else None
            lk.append({'k': f'{m.group(1)}{m.group(2)}', 'd': d, 'sh': v, 'val': round(val, 1) if val else None,
                       'days': round(val / tv20, 1) if val and tv20 else None})
    view['lock'] = sorted(lk, key=lambda x: x['d'] or '') or None
    view['lock_total'] = lock.get('계') or lock.get('합계')
    view['lock_free'] = lock.get('미확약')                 # 기관 배정 중 미확약 주식수
    view['lock_commit'] = res.get('lock_commit')           # 배정 기준 확약 비율 = 1 − 미확약 ÷ 계
    view['lock_ok'] = res.get('lock_ok')                   # 기간별 + 미확약 = 계 (False 면 표를 잘못 읽었거나 원문이 안 맞는다)
    # 정정 이력: 판본마다 밴드·평가가액·배수·할인율·마지막 추정 순이익·유사기업 바뀐 것
    vs, last_peers = [], None
    for v in fl.get('versions') or []:
        pe = v.get('peers') or []
        chg = None
        if last_peers is not None and pe and set(pe) != set(last_peers):
            chg = {'add': [x for x in pe if x not in last_peers], 'drop': [x for x in last_peers if x not in pe]}
        if pe:
            last_peers = pe
        vs.append({**{k: v.get(k) for k in ('rcept_no', 'dt', 'title', 'stage', 'band', 'fixed', 'per_share', 'shares', 'mult', 'disc',
                                             'calc_year', 'calc_raw', 'rate', 'est_last', 'book_n', 'peer_applied')}, 'peer_chg': chg})
    view['versions'] = vs or None
    view['holders'] = holder_view(fl, ld, price, listed_sh, tv20)
    return view


def _nk(s: str) -> str:
    return re.sub(r'\(주\)|㈜|주식회사|유한회사|\s|[-·,.()]', '', s or '').upper()


def avg_cost(name: str, rounds) -> Optional[Dict]:
    """주주 이름이 증자 내역 '주요 투자자' 칸에 있으면 그 라운드 발행가(무상증자·분할 반영)의 수량 가중 평균 — '계산'.
    이름 표기가 조금 달라도(앨리스/엘리스, 20-1/2022-1) 비슷하면 같은 곳으로 본다"""
    import difflib
    k = _nk(name)
    if len(k) < 3:
        return None
    got = []
    for r in rounds or []:
        if not r.get('adj') or not r.get('who'):
            continue
        for w in re.split(r'[,，/、\n]|\s외\s', r['who']):
            wk = _nk(w)
            if len(wk) >= 3 and (wk == k or difflib.SequenceMatcher(None, wk, k).ratio() >= 0.86):
                got.append(r)
                break
    if not got:
        return None
    q = sum(r['qty'] or 1 for r in got)
    return {'v': round(sum(r['adj'] * (r['qty'] or 1) for r in got) / q, 1), 'src': '계산', 'rounds': [r['d'] for r in got]}


def holder_view(fl, ld, price, listed_sh, tv20):
    """주주별 보유·평단·풀리는 순서 (2026-12-03 사용자 요청) — 신고서 '주주별 매각제한' 표 + 증자 내역"""
    h = (fl or {}).get('holders')
    if not h:
        return None
    rounds = (fl or {}).get('issues') or []
    rows = []
    for r in h['rows']:
        if r.get('pub') or re.search(r'공모주주|공모주식|^-$', r['n']) or not r['post']:
            continue                                   # 공모로 새로 들어오는 주주(신주모집, 구주매출 줄)는 주주 목록에서 뺀다
        tr = []
        if r['free']:
            tr.append({'sh': r['free'], 'm': 0, 'lab': '상장일', 'd': ld})
        for t in sorted(r['tr'], key=lambda t: filing.months(t)):
            mo = filing.months(t)
            tr.append({'sh': t['sh'], 'm': round(mo, 2), 'lab': f"{t['n']}{t['u']}", 'd': add_period(ld, t['n'], t['u']) if ld else None})
        ac = avg_cost(r['n'], rounds)
        rows.append({'n': r['n'], 'g': r['g'], 'rel': r['rel'], 'post': r['post'], 'pct': round(r['post'] / listed_sh, 4) if listed_sh else None,
                     'tr': tr, 'ok': r['ok'], 'avg': ac['v'] if ac else None, 'avg_src': ac['src'] if ac else None,
                     'mult': round(price / ac['v'], 2) if ac and price else None})
    rows.sort(key=lambda z: -z['post'])
    rp = [{'d': r['d'], 'kind': r['kind'], 'qty': r['qty'], 'price': r['price'], 'adj': r['adj'], 'who': r['who']} for r in rounds if r.get('adj')]
    tot = (h.get('total') or {}).get('post')
    pub = h.get('pub_post') or 0
    return {'rows': rows, 'rounds': rp or None, 'ok': sum(z['ok'] for z in rows), 'n': len(rows),
            'n_avg': sum(1 for z in rows if z['avg']),
            # 합계 대조: 읽은 주주 줄의 공모 후 보유 합(공모주주 포함) = 표의 '합계' 줄. 안 맞으면 화면에 '확인 안 됨' 으로 보인다
            'sum': sum(z['post'] for z in rows), 'pub': pub or None, 'total': tot, 'sum_ok': h.get('sum_ok')}


def build_listed(con, now, ranks, asof):
    rows = [dict(r) for r in con.execute('SELECT * FROM kind_listing WHERE list_date>=? ORDER BY list_date DESC', (YEAR_AGO.isoformat(),))]
    rows = [r for r in rows if r['list_type'] == '신규상장' and not kind.is_spac(r['name']) and r['price'] is not None]
    byname = name_codes()
    codes = []
    for r in rows:
        c = (r['isur_cd'] or '') + '0'
        if c not in now:
            c = byname.get(kind.norm_name(r['name']), c)
        codes.append(c)
    hist, days = history(codes, YEAR_AGO.isoformat())
    if asof and (not days or asof > days[-1]):
        days.append(asof)
    out = []
    for r, c in zip(rows, codes):
        det = load(con, 'listed', f"{r['isur_cd']}|{r['bz_no']}") or {}
        cc, fl = filing_of(con, r['name'])
        fv = formula_view(fl)
        book = (fl or {}).get('book') or {}
        sh_after = det.get('shares_after') or r['shares']
        listed_sh = kind.num(det.get('상장주식수')) or sh_after
        float_sh = kind.num(det.get('유통가능주식수'))
        tot = (det.get('amount_합계') or {}).get('shares')
        old = (det.get('amount_매출') or {}).get('shares')
        hs = hist.get(c, [])
        cl, mc, qd, mk = now.get(c, (None, None, None, None))
        if hs and (not qd or hs[-1][0] >= qd):
            cl, mc, qd = hs[-1][1], hs[-1][2], hs[-1][0]
        first = hs[0] if hs and hs[0][0] >= r['list_date'] else None
        series = [round(x[2]) for x in hs if x[2]]
        if mc and qd and (not hs or qd > hs[-1][0]):
            series.append(round(mc))
        tdays = sum(1 for d in days if d >= r['list_date'])
        tvs = [x[3] for x in hs[-20:] if x[3]]
        tv20 = sum(tvs) / len(tvs) if tvs else None
        rk = ranks.get(c)
        inst = book.get('inst_ratio')
        kinst = ((det.get('alloc') or {}).get('기관투자자') or {}).get('shares')
        if not inst and book.get('qty') and kinst:
            inst = round(book['qty'] / kinst, 1)          # 신고서에 기관 배정 주식수 문구가 없으면 KIND 기관 배정으로
        offer_mc = r['price'] * sh_after / 1e8 if sh_after else None
        out.append({
            'c': c, 'n': r['name'], 'mk': mk or (rk[1] if rk else None), 'ld': r['list_date'], 'td': tdays,
            'sec': sector_of(r['name'], r['industry'], r['product']), 'ind': r['industry'], 'prod': r['product'], 'uw': r['underwriter'],
            'price': r['price'], 'amt': round(r['amount_k'] / 1e5, 1) if r['amount_k'] else None,       # 공모금액 천원 → 억
            'sh': sh_after, 'omc': round(offer_mc, 1) if offer_mc else None,
            'fc': first[1] if first else None, 'fmc': round(first[2], 1) if first and first[2] else None,
            'fret': round(first[1] / r['price'] - 1, 4) if first and first[1] else None,
            'p': cl, 'ch': None, 'mc': round(mc, 1) if mc else None, 'qd': qd,   # p·ch·mc 이름은 util.js 장중 시세 덧입히기 규칙(화면에서 p·mc 를 지금 값으로)
            'ret': round(cl / r['price'] - 1, 4) if cl else None,
            'sub': ratio_of(det.get('청약경쟁률')), 'inst': inst, 'nbb': book.get('n'),
            **commit_view(fl),
            **float_view(fl, float_sh, listed_sh),
            'old': round(old / tot, 4) if old and tot else 0 if tot else None,
            'band': fv.get('band') if fv else None, 'bpos': band_pos(r['price'], fv.get('band') if fv else None),
            'fm': fv, 'fair_mc': fv.get('fair_mc') if fv else None,
            'rank': rk[0] if rk else None, 'rank_cut': SPECIAL_RANK.get(mk or (rk[1] if rk else '')),
            'spark': series[:: max(1, len(series) // 120)] if series else [],
            'corp': cc, 'tv20': round(tv20, 1) if tv20 else None,
            'major': ((fl or {}).get('major') or {}).get('post'),
            'ffr': round(1 - fl['major']['post'], 4) if (fl or {}).get('major') else None,   # 지수 유동비율 근사: 1 − 최대주주 등(공모 후)
            'doc': doc_view(fl, det, r['list_date'], cl, tv20, listed_sh),
        })
    return out


STAGES = ['예심 청구', '예심 승인', '신고서 제출', '수요예측', '공모가 확정', '청약', '상장 대기']


def build_pipeline(con, listed_names):
    revs = {}
    for r in con.execute('SELECT * FROM kind_review ORDER BY req_date'):
        if r['list_type'] == '신규상장' and not kind.is_spac(r['name']):
            revs[kind.norm_name(r['name'])] = dict(r)
    offs = {}
    for r in con.execute('SELECT * FROM kind_offer ORDER BY filed'):
        if not kind.is_spac(r['name']):
            offs[kind.norm_name(r['name'])] = dict(r)
    t = TODAY.isoformat()
    out = []
    for nn in set(revs) | set(offs):
        if nn in listed_names:
            continue
        rv, of = revs.get(nn), offs.get(nn)
        if of and of['list_date'] and of['list_date'] < t:
            continue                                   # 이미 상장(1년 밖이거나 이전상장 등)
        if rv and not of and rv['req_date'] < (TODAY - timedelta(days=400)).isoformat():
            continue
        name = (of or rv)['name']
        cc, fl = filing_of(con, name)
        fv = formula_view(fl)
        # DART 신고서 단계 — KIND 공모기업 현황에 늦게 올라오거나 빠지는 회사가 있어(엔키화이트햇·다비오 등, 2026-12-01) 같이 본다
        since = (rv['req_date'] if rv else (of['filed'] if of else '0')).replace('-', '')
        fls = [dict(x) for x in con.execute('SELECT * FROM dart_filing WHERE corp_code=? AND rcept_dt>=? ORDER BY rcept_no', (cc, since))] if cc else []
        last_new = max((f['rcept_no'] for f in fls if '철회' not in f['report_nm']), default='')
        dart_wd = any('철회' in f['report_nm'] and f['rcept_no'] > last_new for f in fls)
        dart_fix = any('발행조건확정' in f['report_nm'] for f in fls)
        dart_filed = min((f['rcept_dt'] for f in fls if '철회' not in f['report_nm']), default=None)
        estk = ((fl or {}).get('estk') or {}).get('일반사항') or [{}]
        subs = kdates(estk[0].get('sbd')) if dart_filed else None
        pay = kdates(estk[0].get('pymd'))
        withdrawn = (rv and ('철회' in (rv['status'] or '') or '미승인' in (rv['status'] or ''))) or dart_wd
        if of:
            subs = [of['sub_from'], of['sub_to']] if of['sub_from'] else subs
        if withdrawn:
            stage = '철회'
        elif of and of['list_date'] and t > (of['sub_to'] or '9'):
            stage = '상장 대기'
        elif subs and t > subs[1]:
            stage = '상장 대기'
        elif subs and t >= subs[0]:
            stage = '청약'
        elif (of and of['bb_to'] and t > of['bb_to']) or dart_fix:
            stage = '공모가 확정'
        elif of and of['bb_from'] and t >= of['bb_from']:
            stage = '수요예측'
        elif of or dart_filed:
            stage = '신고서 제출'
        elif rv and '승인' in (rv['status'] or ''):
            stage = '예심 승인'
        else:
            stage = '예심 청구'
        band = fv.get('band') if fv else None
        price = (of or {}).get('price') or (fv or {}).get('fixed')
        mc = mcap_view(fl, fv, band, price)
        sh = mc['sh']
        book = (fl or {}).get('book') or {}
        approved = rv['result_date'] if rv and '승인' in (rv['status'] or '') else None
        out.append({
            'n': name, 'stage': stage, 'si': STAGES.index(stage) if stage in STAGES else -1,
            'req': rv['req_date'] if rv else None, 'rv_status': rv['status'] if rv else None, 'approved': approved,
            'expire': (datetime.strptime(approved, '%Y-%m-%d').date() + timedelta(days=182)).isoformat() if approved else None,
            'uw': (of or rv)['underwriter'],
            'filed': of['filed'] if of else (f'{dart_filed[:4]}-{dart_filed[4:6]}-{dart_filed[6:]}' if dart_filed else None),
            'bb': [of['bb_from'], of['bb_to']] if of and of['bb_from'] else None,
            'subs': subs, 'pay': (of or {}).get('pay_date') or (pay[0] if pay else None), 'src': 'KIND' if of else ('DART' if dart_filed else 'KIND 예심'),
            'ld': of['list_date'] if of else None, 'price': price, 'amt_m': (of or {}).get('amount_m'),
            'band': band, 'sh': sh, 'sh_src': mc['sh_src'], 'sh_dil': mc['sh_dil'],
            'mc_band': mc['mc_band'], 'mc_fixed': mc['mc_fixed'], 'mc_dil': mc['mc_dil'],
            'fm': fv, 'fair_mc': fv.get('fair_mc') if fv else None,
            'nbb': book.get('n'), 'inst': book.get('inst_ratio'), **commit_view(fl), **float_view(fl),
            'unknown': ((fl or {}).get('facts') or {}).get('unknown') or None,
            'corp': cc, 'doc': doc_view(fl, None, of['list_date'] if of else None, price, None, sh),
        })
    out.sort(key=lambda x: (x['stage'] == '철회', -x['si'], x['ld'] or x['filed'] or x['req'] or ''))
    return out


def build_calendar(con, listed_names):
    lo, hi = (TODAY - timedelta(days=7)).isoformat(), (TODAY + timedelta(days=30)).isoformat()
    ev = []
    for r in con.execute('SELECT * FROM kind_offer'):
        if kind.is_spac(r['name']):
            continue
        for k, a, b in (('수요예측', r['bb_from'], r['bb_to']), ('청약', r['sub_from'], r['sub_to']),
                        ('납입', r['pay_date'], None), ('상장', r['list_date'], None)):
            if a and lo <= a <= hi:
                ev.append({'d': a, 'k': k, 'n': r['name'], 'to': b, 'price': r['price']})
    for r in con.execute('SELECT * FROM kind_review WHERE result_date BETWEEN ? AND ?', (lo, hi)):
        if r['list_type'] == '신규상장' and not kind.is_spac(r['name']):
            ev.append({'d': r['result_date'], 'k': '예심 ' + (r['status'] or '결과'), 'n': r['name']})
    ev.sort(key=lambda e: (e['d'], e['k'], e['n']))
    return ev


def build_changes(con):
    since = (TODAY - timedelta(days=14)).isoformat()
    out = []
    for r in con.execute("SELECT * FROM seen WHERE first_seen<>'base' AND first_seen>=? ORDER BY first_seen DESC", (since,)):
        info = json.loads(r['info'] or '{}')
        n = info.get('name', '')
        if r['kind'] == 'review':
            text = f"예심 {info.get('status')}"
        elif r['kind'] == 'price':
            text = f"공모가 확정 {int(info['price']):,}원"
        elif r['kind'] == 'listing':
            text = '상장'
        elif r['kind'] == 'filing':
            text = {'확정': '발행조건 확정(수요예측 결과)', '철회': '신고서 철회', '신고서': '증권신고서 제출'}.get(info.get('stage'), info.get('title'))
        else:
            text = r['key']
        out.append({'d': r['first_seen'], 'k': r['kind'], 'n': n, 't': text})
    return out


def build_sectors(listed):
    by = {}
    for x in listed:
        by.setdefault(x['sec'], []).append(x)
    out = []
    for sec, xs in by.items():
        out.append({'sec': sec, 'n': len(xs), 'amt': round(sum(x['amt'] or 0 for x in xs), 1),
                    'ret': med([x['ret'] for x in xs]), 'fret': med([x['fret'] for x in xs]),
                    'up': sum(1 for x in xs if x['ret'] is not None and x['ret'] > 0), 'mc': round(sum(x['mc'] or 0 for x in xs), 1)})
    out.sort(key=lambda s: -s['n'])
    return out


# ---------- 3단계: 수급 · ETF 편입 · 지수 특례 레이스 · 해제 캘린더 ----------
FLOW_KEYS = [('frgn', '외국인'), ('org', '기관 계'), ('trust', '투신'), ('pef', '사모'), ('pension', '연기금'), ('sec', '금융투자'),
             ('ins', '보험'), ('bank', '은행'), ('corp', '기타법인'), ('ind', '개인')]
PARTIAL = 3          # 종료 코드: 일부 칸만 비었고 나머지는 만들었다. run_daily.py 는 배포까지 하고 실패로 끝내 점검 알림에 잡히게 한다
RACE_CHECK = {'c': '0009K0', 'n': '에임드바이오', 'actual': '2026-03-13', 'index': '코스닥150',
              'src': '한국경제 2026-02-27 · 거래소 방법론 8.2'}


def flow_view(con, code, ld):
    """상장 후 누적 순매수(억) + 차트용 누적 선(외국인·기관·개인). 값은 KIS 순매수 거래대금(백만원)"""
    rows = [dict(r) for r in con.execute('SELECT * FROM flow WHERE code=? AND date>=? ORDER BY date', (code, ld))] if \
        con.execute("SELECT 1 FROM sqlite_master WHERE name='flow'").fetchone() else []
    if not rows:
        return None
    cum = {k: 0.0 for k, _ in FLOW_KEYS}
    ser = {'d': [], 'frgn': [], 'org': [], 'ind': []}
    for r in rows:
        for k, _ in FLOW_KEYS:
            cum[k] += (r.get(k) or 0) / 100
        ser['d'].append(r['date'])
        for k in ('frgn', 'org', 'ind'):
            ser[k].append(round(cum[k], 1))
    step = max(1, len(rows) // 150)
    return {'from': rows[0]['date'], 'to': rows[-1]['date'], 'n': len(rows), 'full': rows[0]['date'] <= ld,
            'cum': {k: round(v, 1) for k, v in cum.items()}, 'ser': {k: v[::step] for k, v in ser.items()},
            'last5': {k: round(sum((r.get(k) or 0) for r in rows[-5:]) / 100, 1) for k in ('frgn', 'org', 'ind')}}


def etf_view(snap, code):
    if not snap:
        return None
    hold = snap['hold'].get(code) or []
    return {'asof': snap['asof'], 'n': len(hold), 'val': round(sum(h['val'] for h in hold) / 1e8, 1), 'first': snap['first'].get(code),
            'top': [{'n': h['n'], 'wt': h['wt'], 'val': round(h['val'] / 1e8, 2), 'first': h['first']} for h in hold[:6]],
            'peer': [{'n': p['n'], 'k': p['k'], 'wsum': round(p['wsum'], 2), 'held': p['held']} for p in (snap['peer'].get(code) or [])[:6]],
            'peer_n': len(snap.get('peer_codes', {}).get(code) or [])}


def build_unlocks(listed):
    """보호예수·기관 확약 해제 캘린더: 지난 7일 ~ 앞으로 120일, 해제 주식 > 0"""
    lo, hi = (TODAY - timedelta(days=7)).isoformat(), (TODAY + timedelta(days=120)).isoformat()
    out = []
    for x in listed:
        d = x.get('doc') or {}
        sh = x.get('sh') or 0
        for r in d.get('ladder') or []:
            if r['n'] and r['d'] and lo <= r['d'] <= hi and r['add'] > 0:
                out.append({'d': r['d'], 'c': x['c'], 'n': x['n'], 'k': f"상장 {r['n']}{r['u']} 뒤", 'sh': r['add'], 'val': r['val'], 'days': r['days'],
                            'pct': round(r['add'] / sh, 4) if sh else None, 'ret': x.get('ret'), 'src': '신고서 사다리'})
        for r in d.get('lock') or []:
            if r['d'] and lo <= r['d'] <= hi and r['sh'] > 0:
                out.append({'d': r['d'], 'c': x['c'], 'n': x['n'], 'k': f"기관 {r['k']} 확약", 'sh': r['sh'], 'val': r['val'], 'days': r['days'],
                            'pct': round(r['sh'] / sh, 4) if sh else None, 'ret': x.get('ret'), 'src': '실적보고서'})
    # 그날 풀리는 주주(신고서 주주별 표) — 알림·해제 표에 '누가 얼마나, 평단은' 을 붙인다
    for e in out:
        if e['src'] != '신고서 사다리':
            continue
        x = next((y for y in listed if y['c'] == e['c']), None)
        hv = ((x or {}).get('doc') or {}).get('holders') or {}
        who = []
        for r in hv.get('rows') or []:
            sh = sum(t['sh'] for t in r['tr'] if t['d'] == e['d'] and t['m'] > 0)
            if sh:
                who.append({'n': r['n'], 'rel': r['rel'], 'sh': sh, 'avg': r['avg'], 'mult': r['mult']})
        e['who'] = sorted(who, key=lambda z: -z['sh'])[:8] or None
    out.sort(key=lambda e: (e['d'], -(e['val'] or 0)))
    return out


def race_or_empty(listed, now):
    """지수 특례 레이스. 여기서 오류가 나도 나머지는 만든다: 회사 한 곳의 만기일 계산 오류로 2026-12-14~25 사이트 전체가 멈췄다"""
    try:
        return race.race(listed, now, upto_days=30, extra=[RACE_CHECK['c']]), False
    except Exception:  # noqa: BLE001
        import traceback
        print('지수 특례 레이스 계산 실패, 그 칸만 비우고 계속:\n' + dart_ipo.mask(traceback.format_exc()), flush=True)
        return {}, True


def main() -> int:
    con = db.connect()
    now, ranks, asof = market_now()
    listed = build_listed(con, now, ranks, asof)
    chg, idx_chg = changes_now()
    for x in listed:                         # 오늘 등락률(%) — 텔레그램 마감 알림·화면 장중 덧입히기(util.js 가 ch 를 바꾼다)
        cd, cp = chg.get(x['c'], (None, None))
        x['ch'], x['chd'] = (round(cp, 2) if cp is not None else None), cd
    # 3단계 붙이기
    snap = load(con, 'etf', 'latest')
    rc, race_bad = race_or_empty(listed, now)
    for x in listed:
        x['flow'] = flow_view(con, x['c'], x['ld'])
        x['etf'] = etf_view(snap, x['c'])
        x['race'] = rc.get(x['c']) if (x.get('td') or 999) <= 30 else None
    race_check = {**RACE_CHECK, **(rc.get(RACE_CHECK['c']) or {}), 'ld': next((x['ld'] for x in listed if x['c'] == RACE_CHECK['c']), None)}
    unlocks = build_unlocks(listed)
    names = {kind.norm_name(x['n']) for x in listed}
    for r in con.execute("SELECT name FROM kind_listing"):
        names.add(kind.norm_name(r['name']))                 # 스팩합병·이전상장 등으로 이미 상장한 회사도 파이프라인에서 뺀다
    pipeline = build_pipeline(con, names)
    calendar = build_calendar(con, names)
    lo, hi = (TODAY - timedelta(days=7)).isoformat(), (TODAY + timedelta(days=30)).isoformat()
    for x in pipeline:                       # KIND 공모 목록에 없는 회사는 DART 신고서 요약(estkRs)의 청약·납입일로
        if x['src'] != 'DART' or x['stage'] == '철회':
            continue
        if x['subs'] and lo <= x['subs'][0] <= hi:
            calendar.append({'d': x['subs'][0], 'k': '청약', 'n': x['n'], 'to': x['subs'][1], 'price': x['price'], 'src': 'DART'})
        if x['pay'] and lo <= x['pay'] <= hi:
            calendar.append({'d': x['pay'], 'k': '납입', 'n': x['n'], 'src': 'DART'})
    for u in unlocks:                        # 해제 일정은 큰 것만(5억 넘거나 상장 주식의 1% 넘게)
        if lo <= u['d'] <= hi and ((u['val'] or 0) >= 5 or (u['pct'] or 0) >= 0.01):
            calendar.append({'d': u['d'], 'k': '해제', 'n': u['n'], 'what': u['k'], 'val': u['val'], 'pct': u['pct']})
    for x in listed:                         # 지수 특례 편입 예정(조건 충족)
        r = x.get('race') or {}
        if r.get('ok') and r.get('effective') and lo <= r['effective'] <= hi:
            calendar.append({'d': r['effective'], 'k': '지수 편입', 'n': x['n'], 'what': r['index'], 'val': r.get('inflow')})
    calendar.sort(key=lambda e: (e['d'], e['k'], e['n']))
    import stats                                              # 5단계: 사후 통계 → stats.json (2022 부터 표본). 목표 시총 달성률 기본값이 이것을 쓴다
    st = stats.write(con, TODAY.isoformat())
    print(f"stats.json: 표본 {st['n']}곳({st['from'][:4]}~) · 수익률 {st['n_ret']} · 해제 사건 {st['unlock']['n']} · 추정 달성률 비교 {st['ach']['all']['n']}")
    # 4단계: 목표 시총 (지금 유사기업 PER × 신고서 추정 × 달성률 — 달성률은 과거 연차별 기준, 2026-12-01)
    names_krx = flows.name_index(flows.krx_base(log=lambda *a: None))
    pcodes = {flows.peer_code(n, names_krx) for x in listed + pipeline for n in (((x.get('doc') or {}).get('peers') or {}).get('names') or [])}
    ctx = target.Ctx(con, {c: v[1] for c, v in now.items() if v[1]}, names_krx, sorted({x['c'] for x in listed} | pcodes - {None}), TODAY.isoformat())
    tstat = target.build_all(listed, pipeline, ctx, TODAY.isoformat(), st['ach'].get('hor'))
    logs = [dict(r) for r in con.execute('SELECT * FROM collect_log ORDER BY at DESC LIMIT 12')]
    data = {
        'asof': datetime.now().isoformat(timespec='seconds'), 'price_date': asof, 'today': TODAY.isoformat(),
        'special_rank': SPECIAL_RANK,
        'listed': listed, 'pipeline': pipeline, 'calendar': calendar, 'changes': build_changes(con),
        'sectors': build_sectors(listed), 'unlocks': unlocks, 'target': tstat, 'race_check': race_check, 'race_err': race_bad, 'etf_asof': (snap or {}).get('asof'),
        'index_ref': race.index_ref(), 'index_chg': idx_chg,
        'stats': {'n': len(listed), 'ret_med': med([x['ret'] for x in listed]), 'fret_med': med([x['fret'] for x in listed]),
                  'up': sum(1 for x in listed if x['ret'] is not None and x['ret'] > 0),
                  'below_band': sum(1 for x in listed if x['bpos'] == '하단 미만'),
                  'with_formula': sum(1 for x in listed if x['fm']), 'with_book': sum(1 for x in listed if x['inst'])},
        'log': logs,
    }
    data['target']['hist'] = {'calc': st['ach']['calc'], 'by_off': [{k: b.get(k) for k in ('off', 'n_ni', 'ni_med', 'sales_med', 'n_sales')} for b in st['ach']['by_off']],
                              'last_fy': st['ach']['last_fy']}      # 목표 시총 탭: 과거 IPO 의 실제 달성률(참고)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    print(f'ipo.json: 상장 1년 {len(listed)} · 파이프라인 {len(pipeline)} · 일정 {len(data["calendar"])} · 바뀐 것 {len(data["changes"])}'
          f' · 주관사 식 {data["stats"]["with_formula"]}/{len(listed)} · 수요예측 {data["stats"]["with_book"]}/{len(listed)}'
          f' · 목표 시총 {tstat["n"]}/{len(listed)} (추정 회사 {tstat["a_n"]}곳 달성률 중앙값 {tstat["a_med"]})')
    return PARTIAL if race_bad else 0


if __name__ == '__main__':
    sys.exit(main())
