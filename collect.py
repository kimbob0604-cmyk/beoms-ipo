#!/usr/bin/env python3
"""KIND·DART 수집 → db/ipo.db

  python3 collect.py            # 전부 (처음엔 상장 상세·신고서 원문을 받느라 10~20분)
  python3 collect.py --kind     # KIND 목록만
  python3 collect.py --dart     # DART 만 (--flow 수급, --etf ETF 편입, --fin 분기 실적·해외 유사기업, --hist 과거 IPO — 여럿 같이 줄 수 있다)

순서: KIND 예심·공모·신규상장 목록 → 일반 IPO 상장 상세(한 번만) → DART C001 목록 → 회사별 최신 신고서 원문 표·estkRs.
범위(2026-12-01 사용자 결정): 국장 일반 IPO 만 — 스팩·스팩합병·이전상장·재상장 제외.
"""

import json
import re
import sys
import traceback
from datetime import date, datetime, timedelta

import requests

import dart_ipo
import dash
import db
import filing
import flows
import kind

TODAY = date.today()
YEAR_AGO = TODAY - timedelta(days=366)


def log(*a):
    print(datetime.now().strftime('%H:%M:%S'), *a, flush=True)


def note(con, step, ok, n=0, msg=''):
    con.execute('INSERT INTO collect_log VALUES (?,?,?,?,?)', (datetime.now().isoformat(timespec='seconds'), step, int(ok), n, msg[:500]))
    con.commit()


BASE_KINDS = set()      # 이번 실행 전에 한 줄도 없던 종류 — 처음 모으는 날의 것은 '바뀐 것'에 안 나오게 'base' 로 남긴다


def mark_seen(con, kind_, key, info=None):
    """처음 보는 것이면 오늘 날짜로 남긴다"""
    if con.execute('SELECT 1 FROM seen WHERE kind=? AND key=?', (kind_, key)).fetchone():
        return
    con.execute('INSERT INTO seen VALUES (?,?,?,?)', (kind_, key, 'base' if kind_ in BASE_KINDS else TODAY.isoformat(),
                                                      json.dumps(info, ensure_ascii=False) if info else None))


def is_ipo_listing(r) -> bool:
    return r['list_type'] == '신규상장' and not kind.is_spac(r['name']) and r['price'] is not None


def is_ipo_review(r) -> bool:
    return r['list_type'] == '신규상장' and not kind.is_spac(r['name'])


# ---------- KIND ----------
def collect_kind(con):
    k = kind.Kind(log=log)
    now = datetime.now().isoformat(timespec='seconds')
    frm, to = YEAR_AGO.isoformat(), TODAY.isoformat()

    rv = k.review((TODAY - timedelta(days=400)).isoformat(), to)
    for r in rv:
        con.execute('INSERT OR REPLACE INTO kind_review VALUES (?,?,?,?,?,?,?)',
                    (r['name'], r['list_type'], r['req_date'], r['result_date'], r['status'], r['underwriter'], now))
        if is_ipo_review(r):
            mark_seen(con, 'review', f"{r['name']}|{r['req_date']}|{r['status']}", {'name': r['name'], 'status': r['status']})
    con.commit()
    log(f'KIND 예심 {len(rv)}건')
    note(con, 'kind_review', True, len(rv))

    of = k.offer((TODAY - timedelta(days=400)).isoformat(), (TODAY + timedelta(days=180)).isoformat())
    for r in of:
        con.execute('INSERT OR REPLACE INTO kind_offer VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (r['name'], r['filed'], r['bb_from'], r['bb_to'], r['sub_from'], r['sub_to'], r['pay_date'], r['price'],
                     r['amount_m'], r['list_date'], r['underwriter'], r['bz_no'], now))
        if not kind.is_spac(r['name']) and r['price']:
            mark_seen(con, 'price', f"{r['name']}|{r['price']}", {'name': r['name'], 'price': r['price']})
    con.commit()
    log(f'KIND 공모 {len(of)}건')
    note(con, 'kind_offer', True, len(of))

    ls = k.listing(frm, to)
    for r in ls:
        con.execute('INSERT OR REPLACE INTO kind_listing VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (r['name'], r['list_date'], r['list_type'], r['sec_type'], r['industry'], r['country'], r['underwriter'],
                     r['par'], r['price'], r['amount_k'], r['product'], r['shares'], r['isur_cd'], r['bz_no'], now))
        if is_ipo_listing(r):
            mark_seen(con, 'listing', f"{r['name']}|{r['list_date']}", {'name': r['name']})
    con.commit()
    log(f'KIND 신규상장 {len(ls)}건 (일반 IPO {sum(map(is_ipo_listing, ls))})')
    note(con, 'kind_listing', True, len(ls))

    # 상장 상세: 일반 IPO 만, 처음 한 번 (상장 3일 안이면 한 번 더 — 상장 당일엔 청약 정보가 늦게 붙는 경우 대비)
    n = 0
    for r in ls:
        if not is_ipo_listing(r) or not r['isur_cd']:
            continue
        key = f"{r['isur_cd']}|{r['bz_no']}"
        row = con.execute("SELECT fetched_at FROM kind_detail WHERE kind='listed' AND key=?", (key,)).fetchone()
        fresh = r['list_date'] >= (TODAY - timedelta(days=3)).isoformat()
        if row and not (fresh and row['fetched_at'][:10] < TODAY.isoformat()):
            continue
        try:
            d = k.listed_detail(r['isur_cd'], r['bz_no'])
        except kind.KindBlocked as e:
            log('  KIND 상세 막힘 — 남은 것은 다음 회차에', e)
            break
        con.execute('INSERT OR REPLACE INTO kind_detail VALUES (?,?,?,?)', ('listed', key, json.dumps(d, ensure_ascii=False),
                                                                           datetime.now().isoformat(timespec='seconds')))
        con.commit()
        n += 1
    log(f'KIND 상장 상세 새로 {n}건 (호출 {k.calls}번)')
    note(con, 'kind_detail', True, n)


# ---------- DART ----------
def targets(con):
    """신고서를 볼 회사 이름: 최근 1년 일반 IPO + 진행 중 공모 + 예심 중(청구·승인) 일반 신규상장"""
    names = {}
    for r in con.execute('SELECT * FROM kind_listing WHERE list_date>=?', (YEAR_AGO.isoformat(),)):
        if is_ipo_listing(r):
            names[kind.norm_name(r['name'])] = {'name': r['name'], 'since': r['list_date'], 'kind': 'listed'}
    for r in con.execute('SELECT * FROM kind_offer WHERE filed>=?', ((TODAY - timedelta(days=200)).isoformat(),)):
        if not kind.is_spac(r['name']):
            names.setdefault(kind.norm_name(r['name']), {'name': r['name'], 'since': r['filed'], 'kind': 'offer'})
    for r in con.execute("SELECT * FROM kind_review WHERE req_date>=? AND status NOT LIKE '%철회%'", ((TODAY - timedelta(days=400)).isoformat(),)):
        if is_ipo_review(r):
            names.setdefault(kind.norm_name(r['name']), {'name': r['name'], 'since': r['req_date'], 'kind': 'review'})
    return names


def version_of(con, s, key, f) -> dict:
    """신고서 판본 하나의 요약(정정 이력 비교용). 접수번호별로 kind_detail 'ver' 에 한 번만 읽어 둔다"""
    old = con.execute("SELECT data FROM kind_detail WHERE kind='ver' AND key=?", (f['rcept_no'],)).fetchone()
    if old and '--reparse' not in sys.argv:
        return json.loads(old['data'])
    r = filing.read(dart_ipo.document(s, key, f['rcept_no']))
    fm, calc, pe, est = r['formula'] or {}, r['calc'] or {}, r['peers'] or {}, r['est'] or {}
    it = {x['no']: x for x in fm.get('items', [])}
    disc = next((x['value'] for x in fm.get('items', []) if '할인율' in x['name']), None)
    mult = next((x['value'] for x in fm.get('items', []) if re.search(r'PER|EV/EBITDA|PBR|PSR', x['name'])), None)
    v = {'rcept_no': f['rcept_no'], 'dt': f['rcept_dt'], 'title': f['report_nm'], 'stage': dart_ipo.stage_of(f['report_nm']),
         'model': fm.get('model'), 'band': fm.get('band0') or fm.get('band'), 'fixed': fm.get('fixed'), 'per_share': fm.get('per_share'),
         'shares': fm.get('shares'), 'base': it.get('①', {}).get('value'), 'mult': mult, 'disc': disc,
         'calc_year': calc.get('year'), 'calc_raw': calc.get('raw'), 'rate': calc.get('rate'),
         'peers': pe.get('names'), 'peer_applied': pe.get('applied'),
         'est_last': ({'y': est['years'][-1]['y'], 'ni': (est.get('ni') or [None])[-1], 'op': (est.get('op') or [None])[-1]}
                      if est.get('years') and est.get('unit') else None),
         'book_n': (r['book'] or {}).get('n')}
    con.execute('INSERT OR REPLACE INTO kind_detail VALUES (?,?,?,?)', ('ver', f['rcept_no'], json.dumps(v, ensure_ascii=False),
                                                                       datetime.now().isoformat(timespec='seconds')))
    return v


def collect_dart(con):
    key = dash.env('DART_API_KEY')
    if not key:
        log('DART_API_KEY 없음 — DART 건너뜀')
        return
    s = requests.Session()
    start = YEAR_AGO - timedelta(days=200)        # 1년 전 상장 종목의 신고서(상장 2~5개월 전)까지
    have = con.execute('SELECT max(rcept_dt) d FROM dart_filing').fetchone()['d']
    frm = start if not have else min(datetime.strptime(have, '%Y%m%d').date() - timedelta(days=7), TODAY)
    rows = dart_ipo.list_c001(s, key, max(frm, start), TODAY, log=log)
    for r in rows:
        con.execute('INSERT OR REPLACE INTO dart_filing VALUES (?,?,?,?,?,?,?,?)',
                    (r['rcept_no'], r['rcept_dt'], r['corp_code'], r['corp_name'], r.get('stock_code') or '', r['corp_cls'],
                     r['report_nm'], r.get('flr_nm', '')))
    con.commit()
    log(f'DART C001 {len(rows)}건 저장')
    note(con, 'dart_list', True, len(rows))

    want = targets(con)
    by_name = {}
    for r in con.execute('SELECT corp_code, corp_name, max(rcept_dt) d FROM dart_filing GROUP BY corp_code'):
        by_name.setdefault(kind.norm_name(r['corp_name']), r['corp_code'])
    matched = miss = parsed = 0
    for nn, t in want.items():
        cc = by_name.get(nn)
        if not cc:
            miss += 1
            continue
        matched += 1
        con.execute('INSERT OR REPLACE INTO kind_detail VALUES (?,?,?,?)', ('corp', nn, json.dumps({'corp_code': cc, **t}, ensure_ascii=False),
                                                                           datetime.now().isoformat(timespec='seconds')))
        fl = [dict(x) for x in con.execute('SELECT * FROM dart_filing WHERE corp_code=? ORDER BY rcept_no', (cc,))]
        for f in fl:
            st = dart_ipo.stage_of(f['report_nm'])
            if st in ('확정', '철회', '신고서'):
                mark_seen(con, 'filing', f['rcept_no'], {'name': t['name'], 'stage': st, 'title': f['report_nm'], 'dt': f['rcept_dt']})
        # 읽을 문서(2단계): 전문 = 마지막 투자설명서·정정·신고서(첨부 정정 제외), 확정 = 마지막 [발행조건확정],
        # 실적 = 마지막 증권발행실적보고서, 판본 = 신고서·기재정정·확정 전부(정정 이력 비교용). 철회 이후 다시 낸 회사도 마지막 것 기준
        stg = lambda f: dart_ipo.stage_of(f['report_nm'])   # noqa: E731
        full = [f for f in fl if stg(f) in ('투자설명서', '정정', '신고서') and '첨부' not in f['report_nm']] or \
               [f for f in fl if stg(f) in ('투자설명서', '정정', '신고서')]
        fix = [f for f in fl if stg(f) == '확정']
        res = [f for f in fl if stg(f) == '발행실적']
        vers = [f for f in fl if stg(f) in ('신고서', '정정', '확정') and '첨부' not in f['report_nm']]
        if not full and not fix:
            continue
        pick = {'full': full[-1] if full else None, 'fix': fix[-1] if fix else None, 'res': res[-1] if res else None}
        sig = '|'.join(f['rcept_no'] for f in [*pick.values(), *vers] if f)
        old = con.execute("SELECT data FROM kind_detail WHERE kind='filing' AND key=?", (cc,)).fetchone()
        if old and json.loads(old['data']).get('sig') == sig and '--reparse' not in sys.argv:
            continue                                  # --reparse: 파서를 고친 뒤 받아 둔 원문(.cache/dart)을 다시 읽는다
        try:
            got = {k: filing.read(dart_ipo.document(s, key, f['rcept_no'])) for k, f in pick.items() if f and k != 'res'}
            result = filing.result_report(filing.tables(dart_ipo.document(s, key, pick['res']['rcept_no']))) if pick['res'] else {}
            versions = [version_of(con, s, key, f) for f in vers]
            ek = dart_ipo.estk(s, key, cc, datetime.strptime(fl[0]['rcept_dt'], '%Y%m%d').date(), TODAY)
        except Exception as e:  # noqa: BLE001 — 한 회사가 실패해도 나머지는 계속
            log(f'  {t["name"]} 원문/요약 실패: {e}')
            continue
        main_k = 'full' if 'full' in got else 'fix'
        # 공모가 식은 둘 중 늦은 문서(확정이 전문보다 늦으면 확정), 수요예측은 전문에 없으면 확정에서
        late = 'fix' if 'fix' in got and (main_k == 'fix' or pick['fix']['rcept_no'] > pick['full']['rcept_no']) else main_k
        g = got[main_k]
        data = {'rcept_no': pick[late]['rcept_no'], 'stage': stg(pick[late]), 'title': pick[late]['report_nm'], 'rcept_dt': pick[late]['rcept_dt'],
                'full_rcept': pick['full']['rcept_no'] if pick['full'] else None, 'sig': sig,
                'formula': got[late]['formula'] or g['formula'],
                'book': g['book'] or (got.get('fix') or {}).get('book'),
                'float': g['float'] or (got.get('fix') or {}).get('float'),
                'peers': g['peers'] or (got.get('fix') or {}).get('peers'), 'calc': g['calc'], 'est': g['est'], 'ladder': g['ladder'],
                'major': g.get('major') or (got.get('fix') or {}).get('major'),
                'holders': g.get('holders') or (got.get('fix') or {}).get('holders'),     # 주주별 보유·매각제한(2026-12-03)
                'issues': g.get('issues') or (got.get('fix') or {}).get('issues'),        # 증자 내역 → 평단
                'result': result, 'result_rcept': pick['res']['rcept_no'] if pick['res'] else None,
                'versions': versions, 'estk': ek[-1] if ek else None}
        con.execute('INSERT OR REPLACE INTO kind_detail VALUES (?,?,?,?)', ('filing', cc, json.dumps(data, ensure_ascii=False),
                                                                           datetime.now().isoformat(timespec='seconds')))
        con.commit()
        parsed += 1
    con.commit()
    log(f'DART 회사 잇기 {matched}/{len(want)} (못 찾음 {miss}), 원문 새로 읽음 {parsed}')
    note(con, 'dart_docs', True, parsed, f'match {matched}/{len(want)}')


def listed_codes(con):
    """최근 1년 일반 IPO → [{'c', 'ld', 'name', 'corp'}]. 종목코드 = KIND 회사코드 + '0', KRX 에 없으면 이름으로(외국 기업 등)"""
    names = flows.name_index(flows.krx_base(log=log))
    codes = set(names.values())
    out = []
    for r in con.execute('SELECT * FROM kind_listing WHERE list_date>=? ORDER BY list_date', (YEAR_AGO.isoformat(),)):
        if not is_ipo_listing(r):
            continue
        c = (r['isur_cd'] or '') + '0'
        if c not in codes:
            c = names.get(kind.norm_name(r['name']), c)
        corp = con.execute("SELECT data FROM kind_detail WHERE kind='corp' AND key=?", (kind.norm_name(r['name']),)).fetchone()
        out.append({'c': c, 'ld': r['list_date'], 'name': r['name'], 'corp': json.loads(corp['data'])['corp_code'] if corp else None})
    return out, names


def collect_flow(con):
    """3단계: 상장 후 세분 수급(범스보드 복사 + KIS)"""
    ls, _ = listed_codes(con)
    n = flows.collect_flow(con, ls, log=log)
    note(con, 'flow', True, n)


def collect_etf(con):
    """3단계: ETF 실제 편입(KBJ) + 유사기업을 담은 ETF(편입 후보)"""
    ls, names = listed_codes(con)
    peer_codes = {}
    for x in ls:
        f = con.execute("SELECT data FROM kind_detail WHERE kind='filing' AND key=?", (x['corp'],)).fetchone() if x['corp'] else None
        pe = (json.loads(f['data']).get('peers') or {}) if f else {}
        cs = [flows.peer_code(n, names) for n in pe.get('names') or []]
        peer_codes[x['c']] = [c for c in cs if c]
    snap = flows.etf_snapshot([x['c'] for x in ls], peer_codes, log=log)
    if snap:
        snap['peer_codes'] = peer_codes
        con.execute('INSERT OR REPLACE INTO kind_detail VALUES (?,?,?,?)', ('etf', 'latest', json.dumps(snap, ensure_ascii=False),
                                                                           datetime.now().isoformat(timespec='seconds')))
        con.commit()
        held = sum(1 for v in snap['hold'].values() if v)
        log(f"ETF 편입 {snap['asof']}: 담긴 종목 {held}/{len(ls)} · 유사기업 이름→코드 {sum(len(v) for v in peer_codes.values())}개")
        note(con, 'etf', True, held)


# ---------- 5단계: 사후 통계 표본 넓히기 ----------
HIST_FROM = date(2022, 1, 1)


def collect_hist(con):
    """2022-01 ~ 1년 전에 상장한 일반 IPO — KIND 신규상장 목록·상세 + DART 신고서(전문·확정·발행실적, 정정 이력은 빼고).
    한 번 받은 것은 다시 받지 않는다(지난 해 목록·상세·원문은 안 바뀐다). 처음엔 40분쯤(KIND 4초 간격·DART 원문)"""
    k = kind.Kind(log=log)
    now = datetime.now().isoformat(timespec='seconds')
    # 1) KIND 신규상장 목록: 해마다 한 번 (1년 전 경계에 걸친 해는 매번)
    y0 = HIST_FROM
    while y0 < YEAR_AGO:
        y1 = min(date(y0.year, 12, 31), YEAR_AGO - timedelta(days=1))
        done = con.execute("SELECT 1 FROM kind_detail WHERE kind='hist_list' AND key=?", (y0.isoformat(),)).fetchone()
        if not done:
            ls = k.listing(y0.isoformat(), y1.isoformat())
            for r in ls:
                con.execute('INSERT OR IGNORE INTO kind_listing VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                            (r['name'], r['list_date'], r['list_type'], r['sec_type'], r['industry'], r['country'], r['underwriter'],
                             r['par'], r['price'], r['amount_k'], r['product'], r['shares'], r['isur_cd'], r['bz_no'], now))
            if y1.year < YEAR_AGO.year:
                con.execute('INSERT OR REPLACE INTO kind_detail VALUES (?,?,?,?)', ('hist_list', y0.isoformat(), str(len(ls)), now))
            con.commit()
            log(f'KIND 신규상장 {y0.year}: {len(ls)}건 (일반 IPO {sum(map(is_ipo_listing, ls))})')
        y0 = date(y0.year + 1, 1, 1)
    hist = [dict(r) for r in con.execute('SELECT * FROM kind_listing WHERE list_date>=? AND list_date<? ORDER BY list_date DESC',
                                         (HIST_FROM.isoformat(), YEAR_AGO.isoformat())) if is_ipo_listing(r)]
    # 2) KIND 상장 상세(청약 경쟁률·유통 가능·배정): 없는 것만
    n = 0
    for r in hist:
        if not r['isur_cd']:
            continue
        key = f"{r['isur_cd']}|{r['bz_no']}"
        if con.execute("SELECT 1 FROM kind_detail WHERE kind='listed' AND key=?", (key,)).fetchone():
            continue
        try:
            d = k.listed_detail(r['isur_cd'], r['bz_no'])
        except kind.KindBlocked as e:
            log('  KIND 상세 막힘 — 남은 것은 다음 실행에', e)
            break
        con.execute('INSERT OR REPLACE INTO kind_detail VALUES (?,?,?,?)', ('listed', key, json.dumps(d, ensure_ascii=False),
                                                                           datetime.now().isoformat(timespec='seconds')))
        con.commit()
        n += 1
        if n % 20 == 0:
            log(f'  KIND 상세 {n}건…')
    log(f'과거 일반 IPO {len(hist)}곳 · KIND 상세 새로 {n}건')
    # 3) DART C001 목록: 과거 구간(한 번)
    key = dash.env('DART_API_KEY')
    s = requests.Session()
    if not con.execute("SELECT 1 FROM kind_detail WHERE kind='hist_dart' AND key='list'").fetchone():
        rows = dart_ipo.list_c001(s, key, HIST_FROM - timedelta(days=200), YEAR_AGO - timedelta(days=190), log=log)
        for r in rows:
            con.execute('INSERT OR IGNORE INTO dart_filing VALUES (?,?,?,?,?,?,?,?)',
                        (r['rcept_no'], r['rcept_dt'], r['corp_code'], r['corp_name'], r.get('stock_code') or '', r['corp_cls'],
                         r['report_nm'], r.get('flr_nm', '')))
        con.execute('INSERT OR REPLACE INTO kind_detail VALUES (?,?,?,?)', ('hist_dart', 'list', str(len(rows)), now))
        con.commit()
        log(f'DART C001 과거 {len(rows)}건')
    # 4) 회사별 원문: 전문(마지막 투자설명서·정정·신고서) · 확정 · 발행실적 — 상장일 앞의 것만
    by_name = {}
    for r in con.execute('SELECT corp_code, corp_name FROM dart_filing GROUP BY corp_code'):
        by_name.setdefault(kind.norm_name(r['corp_name']), r['corp_code'])
    matched = parsed = 0
    for r in hist:
        nn = kind.norm_name(r['name'])
        cc = by_name.get(nn)
        if not cc:
            continue
        matched += 1
        if not con.execute("SELECT 1 FROM kind_detail WHERE kind='corp' AND key=?", (nn,)).fetchone():
            con.execute('INSERT OR REPLACE INTO kind_detail VALUES (?,?,?,?)', ('corp', nn, json.dumps(
                {'corp_code': cc, 'name': r['name'], 'since': r['list_date'], 'kind': 'hist'}, ensure_ascii=False), now))
        if con.execute("SELECT 1 FROM kind_detail WHERE kind='filing' AND key=?", (cc,)).fetchone() and '--reparse' not in sys.argv:
            continue
        ld = r['list_date'].replace('-', '')
        fl = [dict(x) for x in con.execute('SELECT * FROM dart_filing WHERE corp_code=? AND rcept_dt<=? ORDER BY rcept_no', (cc, ld))]
        stg = lambda f: dart_ipo.stage_of(f['report_nm'])   # noqa: E731
        full = [f for f in fl if stg(f) in ('투자설명서', '정정', '신고서') and '첨부' not in f['report_nm']]
        fix = [f for f in fl if stg(f) == '확정']
        res = [f for f in con.execute('SELECT * FROM dart_filing WHERE corp_code=? ORDER BY rcept_no', (cc,)) if stg(f) == '발행실적']
        if not full and not fix:
            continue
        pick = {'full': full[-1] if full else None, 'fix': fix[-1] if fix else None}
        try:
            got = {kk: filing.read(dart_ipo.document(s, key, f['rcept_no'])) for kk, f in pick.items() if f}
            result = filing.result_report(filing.tables(dart_ipo.document(s, key, res[-1]['rcept_no']))) if res else {}
        except Exception as e:  # noqa: BLE001
            log(f'  {r["name"]} 원문 실패: {e}')
            continue
        main_k = 'full' if 'full' in got else 'fix'
        late = 'fix' if 'fix' in got and (main_k == 'fix' or pick['fix']['rcept_no'] > pick['full']['rcept_no']) else main_k
        g = got[main_k]
        data = {'rcept_no': pick[late]['rcept_no'], 'stage': stg(pick[late]), 'title': pick[late]['report_nm'], 'rcept_dt': pick[late]['rcept_dt'],
                'full_rcept': pick['full']['rcept_no'] if pick['full'] else None, 'sig': 'hist', 'hist': True,
                'formula': got[late]['formula'] or g['formula'],
                'book': g['book'] or (got.get('fix') or {}).get('book'),
                'float': g['float'] or (got.get('fix') or {}).get('float'),
                'peers': g['peers'] or (got.get('fix') or {}).get('peers'), 'calc': g['calc'], 'est': g['est'], 'ladder': g['ladder'],
                'major': g.get('major') or (got.get('fix') or {}).get('major'),
                'holders': g.get('holders') or (got.get('fix') or {}).get('holders'),     # 주주별 보유·매각제한(2026-12-03)
                'issues': g.get('issues') or (got.get('fix') or {}).get('issues'),        # 증자 내역 → 평단
                'result': result, 'result_rcept': res[-1]['rcept_no'] if res else None, 'versions': [], 'estk': None}
        con.execute('INSERT OR REPLACE INTO kind_detail VALUES (?,?,?,?)', ('filing', cc, json.dumps(data, ensure_ascii=False),
                                                                           datetime.now().isoformat(timespec='seconds')))
        con.commit()
        parsed += 1
        if parsed % 20 == 0:
            log(f'  DART 원문 {parsed}곳…')
    log(f'과거 DART 회사 잇기 {matched}/{len(hist)}, 원문 새로 읽음 {parsed}')
    note(con, 'hist', True, parsed, f'list {len(hist)} match {matched}')


def peer_names_all(con):
    """모든 신고서(상장 1년 + 파이프라인)의 유사기업 이름"""
    out = set()
    for r in con.execute("SELECT data FROM kind_detail WHERE kind='filing'"):
        pe = json.loads(r['data']).get('peers') or {}
        out.update(n for n, v in zip(pe.get('names') or [], pe.get('values') or []) if v is not None)
    return out


def collect_fin(con):
    """4단계: IPO 회사·국내 유사기업 분기 실적(DART) + 해외 유사기업 PER(yfinance)"""
    import fin
    ls, names = listed_codes(con)
    peers = {flows.peer_code(n, names) for n in peer_names_all(con)} - {None}
    codes = sorted({x['c'] for x in ls} | peers)
    n = fin.collect(con, codes, [TODAY.year - 1, TODAY.year], log=log)
    fin.collect_foreign(con, log=log)
    note(con, 'fin', True, n)


def main() -> int:
    con = db.connect()
    BASE_KINDS.update(k for k in ('review', 'price', 'listing', 'filing')
                      if not con.execute('SELECT 1 FROM seen WHERE kind=? LIMIT 1', (k,)).fetchone())
    only = [s for s in ('kind', 'dart', 'flow', 'etf', 'fin', 'hist') if f'--{s}' in sys.argv]       # 예: --flow --etf
    ok = True
    for step, fn in (('kind', collect_kind), ('dart', collect_dart), ('flow', collect_flow), ('etf', collect_etf), ('fin', collect_fin), ('hist', collect_hist)):
        if only and step not in only:
            continue
        try:
            fn(con)
        except Exception as e:  # noqa: BLE001
            ok = False
            msg = re.sub(r'(crtfc_key|AUTH_KEY|appkey|appsecret|token)=[^&\s)\'"]+', r'\1=***', str(e))   # 로그에 키가 남지 않게
            log(f'{step} 실패: {msg}')
            note(con, step, False, 0, msg)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
