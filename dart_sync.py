#!/usr/bin/env python3
"""DART 증권신고서 자동 수집의 순서와 규칙. collect.py 의 collect_dart(최근 1년 + 진행 중)와 collect_hist(과거 표본)가 같이 쓴다.

  python3 dart_sync.py --status      # 인증키가 있는지(값은 안 보인다), 목록 마지막 날짜, 회사 수, 확인 안 된 값 수
  python3 collect.py --dart          # 실제 수집(launchd 가 하루 네 번 run_daily.py 로 부른다)

흐름
  1 목록     list_from(): 마지막으로 받은 접수일에서 OVERLAP_DAYS 일 앞부터 다시 받는다(늦게 올라온 공시, 지난 회차 실패분을 메운다)
  2 저장     upsert_filings(): 접수번호가 열쇠. 같은 줄은 건드리지 않고 새 줄과 바뀐 줄(상장 뒤 종목코드가 붙는 경우)만 쓴다
  3 회사 잇기 match_corp(): KIND 회사 ↔ DART 고유번호. 종목코드 → 이름(같은 이름이면 가까운 날짜) → 이미 이어 둔 것 순서
  4 문서 고르기 pick_docs(): 정정본 우선. 철회 뒤 다시 냈으면 철회 뒤 것만
  5 읽기     filing.read / result_report (collect.py 가 원문을 받아 넘긴다)
  6 조립     assemble(): 화면이 쓰는 kind_detail 'filing' 레코드. facts() 가 일정, 가격, 배정, 확약, 유통, 주주, 시총 입력값을
             출처와 함께 한 곳에 모으고 확인 안 된 값은 unknown 에 이름으로 남긴다(어림값으로 채우지 않는다)
  7 반영     upsert_json(): 내용이 같으면 쓰지 않는다 → 몇 번을 돌려도 결과가 같다
"""

import json
import sys
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

import dart_ipo

OVERLAP_DAYS = 7
RES_FIX_DAYS = 45       # 실적보고서 정정본을 같은 공모의 것으로 보는 기간


# ---------- 1 목록 구간 ----------
def list_from(have: Optional[str], start: date, today: date) -> date:
    """목록을 다시 받기 시작할 날. have = 저장된 마지막 접수일(YYYYMMDD). 처음이면 start 부터"""
    if not have:
        return start
    return max(start, min(datetime.strptime(have, '%Y%m%d').date() - timedelta(days=OVERLAP_DAYS), today))


# ---------- 2 목록 저장 ----------
FILING_COLS = ('rcept_no', 'rcept_dt', 'corp_code', 'corp_name', 'stock_code', 'corp_cls', 'report_nm', 'flr_nm')


def upsert_filings(con, rows: List[Dict]) -> Dict:
    """접수번호 기준으로 한 번씩만. {'new': 새 줄, 'changed': 값이 바뀐 줄, 'same': 그대로}"""
    n = {'new': 0, 'changed': 0, 'same': 0}
    seen = set()
    for r in rows:
        if r['rcept_no'] in seen:
            continue
        seen.add(r['rcept_no'])
        v = tuple((r.get(c) or '').strip() if c in ('stock_code', 'flr_nm') else r[c] for c in FILING_COLS)
        old = con.execute('SELECT * FROM dart_filing WHERE rcept_no=?', (r['rcept_no'],)).fetchone()
        if old and tuple(old[c] for c in FILING_COLS) == v:
            n['same'] += 1
            continue
        con.execute('INSERT OR REPLACE INTO dart_filing VALUES (?,?,?,?,?,?,?,?)', v)
        n['changed' if old else 'new'] += 1
    con.commit()
    return n


# ---------- 3 회사 잇기 ----------
def match_corp(con, want: Dict[str, Dict], norm) -> Dict[str, Dict]:
    """KIND 회사(want: 정규화한 이름 → {'name', 'since', 'kind', 'code'?}) ↔ DART 고유번호.
    {이름: {'corp_code', 'by'}} by = '종목코드' | '이름' | '기존'
      종목코드: 상장한 회사는 DART 목록의 stock_code 가 KIND 종목코드와 같다. 가장 확실하다(상장 전에 이름을 바꾼 회사도 잡힌다)
      이름:     같은 이름의 회사가 둘이면 KIND 기준일(since)과 가장 가까운 공시를 낸 쪽
      기존:     전에 이어 둔 고유번호(목록에서 이름이 바뀌어 지금은 안 맞는 경우)"""
    by_code, by_name = {}, {}
    for r in con.execute('SELECT corp_code, corp_name, stock_code, min(rcept_dt) d0, max(rcept_dt) d1 FROM dart_filing GROUP BY corp_code, corp_name, stock_code'):
        if r['stock_code']:
            by_code[r['stock_code']] = r['corp_code']
        by_name.setdefault(norm(r['corp_name']), []).append((r['corp_code'], r['d0'], r['d1']))
    out = {}
    for nn, t in want.items():
        cc = by = None
        if t.get('code') and t['code'] in by_code:
            cc, by = by_code[t['code']], '종목코드'
        elif nn in by_name:
            cands = sorted(set(by_name[nn]))
            since = (t.get('since') or '').replace('-', '')
            far = lambda c: min(abs(_days(since, c[1])), abs(_days(since, c[2]))) if since else 0      # noqa: E731
            cc, by = min(cands, key=lambda c: (far(c), c[0]))[0], '이름'
        else:
            old = con.execute("SELECT data FROM kind_detail WHERE kind='corp' AND key=?", (nn,)).fetchone()
            if old:
                oc = json.loads(old['data']).get('corp_code')
                if oc and con.execute('SELECT 1 FROM dart_filing WHERE corp_code=? LIMIT 1', (oc,)).fetchone():
                    cc, by = oc, '기존'
        if cc:
            out[nn] = {'corp_code': cc, 'by': by}
    return out


def _days(a: str, b: str) -> int:
    try:
        return (datetime.strptime(a, '%Y%m%d') - datetime.strptime(b, '%Y%m%d')).days
    except (ValueError, TypeError):
        return 10 ** 6


# ---------- 4 문서 고르기(정정본 우선) ----------
def pick_docs(fl: List[Dict], upto: Optional[str] = None) -> Dict:
    """한 회사의 공시 목록(접수번호 순) → 읽을 문서.
      full  전문: 마지막 투자설명서, 정정, 신고서(첨부 정정은 본문이 없어 뺀다. 그것뿐이면 그것이라도)
      fix   확정: 마지막 [발행조건확정]
      res   실적: 고른 전문, 확정 뒤에 처음 나온 증권발행실적보고서와 그 정정본(상장 뒤 다른 증자의 실적보고서가 섞이지 않게.
            전에는 회사의 마지막 실적보고서를 써서 마더스제약 2026 공모에 2023 보고서가, 코난테크놀로지 2022 상장에 2025 보고서가 붙었다)
      vers  판본: 신고서, 기재정정, 확정 전부(정정 이력 비교)
    뒤에 낸 것이 앞의 것을 덮는다(접수번호가 큰 쪽). 철회한 뒤 다시 낸 회사는 철회 뒤 공시만 본다: 앞 회차의 확정, 실적이 새 신고서와 섞이지 않게.
    최초 신고서가 여러 번이면 마지막 것부터 본다(상장 뒤 유상증자 신고서가 따로 올라온 회사).
    upto(YYYYMMDD) 를 주면 그날까지의 전문과 확정만(과거 표본: 상장일 뒤의 다른 증자 신고서를 빼려고)"""
    stg = lambda f: dart_ipo.stage_of(f['report_nm'])        # noqa: E731
    fl = sorted(fl, key=lambda f: f['rcept_no'])
    wd = [i for i, f in enumerate(fl) if stg(f) == '철회']
    if wd and any(stg(f) != '철회' for f in fl[wd[-1] + 1:]):
        fl = fl[wd[-1] + 1:]
    body = [f for f in fl if not upto or f['rcept_dt'] <= upto]
    first = [i for i, f in enumerate(body) if stg(f) == '신고서' or '첨부추가' in f['report_nm']]      # [첨부추가] = 첨부를 더한 최초 신고서
    if first:                                                # 한 공모 = 마지막 최초 신고서부터(앞 공모의 확정이 뒤 공모의 신고서와 섞이지 않게)
        body = body[first[-1]:]
    full = [f for f in body if stg(f) in ('투자설명서', '정정', '신고서') and '첨부' not in f['report_nm']] or \
           [f for f in body if stg(f) in ('투자설명서', '정정', '신고서')]
    fix = [f for f in body if stg(f) == '확정']
    vers = [f for f in body if stg(f) in ('신고서', '정정', '확정') and '첨부' not in f['report_nm']]
    base = min((x[-1]['rcept_no'] for x in (full, fix) if x), default='')
    res = [f for f in fl if stg(f) == '발행실적' and f['rcept_no'] > base]
    if res:                                                  # 이 공모의 실적보고서 = 고른 문서 뒤 첫 보고서, 그 뒤 RES_FIX_DAYS 일 안의 정정본이 있으면 그것
        res = [f for f in res if _days(f['rcept_dt'], res[0]['rcept_dt']) <= RES_FIX_DAYS]
    pick = {'full': full[-1] if full else None, 'fix': fix[-1] if fix else None, 'res': res[-1] if res else None}
    return {'pick': pick, 'vers': vers, 'sig': '|'.join(f['rcept_no'] for f in [*pick.values(), *vers] if f)}


# ---------- 6 조립 ----------
def assemble(pick: Dict, got: Dict, result: Dict, versions: List[Dict], estk_last: Optional[Dict], sig: str, kind_offer: Optional[Dict] = None,
             extra: Optional[Dict] = None) -> Dict:
    """읽은 문서들 → kind_detail 'filing' 레코드(화면이 쓰는 모양 그대로 + list_sh, float_info, offer, facts).
    got = {'full': filing.read(...), 'fix': ...}. 공모가 식은 둘 중 늦은 문서, 나머지는 전문 먼저, 전문에 없으면 확정에서"""
    stg = lambda f: dart_ipo.stage_of(f['report_nm'])        # noqa: E731
    main_k = 'full' if 'full' in got else 'fix'
    late = 'fix' if 'fix' in got and (main_k == 'fix' or pick['fix']['rcept_no'] > pick['full']['rcept_no']) else main_k
    g, fx = got[main_k], got.get('fix') or {}
    first = lambda k: g.get(k) or fx.get(k)                  # noqa: E731
    data = {'rcept_no': pick[late]['rcept_no'], 'stage': stg(pick[late]), 'title': pick[late]['report_nm'], 'rcept_dt': pick[late]['rcept_dt'],
            'full_rcept': pick['full']['rcept_no'] if pick.get('full') else None, 'sig': sig,
            'formula': got[late]['formula'] or g['formula'],
            'book': first('book'), 'float': first('float'), 'float_info': first('float_info'), 'list_sh': first('list_sh'),
            'offer': _late_offer(pick, got),
            'peers': first('peers'), 'calc': g['calc'], 'est': g['est'], 'ladder': g['ladder'],
            'major': first('major'), 'holders': first('holders'), 'issues': first('issues'),
            'result': result, 'result_rcept': pick['res']['rcept_no'] if pick.get('res') else None,
            'versions': versions, 'estk': estk_last}
    data.update(extra or {})
    data['facts'] = facts(data, kind_offer, fixed_filed=bool(pick.get('fix')))
    return data


def _late_offer(pick: Dict, got: Dict) -> Optional[Dict]:
    """공모 조건 표는 늦게 낸 문서 것이 먼저(확정 뒤 주식수와 가액), 빈 항목만 다른 문서에서 채운다"""
    ks = sorted((k for k in got if pick.get(k)), key=lambda k: pick[k]['rcept_no'], reverse=True)
    out = {}
    for k in ks:
        o = got[k].get('offer') or {}
        for part in ('sec', 'sched', 'alloc', 'alloc_ok'):
            if out.get(part) is None and o.get(part) is not None:
                out[part] = o[part]
    return out or None


def facts(data: Dict, kind_offer: Optional[Dict] = None, fixed_filed: bool = False) -> Dict:
    """한 회사의 IPO 사실값을 한 곳에: 값마다 어디서 읽었는지(src)를 붙이고, 못 읽었거나 원문끼리 안 맞는 값은 unknown 에 이름을 남긴다.
    일정은 신고서(청약, 납입) + KIND(수요예측, 상장 예정일: 신고서에는 상장일이 없다). 시가총액은 공모가 × 상장 예정 주식수"""
    of, ko = data.get('offer') or {}, kind_offer or {}
    sec, sched, alloc = of.get('sec') or {}, of.get('sched') or {}, of.get('alloc') or {}
    fm, book, res = data.get('formula') or {}, data.get('book') or {}, data.get('result') or {}
    fi, ls, hd = data.get('float_info') or {}, data.get('list_sh') or {}, data.get('holders') or {}
    unknown = []

    def need(name, v, ok=True):
        if v is None or not ok:
            unknown.append(name)
        return v

    band = fm.get('band0') or fm.get('band')
    if band and band[0] == band[1]:
        band = None                                           # 확정가로 접힌 밴드는 밴드가 아니다
    fixed = fm.get('fixed') or (sec.get('price') if fixed_filed else None) or ko.get('price')
    sh = ls.get('sh')
    pre_sh = next((v.get('list_sh') for v in reversed(data.get('versions') or []) if v.get('stage') != '확정' and v.get('list_sh')), None)
    f = {
        'schedule': {'bb': [ko.get('bb_from'), ko.get('bb_to')] if ko.get('bb_from') else None,
                     'sub': [sched.get('sub_from') or ko.get('sub_from'), sched.get('sub_to') or ko.get('sub_to')]
                     if (sched.get('sub_from') or ko.get('sub_from')) else None,
                     'pay': sched.get('pay') or ko.get('pay_date'), 'list': ko.get('list_date'),
                     'src': {'sub': '신고서' if sched.get('sub_from') else ('KIND' if ko.get('sub_from') else None),
                             'pay': '신고서' if sched.get('pay') else ('KIND' if ko.get('pay_date') else None),
                             'bb': 'KIND' if ko.get('bb_from') else None, 'list': 'KIND' if ko.get('list_date') else None}},
        'price': {'band': band, 'fixed': fixed,
                  'src': '신고서 공모가 산정표' if fm.get('fixed') else ('확정 신고서 증권 표' if fixed_filed and sec.get('price') else ('KIND' if ko.get('price') else None))},
        'offer': {'shares': sec.get('shares'), 'amount': sec.get('amount'), 'par': sec.get('par'),
                  'alloc': {k: v['sh'] for k, v in alloc.items()} or None, 'alloc_ok': of.get('alloc_ok')},
        'commit': {'apply': book.get('commit'), 'apply_src': book.get('commit_src'), 'apply_ok': book.get('commit_ok'),
                   'alloc': res.get('lock_commit'), 'alloc_ok': res.get('lock_ok'),
                   'alloc_by': {k: v for k, v in (res.get('lock') or {}).items() if k not in ('계', '합계')} or None},
        'float': {'sh': fi.get('sh'), 'ratio': fi.get('ratio'), 'src': fi.get('src'), 'conflict': fi.get('conflict')},
        'holders': {'n': len(hd.get('rows') or []) or None, 'sum_post': hd.get('sum_post'), 'total_post': (hd.get('total') or {}).get('post'),
                    'sum_ok': hd.get('sum_ok')},
        'mcap': {'sh': sh, 'sh_src': ls.get('src'), 'sh_agree': ls.get('agree'), 'sh_band': pre_sh or sh,
                 'fixed': round(fixed * sh / 1e8, 1) if fixed and sh else None,
                 'band': [round(b * (pre_sh or sh) / 1e8, 1) for b in band] if band and (pre_sh or sh) else None},
    }
    need('청약일', f['schedule']['sub'])
    need('납입일', f['schedule']['pay'])
    need('상장 예정일', f['schedule']['list'])
    need('희망 공모가', band)
    if fixed_filed:
        need('확정 공모가', fixed)
    need('공모 주식수', sec.get('shares'))
    need('배정', f['offer']['alloc'], of.get('alloc_ok') is not False)
    if book:
        need('확약 비율(신청)', book.get('commit'), book.get('commit_ok') is not False)
    if res.get('lock'):
        need('확약 비율(배정)', res.get('lock_commit'), res.get('lock_ok') is not False)
    need('유통 가능 물량', fi.get('ratio'), not fi.get('conflict'))
    need('주주 구성', f['holders']['n'], hd.get('sum_ok') is not False)
    need('상장 예정 주식수', sh)
    f['unknown'] = unknown
    return f


# ---------- 7 반영 ----------
def canon(x) -> str:
    return json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def upsert_json(con, kind_: str, key: str, data, now: Optional[str] = None) -> bool:
    """kind_detail 에 내용이 바뀐 때만 쓴다(같으면 fetched_at 도 그대로). 쓴 경우 True"""
    old = con.execute('SELECT data FROM kind_detail WHERE kind=? AND key=?', (kind_, key)).fetchone()
    if old and old['data']:
        try:
            if canon(json.loads(old['data'])) == canon(data):
                return False
        except ValueError:
            pass
    con.execute('INSERT OR REPLACE INTO kind_detail VALUES (?,?,?,?)',
                (kind_, key, json.dumps(data, ensure_ascii=False), now or datetime.now().isoformat(timespec='seconds')))
    return True


# ---------- 상태 ----------
def status(con) -> Dict:
    """수집 상태 요약. 인증키는 있는지만 본다(값, 길이 모두 내보내지 않는다)"""
    import dash
    un = {}
    n = 0
    for r in con.execute("SELECT data FROM kind_detail WHERE kind='filing'"):
        n += 1
        for u in ((json.loads(r['data']).get('facts') or {}).get('unknown') or []):
            un[u] = un.get(u, 0) + 1
    last = con.execute('SELECT max(rcept_dt) d, count(*) n FROM dart_filing').fetchone()
    return {'key': bool(dash.env(dart_ipo.KEY_ENV)), 'fixture': str(dart_ipo.fixture_dir() or ''), 'list_last': last['d'], 'list_n': last['n'],
            'companies': n, 'unknown': dict(sorted(un.items(), key=lambda kv: -kv[1]))}


def main() -> int:
    import db
    st = status(db.connect())
    print(f"인증키({dart_ipo.KEY_ENV}): {'있음' if st['key'] else '없음'}")
    if not st['key']:
        print(f"  키가 없으면 수집은 건너뛴다. 저장된 응답으로 돌려 보려면 {dart_ipo.FIXTURE_ENV}=tests/fixtures/dart_api 를 준다")
    if st['fixture']:
        print(f"픽스처 폴더: {st['fixture']}")
    print(f"공시 목록: {st['list_n']}건, 마지막 접수일 {st['list_last']}")
    print(f"신고서를 읽은 회사: {st['companies']}곳")
    for k, v in st['unknown'].items():
        print(f'  확인 안 됨  {k}: {v}곳')
    return 0


if __name__ == '__main__':
    sys.exit(main())
