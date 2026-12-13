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

보존하는 것(2026-12-13 검토 반영)
  접수번호      dart_filing 의 열쇠. 같은 공시는 한 번만
  원문 해시      doc_meta(): 읽은 원문의 sha256 과 길이. 회사 레코드 docs 와 판본 레코드에 남긴다(같은 접수번호의 원문이 바뀌었는지 알 수 있다)
  파서 판        filing.PARSER_VERSION. 저장된 판이 지금과 다르면 받아 둔 원문을 다시 읽는다
  검증 상태      field_set(): 값마다 ok(원문 안에서 교차 확인) / read(읽었지만 대조 수단 없음) / conflict(서로 안 맞음)
  필드 단위 반영  merge_fields(): 판본을 접수번호 순으로 보며 값마다 가장 늦은 판본의 것을 쓴다. 늦은 판본에서 못 읽은 값은
                 앞 판본의 값을 가져오되(carried) 발행조건확정보다 앞선 값이면 stale 로 표시하고 확정 계산에는 쓰지 않는다
  받은 데까지    checkpoint: 요청 제한(020)이나 점검(800)으로 멈춘 자리와 격리한 항목(900)을 kind_detail 'sync' 에 둔다
"""

import hashlib
import json
import re
import sys
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

import dart_ipo
import filing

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


def is_followup(report_nm: str) -> bool:
    """회사 고유번호로 받은 발행공시 가운데 지분증권 신고서에 이어지는 것: 신고서(지분증권)와 그 정정, 발행조건확정, 투자설명서,
    증권발행실적보고서, 철회신고서. 채무증권, 파생결합증권, 합병 신고서는 뺀다"""
    t = report_nm.replace(' ', '')
    if re.search(r'채무증권|파생결합|합병|분할|주식의포괄적|집합투자|증권예탁', t):
        return False
    return bool(re.search(r'지분증권|투자설명서|증권발행실적보고서|철회신고서', t))


def followups(rows: List[Dict], have: List[Dict], days: int = 120) -> List[Dict]:
    """회사 단위 조회 결과에서 이 회사의 지분증권 신고서에 이어지는 줄만. 투자설명서, 실적보고서, 철회는 제목만으로는 어느 증권의 것인지
    모르므로, 이미 가진 지분증권 신고서 계열의 첫 접수일부터 마지막 접수일 뒤 days 일까지의 것만 받는다"""
    eq = sorted(f['rcept_dt'] for f in [*have, *rows] if '지분증권' in f['report_nm'])
    if not eq:
        return []
    lo, hi = eq[0], (datetime.strptime(eq[-1], '%Y%m%d') + timedelta(days=days)).strftime('%Y%m%d')
    return [r for r in rows if is_followup(r['report_nm']) and lo <= r['rcept_dt'] <= hi]


# ---------- 받은 데까지(체크포인트)와 격리 ----------
QUARANTINE_HOURS = 24        # 격리한 항목을 다시 불러 보기까지. 연달아 실패하면 배로 늘어난다(최대 7일)
MAINT_HOURS = 3              # 점검(800)을 만난 뒤 DART 를 다시 부르기까지


def checkpoint(con) -> Dict:
    r = con.execute("SELECT data FROM kind_detail WHERE kind='sync' AND key='dart'").fetchone()
    cp = json.loads(r['data']) if r and r['data'] else {}
    cp.setdefault('quarantine', {})
    return cp


def save_checkpoint(con, cp: Dict):
    upsert_json(con, 'sync', 'dart', cp)
    con.commit()


def hold_until(cp: Dict, now: datetime) -> Optional[str]:
    """점검으로 미뤄 둔 시각이 아직 안 지났으면 그 시각"""
    t = cp.get('retry_after')
    return t if t and t > now.isoformat(timespec='seconds') else None


def quarantine(cp: Dict, key: str, err: str, now: datetime):
    q = cp['quarantine'].get(key) or {'n': 0}
    q['n'] += 1
    q['err'] = err[:120]
    q['until'] = (now + timedelta(hours=min(QUARANTINE_HOURS * 2 ** (q['n'] - 1), 24 * 7))).isoformat(timespec='seconds')
    cp['quarantine'][key] = q


def quarantined(cp: Dict, key: str, now: datetime) -> bool:
    q = cp['quarantine'].get(key)
    return bool(q and q['until'] > now.isoformat(timespec='seconds'))


def release(cp: Dict, key: str):
    cp['quarantine'].pop(key, None)


def doc_meta(text: str) -> Dict:
    """읽은 원문의 해시와 길이"""
    b = text.encode('utf-8')
    return {'sha256': hashlib.sha256(b).hexdigest(), 'len': len(b)}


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
             extra: Optional[Dict] = None, docs: Optional[Dict] = None) -> Dict:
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
    data['parser'] = filing.PARSER_VERSION
    data['docs'] = docs or {}                                  # 접수번호 → 읽은 원문의 sha256, 길이
    chain = [{'rcept_no': v['rcept_no'], 'stage': v.get('stage'), 'fields': v.get('fields') or {}} for v in versions]
    fix_no = pick['fix']['rcept_no'] if pick.get('fix') else None
    chain += [{'rcept_no': pick[k]['rcept_no'], 'stage': dart_ipo.stage_of(pick[k]['report_nm']),
               'fields': field_set(got[k], fixed_filed=bool(fix_no) and pick[k]['rcept_no'] >= fix_no)} for k in ('fix', 'full') if k in got]
    if pick.get('res') and result:
        chain.append({'rcept_no': pick['res']['rcept_no'], 'stage': '발행실적', 'fields': field_set({}, result)})
    data['fields'] = merge_fields(chain, fix_no)
    data['facts'] = apply_fields(facts(data, kind_offer, fixed_filed=bool(pick.get('fix'))), data['fields'])
    return data


# ---------- 필드 단위 반영 ----------
FIELD_LABEL = {'band': '희망 공모가', 'fixed': '확정 공모가', 'sub': '청약일', 'pay': '납입일', 'offer_sh': '공모 주식수', 'alloc': '배정',
               'commit_apply': '확약 비율(신청)', 'commit_alloc': '확약 비율(배정)', 'float': '유통 가능 물량', 'holders': '주주 구성',
               'list_sh': '상장 예정 주식수'}
CONFIRM_SAFE = {'band'}          # 발행조건확정 뒤에도 앞 판본의 값이 그대로 맞는 것(밴드는 확정 전 판본에만 온전히 있다)


def field_set(r: Dict, result: Optional[Dict] = None, fixed_filed: bool = False) -> Dict:
    """문서 하나(filing.read 결과, 실적보고서는 result)에서 읽은 값과 검증 상태. {이름: {'v': 값, 'st': 'ok' | 'read' | 'conflict'}}
      ok        원문 안에서 교차 확인됨(합계 대조, 두 출처 이상 일치)
      read      읽었지만 대조할 수단이 없음
      conflict  원문 안에서 서로 안 맞거나 표는 있는데 값을 정하지 못함"""
    of = r.get('offer') or {}
    sec, sched, alloc = of.get('sec') or {}, of.get('sched') or {}, of.get('alloc') or {}
    fm, book = r.get('formula') or {}, r.get('book') or {}
    fi, ls, hd = r.get('float_info') or {}, r.get('list_sh') or {}, r.get('holders') or {}
    out = {}

    def put(name, v, st):
        if v is not None:
            out[name] = {'v': v, 'st': st}

    band = fm.get('band0') or fm.get('band')
    if band and band[0] != band[1]:
        put('band', band, 'read')
    fixed = fm.get('fixed') or (sec.get('price') if fixed_filed else None)      # 확정 신고서부터는 증권 표의 모집가액이 확정가
    if fixed:
        put('fixed', fixed, 'ok' if fm.get('fixed') and sec.get('price') == fm['fixed'] else 'read')
    if sched.get('sub_from'):
        put('sub', [sched['sub_from'], sched.get('sub_to')], 'read')
    put('pay', sched.get('pay'), 'read')
    if sec.get('shares'):
        tot = (alloc.get('합계') or {}).get('sh')
        put('offer_sh', sec['shares'], 'ok' if tot and tot[-1] == sec['shares'] and of.get('alloc_ok') else 'read')
    if alloc:
        put('alloc', {k: v['sh'] for k, v in alloc.items()}, 'ok' if of.get('alloc_ok') else ('conflict' if of.get('alloc_ok') is False else 'read'))
    if book:
        if book.get('commit') is None:
            out['commit_apply'] = {'v': None, 'st': 'conflict'}
        else:
            put('commit_apply', book['commit'], 'conflict' if book.get('commit_ok') is False else ('ok' if book.get('commit_ok') else 'read'))
    if fi.get('ratio') is not None:
        put('float', {'ratio': fi['ratio'], 'sh': fi.get('sh')}, 'conflict' if fi.get('conflict') else ('ok' if (fi.get('agree') or 0) >= 2 else 'read'))
    if hd.get('rows'):
        put('holders', {'n': len(hd['rows']), 'sum_post': hd.get('sum_post'), 'total_post': (hd.get('total') or {}).get('post')},
            'ok' if hd.get('sum_ok') else ('conflict' if hd.get('sum_ok') is False else 'read'))
    if ls.get('sh'):
        put('list_sh', ls['sh'], 'ok' if (ls.get('agree') or 0) >= 2 else 'read')
    if result and result.get('lock'):
        put('commit_alloc', result.get('lock_commit'), 'ok' if result.get('lock_ok') else ('conflict' if result.get('lock_ok') is False else 'read'))
    return out


def merge_fields(chain: List[Dict], fix_no: Optional[str] = None) -> Dict:
    """판본들(접수번호 순)의 field_set 을 값 단위로 합친다. {이름: {'v', 'st', 'rcept_no', 'stage', 'carried', 'stale'}}
      값마다 그 값을 가진 가장 늦은 판본의 것을 쓴다(정정본 우선).
      가장 늦은 값이 conflict 인데 같은 쪽(발행조건확정 앞이면 앞, 뒤면 뒤)의 앞 판본에 ok 값이 있으면 그쪽을 쓴다.
      carried = 마지막 문서가 아닌 앞 판본에서 가져온 값. stale = 발행조건확정보다 앞선 판본의 값(공모 주식수, 유통, 주주가 확정 때 바뀐다)
      → stale 값은 화면과 확정 계산에 쓰지 않고 '확인 필요' 로 남긴다"""
    chain = sorted((c for c in chain if c.get('rcept_no')), key=lambda c: c['rcept_no'])
    body = [c['rcept_no'] for c in chain if c.get('stage') != '발행실적']
    last = body[-1] if body else None
    side = lambda n: bool(fix_no) and n < fix_no                 # noqa: E731  확정보다 앞인가
    out = {}
    for name in FIELD_LABEL:
        hits = [(c['rcept_no'], c.get('stage'), c['fields'][name]) for c in chain if name in (c.get('fields') or {})]
        if not hits:
            continue
        no, stage, f = hits[-1]
        if f['st'] == 'conflict':
            ok = [h for h in hits[:-1] if h[2]['st'] == 'ok' and side(h[0]) == side(no)]
            if ok:
                no, stage, f = ok[-1]
        out[name] = {**f, 'rcept_no': no, 'stage': stage, 'carried': name != 'commit_alloc' and no != last,
                     'stale': side(no) and name not in CONFIRM_SAFE}
    return out


def apply_fields(f: Dict, fields: Dict) -> Dict:
    """facts 에서 비어 있는 값을 필드 단위 병합 결과로 채운다. stale 값은 채우지 않고 사유를 unknown 에 남긴다"""
    slot = {'band': ('price', 'band'), 'sub': ('schedule', 'sub'), 'pay': ('schedule', 'pay'), 'offer_sh': ('offer', 'shares'),
            'alloc': ('offer', 'alloc'), 'list_sh': ('mcap', 'sh')}
    carried = {}
    for name, (grp, key) in slot.items():
        x = fields.get(name)
        if not x or f[grp].get(key) is not None or x['st'] == 'conflict':
            continue
        label = FIELD_LABEL[name]
        if x['stale']:
            f['unknown'] = [u for u in f['unknown'] if u != label] + [f'{label}(확정 전 판본 값만 있음)']
            continue
        f[grp][key] = x['v']
        carried[name] = x['rcept_no']
        f['unknown'] = [u for u in f['unknown'] if u != label]
    if 'list_sh' in carried:
        sh, fixed, band = f['mcap']['sh'], f['price'].get('fixed'), f['price'].get('band')
        f['mcap']['sh_src'] = f"앞 판본 {carried['list_sh']}"
        f['mcap']['fixed'] = round(fixed * sh / 1e8, 1) if fixed else None
    band, sh_b = f['price'].get('band'), f['mcap'].get('sh_band') or f['mcap'].get('sh')
    if carried and band and sh_b and not f['mcap'].get('band'):
        f['mcap']['band'] = [round(b * sh_b / 1e8, 1) for b in band]          # 밴드나 주식수를 앞 판본에서 채웠으면 밴드 시총도 채운다
    f['carried'] = carried
    return f


def share_bridge(pre, list_sh, offer_sh, old_sale) -> Optional[Dict]:
    """상장 예정 주식수 = 공모 전 주식수 + 신주. 구주매출은 이미 있는 주식을 파는 것이라 주식수를 늘리지 않는다.
    {'pre', 'new', 'old', 'calc', 'gap', 'ok'} gap = 상장 예정 − (공모 전 + 신주): 상장주선인 의무인수 같은 소량(공모의 5% 안)이면 ok True,
    gap 이 구주매출 수와 같으면 구주매출을 한 번 더 더한 것 → ok False, 그 밖(상장 전 전환, 행사)은 None = 대조 못 함"""
    if not (pre and list_sh and offer_sh) or old_sale is None:
        return None
    new = offer_sh - old_sale
    calc = pre + new
    gap = list_sh - calc
    tol = max(1.0, 0.05 * offer_sh)
    ok = True if -1 <= gap <= tol else (False if old_sale > tol and abs(gap - old_sale) <= tol else None)
    return {'pre': pre, 'new': new, 'old': old_sale, 'calc': calc, 'gap': gap, 'ok': ok}


def old_sale_of(estk: Optional[Dict], offer_sh) -> Optional[float]:
    """구주매출 주식수: 증권신고서 주요정보의 '매출인에 관한 사항' 합. 주요정보는 발행조건확정을 반영하지 않으므로
    그 증권수량이 원문의 공모 주식수와 같을 때만 쓴다(구주매출이 아예 없으면 0)"""
    if not estk:
        return None
    num = lambda v: filing.num(v) or 0                            # noqa: E731
    old = sum(num(x.get('slstk')) for x in estk.get('매출인에관한사항') or [])
    if not old:
        return 0.0
    cnt = sum(num(x.get('stkcnt')) for x in estk.get('증권의종류') or [])
    return old if offer_sh and abs(cnt - offer_sh) <= 1 else None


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
    tot = hd.get('total') or {}
    br = share_bridge(tot.get('pre') if filing._total_ok(tot) else None, sh, sec.get('shares'), old_sale_of(data.get('estk'), sec.get('shares')))
    f['mcap']['bridge'] = br
    if br and br['ok'] is False:
        unknown.append('상장 예정 주식수(구주매출이 두 번 더해진 것으로 보임)')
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
