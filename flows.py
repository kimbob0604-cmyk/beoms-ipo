"""3단계: 상장 후 수급 · ETF 실제 편입 · KRX 종목 이름표 (docs/ipo-plan.md 5절·2절)

- 세분 수급: 한국투자증권 Open API 종목별 투자자 매매동향(범스보드 collectors/kis.py 를 그대로 쓴다) — 상장일부터 매일,
  외국인·개인·기관 계와 기관 세부(금융투자·투신·사모·은행·보험·기타금융·연기금)·기타법인. 값은 순매수 거래대금(백만원).
  한 번 부르면 30거래일 — 상장일까지 거꾸로 채우고, 그 뒤로는 마지막으로 받은 날 이후만.
- ETF 편입: KBJ 도커 DB prv_etf.holding(운용사 PDF, 389개 펀드, 2026-10-16 부터) — 종목을 담은 ETF·비중·금액(원)·처음 본 날.
  유사기업(신고서 최종 표)을 많이 담은 ETF 를 '편입 후보'로 같이 뽑는다(확률은 만들지 않는다).
- KRX 종목기본정보: 정식 이름·약칭 → 종목코드 (신고서 유사기업 이름 '알에프에이치아이씨' → 218410 RFHIC). 하루 한 번 .cache/krx_base.json
"""

import json
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional

import requests

import dash

ROOT = Path(__file__).resolve().parent
KRX_CACHE = ROOT / '.cache' / 'krx_base.json'
FLOW_COLS = ['frgn', 'ind', 'org', 'sec', 'trust', 'pef', 'bank', 'ins', 'etcfin', 'pension', 'corp', 'gov']

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS flow (date TEXT NOT NULL, code TEXT NOT NULL, {', '.join(c + ' REAL' for c in FLOW_COLS)},
    PRIMARY KEY (code, date));
"""


# ---------- KRX 이름표 ----------
def krx_base(log=print) -> List[Dict]:
    """KRX Open API 유가·코스닥 종목기본정보(하루 한 번 받아 둔다)"""
    if KRX_CACHE.exists() and KRX_CACHE.stat().st_mtime > time.time() - 20 * 3600:
        return json.loads(KRX_CACHE.read_text(encoding='utf-8'))
    import config
    rows = []
    d = (date.today() - timedelta(days=1)).strftime('%Y%m%d')
    for api in ('sto/stk_isu_base_info', 'sto/ksq_isu_base_info'):
        for back in range(0, 7):                      # 휴일이면 하루씩 앞으로
            dd = (date.today() - timedelta(days=1 + back)).strftime('%Y%m%d')
            r = requests.get(f'https://data-dbg.krx.co.kr/svc/apis/{api}', params={'basDd': dd},
                             headers={'AUTH_KEY': config.KRX_API_KEY}, timeout=30)
            got = (r.json() if r.ok else {}).get('OutBlock_1') or []
            if got:
                rows += got
                break
    if rows:
        KRX_CACHE.parent.mkdir(exist_ok=True)
        KRX_CACHE.write_text(json.dumps(rows, ensure_ascii=False), encoding='utf-8')
        return rows
    log('  KRX 종목기본정보를 못 받음 — 옛 파일을 쓴다' if KRX_CACHE.exists() else '  KRX 종목기본정보 없음')
    return json.loads(KRX_CACHE.read_text(encoding='utf-8')) if KRX_CACHE.exists() else []


def name_index(rows: List[Dict]) -> Dict[str, str]:
    """정식 이름(보통주 꼬리 뗀 것)·약칭 → 보통주 코드"""
    import re
    out = {}
    for x in rows:
        c = x.get('ISU_SRT_CD') or ''
        if len(c) != 6 or c[5] != '0':
            continue
        for n in (x.get('ISU_NM') or '', x.get('ISU_ABBRV') or ''):
            k = re.sub(r'보통주$|\(주\)|㈜|주식회사|\s', '', n).upper()
            if k:
                out.setdefault(k, c)
    return out


# 신고서는 영문 약자를 한글로 풀어 쓰기도 한다(엘아이지디펜스앤에어로스페이스 = LIG디펜스앤에어로스페이스)
SPELL = [('엘아이지', 'LIG'), ('에스케이', 'SK'), ('엘지', 'LG'), ('씨제이', 'CJ'), ('케이티', 'KT'), ('지에스', 'GS'), ('에이치디', 'HD'),
         ('에이치엘', 'HL'), ('엠디에스', 'MDS'), ('디비', 'DB'), ('엘에스', 'LS'), ('케이씨씨', 'KCC'), ('에스디', 'SD'), ('비에이치', 'BH'), ('아이에스', 'IS')]
PEER_JUNK = {'산식', '한계', '비고', '국내', '해외', '산출근거', '평균', '구분', '적용', '합계'}


def peer_key(n: str) -> str:
    import re
    k = re.sub(r'주\s*\d+\)|\*+|\(주\)|㈜|주식회사|\s', '', n or '').upper()
    return k


def peer_code(n: str, idx: Dict[str, str]) -> Optional[str]:
    """신고서 유사기업 이름 → 국내 보통주 코드(없으면 None — 해외·비상장·이름 다름)"""
    k = peer_key(n)
    if not k or k in PEER_JUNK:
        return None
    if k in idx:
        return idx[k]
    for a, b in SPELL:
        if k.startswith(a) and (b + k[len(a):]) in idx:
            return idx[b + k[len(a):]]
    return None


# ---------- 세분 수급 (KIS) ----------
def collect_flow(con, targets: List[Dict], log=print) -> int:
    """targets = [{'c': 종목코드, 'ld': 상장일}] — 상장일부터 마지막 거래일까지 비어 있는 날을 KIS 로 채운다"""
    con.executescript(SCHEMA)
    # 1) 범스보드가 이미 받은 세분 수급(dashboard.db flow_detail, 2026-08-13~)을 먼저 복사 — 같은 KIS 값이라 다시 부를 필요가 없다
    d = dash.read_db('dashboard.db')
    codes = [t['c'] for t in targets]
    q = ','.join('?' * len(codes))
    seed = [dict(r) for r in d.execute(f"SELECT date, code, {', '.join(FLOW_COLS)} FROM flow_detail WHERE code IN ({q})", codes)]
    d.close()
    con.executemany(f"INSERT OR IGNORE INTO flow (date, code, {', '.join(FLOW_COLS)}) VALUES (:date, :code, {', '.join(':' + k for k in FLOW_COLS)})", seed)
    con.commit()
    log(f'  범스보드 세분 수급 복사 {len(seed)}행')
    # 2) KIS 로 상장일까지 모자란 앞쪽·최근 날짜 채우기 — 이 TR 은 00:00~15:40 에 막혀 있다(OPSQ2001)
    now = datetime.now()
    if now.hour * 60 + now.minute < 15 * 60 + 45:
        log('  KIS 투자자 매매동향은 15:40 전에 막혀 있음 — 앞쪽 날짜는 저녁 회차에서 채운다')
        return len(seed)
    import config  # noqa: F401  (범스보드 .env → KIS 키)
    from collectors import kis
    s = requests.Session()
    try:
        tok = kis.token(s)
    except Exception as e:  # noqa: BLE001
        log(f'  KIS 토큰 실패 — 수급 건너뜀: {e}')
        return 0
    end = date.today().strftime('%Y%m%d')
    n_calls = n_rows = fails = 0
    for t in targets:
        if fails >= 3:                     # 연달아 3종목 실패 = 네트워크 문제 — 남은 것은 다음 회차에
            log('  KIS 연결이 계속 안 됨 — 수급은 다음 회차에')
            break
        c, ld = t['c'], t['ld']
        have = con.execute('SELECT min(date) a, max(date) b FROM flow WHERE code=?', (c,)).fetchone()
        need_back = not have['a'] or have['a'] > ld          # 상장일까지 아직 못 채움
        cursor = end
        for _ in range(14):                                    # 30거래일 × 14 ≈ 1년 반
            try:
                rows = kis.investor_daily(s, tok, c, cursor)
            except Exception as e:  # noqa: BLE001
                log(f'  KIS {c} 실패: {str(e)[:120]}')
                fails += 1
                break
            fails = 0
            n_calls += 1
            time.sleep(0.12)
            if not rows:
                break
            con.executemany(f"INSERT OR REPLACE INTO flow (date, code, {', '.join(FLOW_COLS)}) VALUES (:date, :code, {', '.join(':' + k for k in FLOW_COLS)})",
                            rows)
            n_rows += len(rows)
            oldest = min(r['date'] for r in rows)
            if oldest <= ld or (not need_back and have['b'] and oldest <= have['b']):
                break
            cursor = (datetime.strptime(oldest, '%Y-%m-%d') - timedelta(days=1)).strftime('%Y%m%d')
        con.commit()
    log(f'KIS 수급 {len(targets)}종목 · 호출 {n_calls} · 행 {n_rows}')
    return n_rows


# ---------- ETF 실제 편입 (KBJ) ----------
def etf_snapshot(codes: List[str], peer_codes: Dict[str, List[str]], log=print) -> Optional[Dict]:
    """{'asof', 'hold': {코드: [{f, n, t, wt, val, first}]}, 'peer': {코드: [{f, n, k, wsum}]}, 'first': {코드: 처음 본 날}}
    KBJ 컨테이너가 없으면 None"""
    import build_rebal as br                       # 범스보드: docker exec psql 래퍼(kbj·lit·kbj_ok)
    if not br.kbj_ok():
        log('  KBJ DB 없음 — ETF 편입 건너뜀')
        return None
    allc = sorted(set(codes) | {p for v in peer_codes.values() for p in v})
    if not allc:
        return None
    inn = ','.join(br.lit(c) for c in allc)
    asof = br.kbj('select max(asof)::text a from prv_etf.holding')[0]['a']
    # PDF 의 수량·금액은 설정 단위(CU) 1개 기준이라 펀드 전체가 아니다 → 보유액 = 비중 × 그 ETF 최근 순자산
    rows = br.kbj(f"""select h.code, h.fund_id f, f.name n, coalesce(f.ticker,'') t, coalesce(h.wt,0)::float wt,
          coalesce(h.wt,0)::float / 100 * coalesce(e.net_asset,0)::float val
        from prv_etf.holding h join prv_etf.fund f using (fund_id)
        left join lateral (select net_asset from prv_etf.etf_daily d where d.code=f.ticker order by trade_date desc limit 1) e on true
        where h.asof={br.lit(asof)} and h.code in ({inn})""")
    first = {r['code']: r['a'] for r in br.kbj(f"""select code, min(asof)::text a from prv_etf.holding where code in ({','.join(br.lit(c) for c in codes)}) group by code""")} if codes else {}
    ffirst = {(r['code'], r['f']): r['a'] for r in br.kbj(f"""select code, fund_id f, min(asof)::text a from prv_etf.holding
        where code in ({','.join(br.lit(c) for c in codes)}) group by code, fund_id""")} if codes else {}
    by = {}
    for r in rows:
        by.setdefault(r['code'], []).append(r)
    hold = {}
    for c in codes:
        hold[c] = sorted(({'f': r['f'], 'n': r['n'], 't': r['t'], 'wt': float(r['wt']), 'val': float(r['val']), 'first': ffirst.get((c, r['f']))}
                          for r in by.get(c, [])), key=lambda x: -x['val'])
    peer = {}
    for c, ps in peer_codes.items():
        agg = {}
        for p in ps:
            for r in by.get(p, []):
                a = agg.setdefault(r['f'], {'f': r['f'], 'n': r['n'], 'k': 0, 'wsum': 0.0})
                a['k'] += 1
                a['wsum'] += float(r['wt'])
        held = {x['f'] for x in hold.get(c, [])}
        peer[c] = sorted((dict(a, held=a['f'] in held) for a in agg.values() if a['k'] >= 2 or a['f'] in held),
                         key=lambda a: (-a['k'], -a['wsum']))[:8]
    return {'asof': asof, 'hold': hold, 'peer': peer, 'first': first}
