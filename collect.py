#!/usr/bin/env python3
"""KIND·DART 수집 → db/ipo.db

  python3 collect.py            # 전부 (처음엔 상장 상세·신고서 원문을 받느라 10~20분)
  python3 collect.py --kind     # KIND 목록만
  python3 collect.py --dart     # DART 만 (--flow 수급, --etf ETF 편입, --fin 분기 실적·해외 유사기업, --hist 과거 IPO — 여럿 같이 줄 수 있다)
  python3 collect.py --dart --hist --reparse --cached   # 파서를 고친 뒤: 받아 둔 목록과 원문으로 전부 다시 읽는다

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
import dart_sync
import dash
import db
import filing
import flows
import kind

TODAY = date.today()
YEAR_AGO = TODAY - timedelta(days=366)


def log(*a):
    print(datetime.now().strftime('%H:%M:%S'), *(dart_ipo.mask(x) for x in a), flush=True)      # 오류 글에 든 키를 가린다


def note(con, step, ok, n=0, msg=''):
    con.execute('INSERT INTO collect_log VALUES (?,?,?,?,?)', (datetime.now().isoformat(timespec='seconds'), step, int(ok), n, dart_ipo.mask(msg)[:500]))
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
            names[kind.norm_name(r['name'])] = {'name': r['name'], 'since': r['list_date'], 'kind': 'listed',
                                                **({'code': r['isur_cd'] + '0'} if r['isur_cd'] else {})}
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
    old = json.loads(old['data']) if old else None
    if old and old.get('parser') == filing.PARSER_VERSION and '--reparse' not in sys.argv:
        return old                                   # 파서 판이 다르면 받아 둔 원문을 다시 읽는다
    text = dart_ipo.document(s, key, f['rcept_no'])
    r = filing.read(text)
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
         'book_n': (r['book'] or {}).get('n'),
         'list_sh': (r.get('list_sh') or {}).get('sh'),                       # 상장 예정 주식수(밴드 시총은 확정 전 판본의 값으로)
         'offer_sh': ((r.get('offer') or {}).get('sec') or {}).get('shares'),
         'parser': filing.PARSER_VERSION, **dart_sync.doc_meta(text),          # 어느 판의 파서로, 어떤 원문을 읽었는지
         'fields': dart_sync.field_set(r, fixed_filed=dart_ipo.stage_of(f['report_nm']) == '확정')}                                     # 값마다 검증 상태(필드 단위 반영의 재료)
    dart_sync.upsert_json(con, 'ver', f['rcept_no'], v)
    return v


def read_docs(s, key, pick) -> tuple:
    """고른 문서들을 읽는다 → (읽은 결과, 실적보고서 결과, 접수번호별 원문 해시). 원문 파일이 없는 문서(014)는 그 문서만 건너뛴다"""
    got, result, docs = {}, {}, {}
    for k, f in pick.items():
        if not f:
            continue
        try:
            text = dart_ipo.document(s, key, f['rcept_no'])
        except dart_ipo.DartNoFile:
            log(f"  원문 없음(014) 건너뜀: {f['rcept_no']} {f['report_nm']}")
            continue
        docs[f['rcept_no']] = dart_sync.doc_meta(text)
        if k == 'res':
            result = filing.result_report(filing.tables(text))
        else:
            got[k] = filing.read(text)
    return got, result, docs


def dart_key():
    """(인증키, 쓸 수 있는지). 키가 없어도 DART_FIXTURE_DIR 가 있으면 저장된 응답으로 돈다. 값은 어디에도 찍지 않는다"""
    key = dash.env(dart_ipo.KEY_ENV)
    if key:
        return key, True
    if dart_ipo.fixture_dir():
        log(f'{dart_ipo.KEY_ENV} 없음: {dart_ipo.FIXTURE_ENV} 의 저장된 응답으로 돈다')
        return 'fixture', True
    log(f'{dart_ipo.KEY_ENV} 없음: DART 건너뜀 (.env 에 {dart_ipo.KEY_ENV}=... 를 넣거나 {dart_ipo.FIXTURE_ENV} 로 픽스처 폴더를 준다)')
    return None, False


def kind_offer_of(con, name):
    r = con.execute('SELECT * FROM kind_offer WHERE name=? ORDER BY filed DESC LIMIT 1', (name,)).fetchone()
    return dict(r) if r else None


def collect_dart(con):
    """DART 지분증권 증권신고서 자동 수집(순서와 규칙은 dart_sync.py 머리글).
    목록(겹쳐 받기, 구간마다 저장) → 접수번호로 한 번씩 저장 → 회사 잇기 → 진행 중인 회사는 회사 고유번호로 후속 공시 잇기
    → 정정본 우선으로 문서 고르기 → 원문 읽기 → 값 단위로 합쳐 내용이 바뀐 때만 반영"""
    key, ok = dart_key()
    if not ok:
        note(con, 'dart_list', False, 0, f'{dart_ipo.KEY_ENV} 없음')
        return
    reparse = '--reparse' in sys.argv
    cached = '--cached' in sys.argv
    now = datetime.now()
    cp = dart_sync.checkpoint(con)
    s = requests.Session()
    start = YEAR_AGO - timedelta(days=200)        # 1년 전 상장 종목의 신고서(상장 2~5개월 전)까지
    have = con.execute('SELECT max(rcept_dt) d FROM dart_filing').fetchone()['d']
    stop = None

    def halt(e):
        """그 회차의 DART 호출을 멈춘다. 받은 데까지는 이미 저장돼 있다(목록은 구간마다, 원문은 회사마다)"""
        nonlocal stop
        stop = e
        cp['stopped'] = {'status': getattr(e, 'status', None), 'at': now.isoformat(timespec='seconds')}
        if isinstance(e, dart_ipo.DartMaintenance):               # 점검: 몇 시간 뒤 회차로 미룬다
            cp['retry_after'] = (now + timedelta(hours=dart_sync.MAINT_HOURS)).isoformat(timespec='seconds')

    hold = dart_sync.hold_until(cp, now)
    if cached:                                    # 목록과 요약은 받아 둔 것으로(파서를 고친 뒤 다시 읽을 때). 원문은 캐시에 없는 것만 받는다
        log('DART 목록 건너뜀(--cached)')
    elif hold:
        stop = dart_ipo.DartMaintenance(f'점검으로 {hold} 까지 미룸', '800')
        log(f'DART 호출 미룸: 점검(800)을 만나 {hold} 뒤에 다시 부른다. 받아 둔 것으로 계속')
    else:
        cp.pop('stopped', None)
        cp.pop('retry_after', None)
        seen = {'rows': 0, 'new': 0, 'changed': 0, 'same': 0}

        def save_window(rows, a, b):              # 구간 하나를 받을 때마다 저장: 020 으로 멈춰도 앞 구간은 남는다
            n = dart_sync.upsert_filings(con, rows)
            con.commit()
            seen['rows'] += len(rows)
            for k_ in ('new', 'changed', 'same'):
                seen[k_] += n[k_]

        try:
            dart_ipo.list_c001(s, key, dart_sync.list_from(have, start, TODAY), TODAY, log=log, on_window=save_window)
            log(f"DART C001 {seen['rows']}건: 새로 {seen['new']}, 바뀜 {seen['changed']}, 그대로 {seen['same']}")
            note(con, 'dart_list', True, seen['rows'], f"new {seen['new']} changed {seen['changed']}")
            dart_sync.release(cp, 'list')
        except (dart_ipo.DartAuth, dart_ipo.DartQuota, dart_ipo.DartMaintenance) as e:
            halt(e)                               # 키 문제, 요청 제한, 점검: 목록은 받은 데까지, 원문도 캐시에 있는 것만
            log(f'DART 목록 멈춤: {e} (받은 {seen["rows"]}건은 저장됨)')
            note(con, 'dart_list', False, seen['rows'], str(e))
        except dart_ipo.DartParam as e:           # 요청 값 오류: 다시 불러도 같다. 코드가 고쳐질 때까지 목록만 건너뛴다
            log(f'DART 목록 요청 값 오류(재시도 안 함): {e}')
            note(con, 'dart_list', False, seen['rows'], str(e))
        except dart_ipo.DartError as e:           # 900 이 재시도 뒤에도 남음: 목록 조회를 격리하고 나머지는 계속
            dart_sync.quarantine(cp, 'list', str(e), now)
            log(f'DART 목록 실패(격리): {e}')
            note(con, 'dart_list', False, seen['rows'], str(e))

    want = targets(con)
    found = dart_sync.match_corp(con, want, kind.norm_name)
    wrote = parsed = linked = 0
    for nn, t in want.items():
        if nn not in found:
            continue
        cc = found[nn]['corp_code']
        dart_sync.upsert_json(con, 'corp', nn, {'corp_code': cc, **t})
        fl = [dict(x) for x in con.execute('SELECT * FROM dart_filing WHERE corp_code=? ORDER BY rcept_no', (cc,))]
        qkey = f'corp:{cc}'
        live = not (stop or cached) and not dart_sync.quarantined(cp, qkey, now)
        if live and fl and t.get('kind') != 'listed':
            # 진행 중인 회사: C001 필터 없이 회사 고유번호 + 발행공시(C) 로 한 번 더 본다. 목록 구간 사이로 빠진
            # 발행조건확정, 투자설명서, 증권발행실적보고서, 철회신고서를 여기서 잇는다
            try:
                rows = dart_ipo.list_company(s, key, cc, datetime.strptime(fl[0]['rcept_dt'], '%Y%m%d').date(), TODAY)
                n = dart_sync.upsert_filings(con, dart_sync.followups(rows, fl))
                if n['new'] or n['changed']:
                    linked += n['new'] + n['changed']
                    fl = [dict(x) for x in con.execute('SELECT * FROM dart_filing WHERE corp_code=? ORDER BY rcept_no', (cc,))]
            except (dart_ipo.DartAuth, dart_ipo.DartQuota, dart_ipo.DartMaintenance) as e:
                halt(e)
                live = False
                log(f'  {t["name"]}: {e} (받아 둔 것만 계속)')
            except dart_ipo.DartError as e:
                log(f'  {t["name"]} 후속 공시 조회 실패: {dart_ipo.mask(e)}')
        for f in fl:
            st = dart_ipo.stage_of(f['report_nm'])
            if st in ('확정', '철회', '신고서'):
                mark_seen(con, 'filing', f['rcept_no'], {'name': t['name'], 'stage': st, 'title': f['report_nm'], 'dt': f['rcept_dt']})
        # 이미 상장한 회사는 상장일까지의 신고서만(상장 뒤 유상증자 신고서가 IPO 신고서 자리를 차지하지 않게)
        pk = dart_sync.pick_docs(fl, upto=t['since'].replace('-', '') if t.get('kind') == 'listed' else None)
        pick, vers, sig = pk['pick'], pk['vers'], pk['sig']
        if not pick['full'] and not pick['fix']:
            continue
        old = con.execute("SELECT data FROM kind_detail WHERE kind='filing' AND key=?", (cc,)).fetchone()
        old = json.loads(old['data']) if old else None
        if old and old.get('sig') == sig and old.get('parser') == filing.PARSER_VERSION and not reparse:
            continue                                  # 문서 구성과 파서 판이 같으면 그대로. 판이 다르면 받아 둔 원문(.cache/dart)을 다시 읽는다
        if dart_sync.quarantined(cp, qkey, now):
            continue                                  # 900 이 거듭된 회사: 격리 기간이 지나면 다시 본다
        try:
            got, result, docs = read_docs(s, key, pick)
            if 'full' not in got and 'fix' not in got:
                continue
            versions = []
            for f in vers:
                try:
                    versions.append(version_of(con, s, key, f))
                except dart_ipo.DartNoFile:
                    log(f"  원문 없음(014) 건너뜀: {f['rcept_no']} {f['report_nm']}")
            if not live:
                ek_last = (old or {}).get('estk')     # 새로 못 부르는 회차: 요약은 전에 받은 것 그대로
            else:
                ek = dart_ipo.estk(s, key, cc, datetime.strptime(fl[0]['rcept_dt'], '%Y%m%d').date(), TODAY)
                ek_last = ek[-1] if ek else None
        except (dart_ipo.DartAuth, dart_ipo.DartQuota, dart_ipo.DartMaintenance) as e:
            halt(e)
            log(f'  {t["name"]}: {e} (받아 둔 것만 계속)')
            continue
        except dart_ipo.DartError as e:               # 900 이 재시도 뒤에도 남음 → 이 회사만 격리. 요청 값 오류(100)는 격리 없이 기록만
            if getattr(e, 'status', None) == '900':
                dart_sync.quarantine(cp, qkey, str(e), now)
            log(f'  {t["name"]} 원문/요약 실패: {dart_ipo.mask(e)}')
            continue
        except Exception as e:  # noqa: BLE001 한 회사가 실패해도 나머지는 계속
            log(f'  {t["name"]} 원문/요약 실패: {dart_ipo.mask(e)}')
            continue
        dart_sync.release(cp, qkey)
        ko = kind_offer_of(con, t['name'])
        if t.get('kind') == 'listed':                 # 상장한 회사는 공모 일정 목록에서 빠진다 → 상장일은 KIND 상장 목록의 날짜로
            ko = {**(ko or {}), 'list_date': (ko or {}).get('list_date') or t['since']}
        data = dart_sync.assemble(pick, got, result, versions, ek_last, sig, ko, docs=docs)
        wrote += dart_sync.upsert_json(con, 'filing', cc, data)
        con.commit()
        parsed += 1
    dart_sync.save_checkpoint(con, cp)
    st = dart_ipo.stats()
    log(f'DART 회사 잇기 {len(found)}/{len(want)} (못 찾음 {len(want) - len(found)}), 후속 공시 새로 이음 {linked}, 원문 읽음 {parsed}, '
        f'내용이 바뀐 회사 {wrote}, 호출 {st["calls"]}번(재시도 {st["retries"]}, 목록 건수 불일치 {st["list_mismatch"]})'
        + (f', 격리 {len(cp["quarantine"])}' if cp['quarantine'] else ''))
    note(con, 'dart_docs', not stop, parsed, f'match {len(found)}/{len(want)} wrote {wrote}' + (f' stop {stop}' if stop else ''))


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
    """3단계: ETF 실제 편입(운용사 PDF) + 유사기업을 담은 ETF(편입 후보)"""
    ls, names = listed_codes(con)
    peer_codes = {}
    for x in ls:
        f = con.execute("SELECT data FROM kind_detail WHERE kind='filing' AND key=?", (x['corp'],)).fetchone() if x['corp'] else None
        pe = (json.loads(f['data']).get('peers') or {}) if f else {}
        cs = [flows.peer_code(n, names) for n in pe.get('names') or []]
        peer_codes[x['c']] = [c for c in cs if c]
    old = con.execute("SELECT data FROM kind_detail WHERE kind='etf' AND key='latest'").fetchone()
    snap = flows.etf_snapshot([x['c'] for x in ls], peer_codes, json.loads(old['data']) if old else None, log=log)
    if snap:
        snap['peer_codes'] = peer_codes
        con.execute('INSERT OR REPLACE INTO kind_detail VALUES (?,?,?,?)', ('etf', 'latest', json.dumps(snap, ensure_ascii=False),
                                                                           datetime.now().isoformat(timespec='seconds')))
        con.commit()
        held = sum(1 for v in snap['hold'].values() if v)
        log(f"ETF 편입 {snap['asof']}: 담긴 종목 {held}/{len(ls)} · 유사기업 이름→코드 {sum(len(v) for v in peer_codes.values())}개")
        note(con, 'etf', True, held)
    else:
        note(con, 'etf', False, 0, 'ETF 저장소를 못 읽음 — 화면은 지난 값')


# ---------- 5단계: 사후 통계 표본 넓히기 ----------
HIST_FROM = date(2022, 1, 1)


def collect_hist(con):
    """2022-01 ~ 1년 전에 상장한 일반 IPO — KIND 신규상장 목록·상세 + DART 신고서(전문·확정·발행실적, 정정 이력은 빼고).
    한 번 받은 것은 다시 받지 않는다(지난 해 목록·상세·원문은 안 바뀐다). 처음엔 40분쯤(KIND 4초 간격·DART 원문)"""
    k = kind.Kind(log=log)
    now = datetime.now().isoformat(timespec='seconds')
    # 1) KIND 신규상장 목록: 해마다 한 번 (1년 전 경계에 걸친 해는 매번)
    cached = '--cached' in sys.argv            # 받아 둔 것만으로 다시 읽을 때: KIND 는 부르지 않는다
    y0 = HIST_FROM
    while y0 < YEAR_AGO and not cached:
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
        if not r['isur_cd'] or cached:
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
    key, ok = dart_key()
    if not ok:
        return
    s = requests.Session()
    if not con.execute("SELECT 1 FROM kind_detail WHERE kind='hist_dart' AND key='list'").fetchone() and '--cached' not in sys.argv:
        rows = dart_ipo.list_c001(s, key, HIST_FROM - timedelta(days=200), YEAR_AGO - timedelta(days=190), log=log)
        dart_sync.upsert_filings(con, rows)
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
        had = con.execute("SELECT data FROM kind_detail WHERE kind='filing' AND key=?", (cc,)).fetchone()
        if had and json.loads(had['data']).get('parser') == filing.PARSER_VERSION and '--reparse' not in sys.argv:
            continue                                   # 파서 판이 같으면 그대로(지난 해 원문은 안 바뀐다). 다르면 캐시의 원문을 다시 읽는다
        ld = r['list_date'].replace('-', '')
        fl = [dict(x) for x in con.execute('SELECT * FROM dart_filing WHERE corp_code=? ORDER BY rcept_no', (cc,))]
        pick = dart_sync.pick_docs(fl, upto=ld)['pick']          # 전문과 확정은 상장일 앞의 것만, 실적보고서는 그 뒤 것도
        if not pick['full'] and not pick['fix']:
            continue
        try:
            got, result, docs = read_docs(s, key, pick)
            if 'full' not in got and 'fix' not in got:
                continue
        except (dart_ipo.DartAuth, dart_ipo.DartQuota, dart_ipo.DartMaintenance) as e:
            log(f'  과거 원문 멈춤: {e}')
            break
        except Exception as e:  # noqa: BLE001
            log(f'  {r["name"]} 원문 실패: {dart_ipo.mask(e)}')
            continue
        data = dart_sync.assemble(pick, got, result, [], None, 'hist', {'list_date': r['list_date'], 'price': r['price']},
                                  extra={'hist': True}, docs=docs)
        dart_sync.upsert_json(con, 'filing', cc, data)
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
