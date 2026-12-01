"""4단계: 분기 실적(DART 주요 계정) + 해외 유사기업 지금 PER(yfinance)

- DART fnlttMultiAcnt(회사 100개씩): 매출액·영업이익·당기순이익, 1분기·반기·3분기·사업보고서. 값은 원 → 억.
  분기·반기 보고서 줄은 cur = 그 분기 3개월, cur_add = 올해 누적, prev_add = 작년 같은 기간 누적.
  범스보드 history.db fin 도 같은 모양이지만 3분기 보고서를 54종목만 갖고 있어(2026-12-01) 여기서 IPO 회사·유사기업만 따로 받는다.
- LTM = 작년 연간 + 올해 누적 − 작년 같은 기간 누적 (유사기업 '지금 PER' 의 분모, 신고서와 같은 방식).
- 해외 유사기업: peer_map.json 이름 → 야후 티커, trailingPE 를 하루 한 번(.cache 아님, db kind_detail 'yf').
"""

import io
import json
import re
import time
import zipfile
from datetime import date, datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests

import dash

ROOT = Path(__file__).resolve().parent
API = 'https://opendart.fss.or.kr/api'
CORP_CACHE = ROOT / '.cache' / 'corp_codes.json'
PEER_MAP = ROOT / 'peer_map.json'
FIN_ACC = {'매출액': 'sales', '수익(매출액)': 'sales', '영업수익': 'sales', '영업이익': 'op', '영업이익(손실)': 'op',
           '당기순이익': 'ni', '당기순이익(손실)': 'ni'}
REPRTS = ('11013', '11012', '11014', '11011')          # 1분기, 반기, 3분기, 사업보고서
QOF = {'11013': 1, '11012': 2, '11014': 3, '11011': 4}

SCHEMA = """
CREATE TABLE IF NOT EXISTS fin (code TEXT NOT NULL, year INTEGER NOT NULL, reprt TEXT NOT NULL, fs TEXT NOT NULL, acc TEXT NOT NULL,
    cur REAL, cur_add REAL, prev REAL, prev_add REAL, rcept TEXT, PRIMARY KEY (code, year, reprt, fs, acc)) WITHOUT ROWID;
"""


def corp_map(s: requests.Session, key: str, log=print) -> Dict[str, str]:
    """종목코드 → DART 고유번호 (corpCode.xml, 이틀에 한 번)"""
    if CORP_CACHE.exists() and CORP_CACHE.stat().st_mtime > time.time() - 2 * 86400:
        return json.loads(CORP_CACHE.read_text(encoding='utf-8'))
    try:
        r = s.get(f'{API}/corpCode.xml', params={'crtfc_key': key}, timeout=60)
        r.raise_for_status()
        xml = zipfile.ZipFile(io.BytesIO(r.content)).read('CORPCODE.xml').decode('utf-8')
    except Exception as e:  # noqa: BLE001
        log(f'  corpCode 실패 — 옛 파일: {e}')
        return json.loads(CORP_CACHE.read_text(encoding='utf-8')) if CORP_CACHE.exists() else {}
    out = {}
    for block in xml.split('<list>')[1:]:
        cc = re.search(r'<corp_code>(\d+)</corp_code>', block)
        st = re.search(r'<stock_code>\s*(\w+)\s*</stock_code>', block)
        if cc and st:
            out[st.group(1)] = cc.group(1)
    CORP_CACHE.parent.mkdir(exist_ok=True)
    CORP_CACHE.write_text(json.dumps(out), encoding='utf-8')
    return out


def num(v):
    v = (v or '').replace(',', '').strip()
    return float(v) if v and v not in ('-',) else None


def collect(con, codes: List[str], years: List[int], log=print) -> int:
    """codes 의 분기 실적을 받아 ipo.db fin 에 넣는다"""
    con.executescript(SCHEMA)
    key = dash.env('DART_API_KEY')
    s = requests.Session()
    cm = corp_map(s, key, log)
    codes = sorted({c for c in codes if c in cm})
    n = calls = down = 0
    for y in years:
        for rp in REPRTS:
            if date(y, 1, 1) > date.today():
                continue
            if down >= 3:                  # 연달아 3묶음 실패 = 네트워크가 끊긴 것 — 다음 회차에(2026-12-01 18:30 회차가 20분을 썼다)
                break
            for i in range(0, len(codes), 100):
                if down >= 3:
                    log('  DART 연결이 계속 안 됨 — 분기 실적은 다음 회차에')
                    break
                batch = codes[i:i + 100]
                j = None
                for _ in range(3):
                    try:
                        j = s.get(f'{API}/fnlttMultiAcnt.json', params={'crtfc_key': key, 'corp_code': ','.join(cm[c] for c in batch),
                                                                       'bsns_year': str(y), 'reprt_code': rp}, timeout=40).json()
                        break
                    except (requests.RequestException, ValueError) as e:
                        log(f'  fin {y}-{rp}: {type(e).__name__}')
                        time.sleep(3)
                calls += 1
                time.sleep(0.15)
                down = down + 1 if j is None else 0
                if not j or j.get('status') not in ('000', '013'):
                    if j and j.get('status') == '020':
                        log('  DART 호출 한도 초과 — 분기 실적 중단')
                        con.commit()
                        return n
                    continue
                rows = []
                for x in j.get('list') or []:
                    acc = FIN_ACC.get((x.get('account_nm') or '').strip())
                    if not acc or not x.get('stock_code'):
                        continue
                    rows.append((x['stock_code'], y, rp, x.get('fs_div') or '', acc, num(x.get('thstrm_amount')), num(x.get('thstrm_add_amount')),
                                 num(x.get('frmtrm_amount')), num(x.get('frmtrm_add_amount')), x.get('rcept_no')))
                con.executemany('INSERT OR REPLACE INTO fin VALUES (?,?,?,?,?,?,?,?,?,?)', rows)
                n += len(rows)
    con.commit()
    log(f'분기 실적 {len(codes)}종목 · 호출 {calls} · 행 {n}')
    return n


# ---------- 읽기 ----------
def load(con, codes: List[str], min_year: Optional[int] = None) -> Dict[str, Dict]:
    """{코드: {(year, reprt): {acc: (cur, cur_add, prev, prev_add)}}} — 연결(CFS) 우선, 없으면 별도. 여기 없는 해는 범스보드 fin 으로"""
    out: Dict[str, Dict] = {}
    if not codes:
        return out
    q = ','.join('?' * len(codes))

    def put(rows):
        for r in rows:
            k = (r['year'], r['reprt'])
            d = out.setdefault(r['code'], {}).setdefault(k, {})
            fs = d.setdefault('_fs', {})
            if r['acc'] in fs and fs[r['acc']] == 'CFS' and r['fs'] != 'CFS':
                continue
            fs[r['acc']] = r['fs']
            d[r['acc']] = tuple(None if v is None else v / 1e8 for v in (r['cur'], r['cur_add'], r['prev'], r['prev_add']))

    con.executescript(SCHEMA)
    mine = list(con.execute(f'SELECT * FROM fin WHERE code IN ({q})', codes))
    have = {(r['code'], r['year'], r['reprt']) for r in mine}
    try:
        h = dash.read_db('history.db')
        old = [r for r in h.execute(f'SELECT * FROM fin WHERE code IN ({q}) AND year >= ?', (*codes, min_year or date.today().year - 3))
               if (r['code'], r['year'], r['reprt']) not in have]
        h.close()
    except Exception:  # noqa: BLE001
        old = []
    put(old)
    put(mine)
    return out


def latest_ytd(rows: Dict, year: Optional[int] = None) -> Optional[Tuple[int, int, Dict]]:
    """올해(없으면 작년) 가장 최근 분기 보고서 → (year, 분기 수, {acc: (cum, prev_cum)})"""
    if not rows:
        return None
    ys = [year] if year else sorted({y for y, _ in rows}, reverse=True)
    for y in ys:
        for rp in ('11014', '11012', '11013'):
            d = rows.get((y, rp))
            if d:
                out = {}
                for acc in ('sales', 'op', 'ni'):
                    v = d.get(acc)
                    if v:
                        cum = v[1] if v[1] is not None else v[0]
                        prev = v[3] if v[3] is not None else v[2]
                        out[acc] = (cum, prev)
                if out:
                    return y, QOF[rp], out
    return None


def annual(rows: Dict, year: int) -> Dict[str, float]:
    """연간(사업보고서) 값. 다음 해 보고서의 '전기' 값으로도 채운다"""
    out = {}
    d = rows.get((year, '11011')) or {}
    for acc in ('sales', 'op', 'ni'):
        if d.get(acc) and d[acc][0] is not None:
            out[acc] = d[acc][0]
    nxt = rows.get((year + 1, '11011')) or {}
    for acc in ('sales', 'op', 'ni'):
        if acc not in out and nxt.get(acc) and nxt[acc][2] is not None:
            out[acc] = nxt[acc][2]
    return out


RP_OF = {1: '11013', 2: '11012', 3: '11014'}


def anchor_of(text: str, value: Optional[float]) -> Optional[Tuple[float, int, int]]:
    """신고서 기준 실적 문구 → (값, 연도, 분기) — '2026년 상반기 기준 과거 12개월(LTM)' → (v, 2026, 2), '2025년 당기순이익' → (v, 2025, 4)"""
    if value is None:
        return None
    m = re.search(r'(20\d\d)\s*년', text or '')
    if not m:
        return None
    y = int(m.group(1))
    t = re.sub(r'\s', '', text)
    if re.search(r'1분기', t):
        return value, y, 1
    if re.search(r'상반기|반기|2분기', t):
        return value, y, 2
    if re.search(r'3분기', t):
        return None if '연환산' in t else (value, y, 3)
    if '연환산' in t:
        return None
    return value, y, 4


def ltm(rows: Dict, acc: str, fy_fallback: Optional[Dict[int, float]] = None, anchor: Optional[Tuple[float, int, int]] = None) -> Optional[Dict]:
    """최근 4개 분기 합 {'v', 'label', 'q'} — 작년 연간 + 올해 누적 − 작년 같은 기간 누적.
    작년 연간이 DART 에 없으면(작년 사업보고서를 안 낸 새내기) 신고서 기준 실적(anchor)에서 그 뒤 분기만큼 굴린다:
      LTM(3Q) = LTM(반기, 신고서) + 올해 3분기 − 작년 3분기   (크리에이츠 2026-12-01: 신고서 249억 → 134억)
    올해 분기 보고서가 없으면 가장 최근 연간(없으면 신고서 값 그대로)"""
    if not rows and not anchor:
        return None
    rows = rows or {}
    yt = latest_ytd(rows)
    if yt and annual(rows, yt[0]).get(acc) is not None:
        yt = None                                   # 그해 연간이 이미 나왔으면 연간이 더 새롭다
    if yt:
        y, q, d = yt
        fy = annual(rows, y - 1).get(acc)
        if fy is None and fy_fallback:
            fy = fy_fallback.get(y - 1)
        if fy is None and anchor and anchor[2] == 4 and anchor[1] == y - 1:
            fy = anchor[0]
        cur = d.get(acc)
        if cur and fy is not None and cur[1] is not None:
            return {'v': fy + cur[0] - cur[1], 'label': f'{y}.{q}Q LTM', 'q': f'{y}-{q}'}
        if anchor and anchor[1] == y and anchor[2] <= q:
            tot = anchor[0]
            for qq in range(anchor[2] + 1, q + 1):
                v = (rows.get((y, RP_OF[qq])) or {}).get(acc)
                if not v or v[0] is None or v[2] is None:
                    tot = None
                    break
                tot += v[0] - v[2]
            if tot is not None:
                return {'v': tot, 'label': f'{y}.{q}Q LTM', 'q': f'{y}-{q}', 'via': 'anchor'}
    for y in sorted({y for y, _ in rows}, reverse=True):
        a = annual(rows, y).get(acc)
        if a is not None:
            return {'v': a, 'label': f'{y} 연간', 'q': f'{y}-4'}
    if anchor:
        return {'v': anchor[0], 'label': f'{anchor[1]}.{anchor[2]}Q 신고서', 'q': f'{anchor[1]}-{anchor[2]}', 'via': 'filing'}
    return None


# ---------- 해외 유사기업 ----------
def peer_map() -> Dict[str, str]:
    if not PEER_MAP.exists():
        return {}
    m = json.loads(PEER_MAP.read_text(encoding='utf-8'))
    return {k: v for k, v in (m.get('foreign') or {}).items() if v}


def collect_foreign(con, log=print) -> int:
    """peer_map.json 의 해외 티커 → trailingPE·forwardPE·시총(하루 한 번)"""
    m = peer_map()
    if not m:
        return 0
    old = con.execute("SELECT data, fetched_at FROM kind_detail WHERE kind='yf' AND key='latest'").fetchone()
    if old and old['fetched_at'][:10] == date.today().isoformat():
        return 0
    try:
        import yfinance as yf
    except ImportError:
        log('  yfinance 없음 — 해외 유사기업 건너뜀')
        return 0
    out = json.loads(old['data']) if old else {}
    for t in sorted(set(m.values())):
        try:
            info = yf.Ticker(t).info or {}
        except Exception as e:  # noqa: BLE001
            log(f'  yf {t}: {type(e).__name__}')
            continue
        out[t] = {'pe': info.get('trailingPE'), 'fpe': info.get('forwardPE'), 'mc': info.get('marketCap'), 'cur': info.get('currency'),
                  'name': info.get('shortName'), 'at': date.today().isoformat()}
        time.sleep(0.3)
    con.execute('INSERT OR REPLACE INTO kind_detail VALUES (?,?,?,?)', ('yf', 'latest', json.dumps(out, ensure_ascii=False),
                                                                         datetime.now().isoformat(timespec='seconds')))
    con.commit()
    log(f'해외 유사기업 {sum(1 for v in out.values() if v.get("pe"))}/{len(out)} PER')
    return len(out)
