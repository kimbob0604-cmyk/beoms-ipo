"""증권신고서 원문(XML)에서 표 몇 개를 읽는다 — 1단계는 화면 표에 필요한 것만, 나머지는 2단계(docs/ipo-plan.md 4절)

- 공모가 산정 요약표: 평가 모형, ①~⑥ 항목(이름·값), 주당 평가가액, 밴드 또는 확정가
  표 열이 두 가지라(구분·수치·참고 / 구분·단위·수치·참고) '수치' 열 위치로 읽는다. 정정 문서는 정정 전·후로 두 번 나와 마지막 표를 쓴다.
- 수요예측 결과([발행조건확정]): 참여 건수·신청 수량 합계, 확약 기간별 표 → 확약 비율(수량 기준), 기관 배정 주식수
- 상장일 유통가능 비율: '유통가능 물량은 N주(M%)' 문장
0단계 표본 7개사 결과: docs/research/ipo-filing-parse.md (범스보드 폴더)
"""

import html as _html
import re
from typing import Dict, List, Optional


# 파서 판. 읽는 규칙을 바꾸면 올린다: 저장된 값의 판이 다르면 collect.py 가 받아 둔 원문을 알아서 다시 읽는다
PARSER_VERSION = '2026-12-13.2'


def clean(s: str) -> str:
    return re.sub(r'\s+', ' ', _html.unescape(re.sub(r'<[^>]+>', ' ', s or ''))).strip()


def num(s) -> Optional[float]:
    m = re.search(r'-?[\d,]+(?:\.\d+)?', str(s or ''))
    return float(m.group(0).replace(',', '')) if m else None


def tables(xml: str) -> List[List[List[str]]]:
    """<TABLE> 마다 줄(<TR>) × 칸(<TD>·<TH>·<TE>) 글자. 칸 안의 TE·TU 태그는 지우고 읽는다"""
    out = []
    for m in re.finditer(r'<TABLE[^>]*>(.*?)</TABLE>', xml, re.S):
        rows = []
        for tr in re.findall(r'<TR[^>]*>(.*?)</TR>', m.group(1), re.S):
            cells = [clean(c) for c in re.findall(r'<(?:TD|TH|TE)(?:\s[^>]*)?>(.*?)</(?:TD|TH|TE)>', tr, re.S)]
            if any(cells):
                rows.append(cells)
        out.append(rows)
    return out


def price_formula(tbs) -> Optional[Dict]:
    """공모가 산정 요약표. 값은 마지막 표(= 정정 후). band0 = 밴드가 한 값으로 접히지 않은 첫 표의 밴드
    — [발행조건확정] 정정 후 표는 밴드 자리에 확정가만 남기도 해서(엠비디 7,000~7,000) 밴드 위치는 band0 으로 판정한다"""
    hits = [rows for rows in tbs if rows and rows[0][0].replace(' ', '') == '평가방법']
    if not hits:
        return None
    ds = [_formula_table(rows) for rows in hits]
    d = ds[-1]
    if d['band'] and d['band'][0] != d['band'][1]:
        d['band0'] = d['band']                     # 정정 신고서는 마지막(정정 후) 밴드가 지금 밴드 — 정정 전 표의 옛 밴드를 쓰면 안 된다
    else:
        d['band0'] = next((x['band'] for x in ds if x['band'] and x['band'][0] != x['band'][1]), d['band'])
    return d


def _formula_table(rows) -> Dict:
    d = {'model': None, 'basis': None, 'items': [], 'per_share': None, 'band': None, 'fixed': None}
    vcol = None
    for r in rows:
        k = r[0].replace(' ', '')
        if k == '평가모형' and len(r) > 1:
            d['model'] = r[1]
        elif k == '적용재무수치' and len(r) > 1:
            d['basis'] = r[1]
        elif k == '적용근거' and '수치' in [c.replace(' ', '') for c in r]:
            vcol = [c.replace(' ', '') for c in r].index('수치') - 1      # 줄 머리(①…)가 한 칸 앞에 있다
        elif re.fullmatch(r'[①②③④⑤⑥⑦]', k) and len(r) >= 3:
            v = r[vcol + 1] if vcol is not None and len(r) > vcol + 1 else r[2]
            unit = r[2] if vcol == 2 and len(r) > 2 else ''
            d['items'].append({'no': k, 'name': r[1], 'value': v + (unit if unit and unit not in v else '')})
        elif k.startswith('주당평가'):
            v = [c for c in r[1:] if re.search(r'\d', c)]
            d['per_share'] = num(v[0]) if v else None
        elif '확정공모가' in k:
            v = [c for c in r[1:] if re.search(r'\d', c)]
            d['fixed'] = num(v[0]) if v else None
        elif k in ('공모가산정결과', '희망공모가액', '희망공모가액밴드', '희망공모가액범위'):
            v = [c for c in r[1:] if re.search(r'\d', c)]
            if v:
                b = re.findall(r'[\d,]{3,}', v[0])
                d['band'] = [num(b[0]), num(b[-1])] if b else None
                m = re.search(r'최종\s*공모가액을\s*([\d,]+)\s*원', ' '.join(r))
                if m:
                    d['fixed'] = num(m.group(1))
    sh = next((x for x in d['items'] if '주식수' in x['name'].replace(' ', '')), None)
    d['shares'] = num(sh['value']) if sh else None
    return d


COMMIT_ROW = re.compile(r'(\d+)(일|주|주일|개월|년)(?:이상)?(?:확약)?')
TOTAL_LABS = ('합계', '계', '총계', '총합계', '총합', '전체')


def _lab(r) -> str:
    return re.sub(r'\s', '', r[0]) if r else ''


def _cn(cells, j) -> float:
    """칸 숫자. '-', 빈칸, 자리 없음 = 0"""
    if j is None or j < 0 or j >= len(cells):
        return 0.0
    return 0.0 if cells[j] in ('-', '') else (num(cells[j]) or 0.0)


def _commit_tables(tbs) -> List[Dict]:
    """'의무보유 확약기간별 수요예측 참여내역' 표들 → [{'rows': [(줄 이름, 칸들)], 'step', 'has_total'}].
    표는 투자자 유형별 [건수, 수량(, 신청가격)] 묶음이 옆으로 이어진다. 국내 표 뒤에 줄 이름 칸 없이 (외국 + 합계)만 이어 적은
    표가 오기도 해서(나라스페이스, 스트라드비젼) 그런 표는 바로 앞 표의 줄 이름을 차례로 빌린다"""
    out, prev = [], None
    for i, rows in enumerate(tbs):
        labs = [_lab(r) for r in rows]
        body = None
        if '미확약' in labs:
            first = next(k for k, l in enumerate(labs) if l == '미확약' or COMMIT_ROW.fullmatch(l))
            head = rows[:first]
            body = [(l, r[1:]) for l, r in zip(labs[first:], rows[first:])]
        elif prev and i - prev[0] <= 2:
            data = [r for r in rows if r and all(is_num_cell(c) or c == '' for c in r)]
            head = [r for r in rows if r not in data]
            if len(data) == len(prev[1]) and any(re.sub(r'\s', '', c) in TOTAL_LABS for r in head for c in r):
                body = [(l, r) for l, r in zip(prev[1], data)]
        if not body:
            continue
        if '미확약' in labs:
            prev = (i, [l for l, _ in body])
        sub = next((r for r in reversed(head) if any(re.sub(r'\s', '', c).startswith('수량') for c in r)), None)
        width = max(len(c) for _, c in body)
        step = len({re.sub(r'\s|\(.*?\)', '', c) for c in sub if c}) if sub else (3 if width % 3 == 0 else 2)
        out.append({'rows': body, 'step': step if step in (2, 3) else (3 if width % 3 == 0 else 2), 'width': width,
                    'has_total': any(re.sub(r'\s', '', c) in TOTAL_LABS for r in head for c in r[1:] or r)})
    return out


def commit_ratio(tbs, tot_qty: Optional[float]) -> Dict:
    """수요예측 신청 단계의 의무보유 확약 비율(신청 수량 기준, 국내 + 외국 전체).
    문서마다 표가 국내 / (외국 + 합계)로 나뉘거나 '합계' 줄이 확약 소계이고 '총합계' 가 전체이기도 해서(대성하이텍)
    줄, 열 이름이 아니라 값으로 찾는다.
      ① 합계류 줄에서 수요예측 전체 신청 수량과 같은(0.1%) 칸 = 전체 수량 열 → 그 열의 미확약 ÷ 전체
      ② 이어진 유형별 표의 수량을 더해 전체와 같을 때(합계 묶음이 겹치면 빼고)
      ③ '합계' 머리가 있는 표의 마지막 묶음이 전체와 2% 안(가격 미제시분을 뺀 표 등) — 표 자체 합계를 분모로, 차이를 같이 남긴다
    어느 것도 아니면 비율을 내지 않는다(미확인). 일부 표만으로 어림하지 않는다.
    2026-12-13 전에는 유형 열을 다 더해 외국 + 합계가 겹치거나 국내만 잡혔다(에스켐 99.2% → 0.8%, 인터엑스 0.09% → 0.08%)"""
    none = {'commit': None, 'commit_src': None}
    if not tot_qty:
        return none
    gap = lambda q: abs(q / tot_qty - 1)                 # noqa: E731

    def done(all_, unc, by, n_all, n_unc, src):
        by = {k: v for k, v in by.items() if v}
        if not all_ or unc > all_ * 1.0001:
            return none
        return {'commit': round(1 - min(unc, all_) / all_, 4), 'commit_qty': all_ - unc, 'commit_by': by or None, 'commit_src': src,
                'commit_n': round(1 - n_unc / n_all, 4) if n_all and n_unc is not None and n_unc <= n_all else None,
                'commit_ok': abs(sum(by.values()) + unc - all_) <= max(2, all_ * 1e-5),
                'commit_gap': round(gap(all_), 4) if gap(all_) > 0.001 else None}

    def col(t, j, src):
        rows = dict(reversed(t['rows']))                 # 같은 이름이 둘이면 앞의 것
        tr = next(c for l, c in reversed(t['rows']) if l in TOTAL_LABS and gap(_cn(c, j)) <= 0.02)
        by = {}
        for l, c in t['rows']:
            m = COMMIT_ROW.fullmatch(l)
            if m:
                by[f'{m.group(1)}{m.group(2)}'] = by.get(f'{m.group(1)}{m.group(2)}', 0) + _cn(c, j)
        return done(_cn(tr, j), _cn(rows['미확약'], j), by, _cn(tr, j - 1) if j else None, _cn(rows['미확약'], j - 1) if j else None, src)

    ts = _commit_tables(tbs)
    for t in reversed(ts):                               # ① 뒤 = 정정 후
        for l, c in reversed(t['rows']):
            if l in TOTAL_LABS:
                j = next((j for j in range(len(c) - 1, -1, -1) if gap(_cn(c, j)) <= 0.001), None)
                if j is not None:
                    return col(t, j, '합계 열')
    def qsum(t, cells, drop_last):                       # 묶음마다 둘째 칸 = 수량
        js = list(range(1, t['width'], t['step']))
        return sum(_cn(cells, j) for j in (js[:-1] if drop_last else js))
    for end in range(len(ts) - 1, -1, -1):               # ② 뒤에서부터 1~3개 표
        for n in (1, 2, 3):
            run = ts[max(0, end - n + 1):end + 1]
            if len(run) != n:
                continue
            for mask in range(2 ** n):
                drop = [bool(mask >> k & 1) for k in range(n)]
                tot = {}
                for t, d in zip(run, drop):
                    seen = set()
                    for l, c in t['rows']:
                        m = COMMIT_ROW.fullmatch(l)
                        key = '미확약' if l == '미확약' else '합계' if l in TOTAL_LABS else f'{m.group(1)}{m.group(2)}' if m else None
                        if key and not (key == '합계' and key in seen):
                            seen.add(key)
                            tot[key] = tot.get(key, 0) + qsum(t, c, d)
                if tot.get('합계') and gap(tot['합계']) <= 0.001 and '미확약' in tot:
                    return done(tot['합계'], tot['미확약'], {k: v for k, v in tot.items() if k not in ('합계', '미확약')}, None, None, '유형별 표 합산')
    for t in reversed(ts):                               # ③
        if t['has_total']:
            j = t['width'] - (2 if t['step'] == 3 else 1)
            if any(l in TOTAL_LABS and gap(_cn(c, j)) <= 0.02 for l, c in t['rows']):
                return col(t, j, '합계 열(표 합계 기준)')
    return none


def bookbuild(tbs, xml_text: str) -> Optional[Dict]:
    """[발행조건확정] 수요예측 결과: 건수, 신청 수량 합계, 확약 비율(신청 수량 기준), 기관 배정 주식수 → 기관 경쟁률"""
    tot = None
    for rows in tbs:
        txt = ' '.join(' '.join(r) for r in rows)
        if '참여건수' in txt and '신청수량' in txt:
            for r in rows:
                if r and r[0].replace(' ', '') in ('합계', '계', '총계') and len(r) > 3:
                    v = [num(c) for c in r[1:] if '%' not in c and num(c) is not None]      # 열 배치가 달라도(져스텍) 비율 칸은 뺀다
                    if len(v) >= 2 and v[1] > 1000:
                        tot = {'n': v[0], 'qty': v[1]}
            if tot:
                break
    if not tot:
        return None
    cm = commit_ratio(tbs, tot['qty'])
    full = clean(xml_text)
    m = re.search(r'기관투자자\s*배정\s*주식수\s*[:：]?\s*([\d,]+)\s*주', full)
    inst = num(m.group(1)) if m else None
    return {'n': tot['n'], 'qty': tot['qty'], **cm, 'inst_shares': inst,
            'inst_ratio': round(tot['qty'] / inst, 1) if inst and tot['qty'] else None}


FLOAT_A = re.compile(r'(?:상장\s*(?:일|직후|당일)[^.%]{0,30}?)유통\s*가능\s*(?:물량|주식수?)[은는이가]?\s*(?:총\s*)?([\d,]{5,})\s*주\s*\(([^)]{0,40}?)([\d\.]+)\s*%')
FLOAT_B = re.compile(r'([\d\.]+)\s*%\s*에\s*해당하는\s*([\d,]{5,})\s*주[는은]?\s*상장\s*(?:일|직후|당일)[^.%]{0,20}?유통\s*가능')
FLOAT_OLD = re.compile(r'유통\s*가능\s*(?:물량|주식수?)[^.%]{0,80}?([\d,]{5,})\s*주\s*\(([^)]{0,40}?)([\d\.]+)\s*%')


def float_sentences(xml_text: str) -> List[Dict]:
    """'상장일(상장 직후) 유통가능 물량 N주(M%)', 'M%에 해당하는 N주는 상장 직후 유통가능' 문장들 → [{'sh', 'ratio', 'pos'}] 문서 순서.
    '1개월 후 928,794주(누적 49.74%)' 같은 추가, 누적 문장은 뺀다 — 2026-12-13 전에는 문서에서 처음 걸리는 것을 써서
    다비오가 정정 전 문단의 '1개월 뒤 누적 49.74%' 로 잡혔다(바른 값 37.77%)"""
    full = clean(xml_text)
    out = []
    for m in FLOAT_A.finditer(full):
        out.append({'sh': num(m.group(1)), 'ratio': float(m.group(3)) / 100, 'pos': m.start()})
    for m in FLOAT_B.finditer(full):
        out.append({'sh': num(m.group(2)), 'ratio': float(m.group(1)) / 100, 'pos': m.start()})
    for m in FLOAT_OLD.finditer(full):                    # 옛 식: 앞 60자에 추가, 누적, N개월 뒤 같은 말이 없을 때만
        seg = full[max(0, m.start() - 60):m.end()]
        if re.search(r'추가|누적|\d\s*(?:일|개월|년)\s*(?:후|뒤|경과)', seg) or any(abs(o['pos'] - m.start()) < 80 for o in out):
            continue
        out.append({'sh': num(m.group(1)), 'ratio': float(m.group(3)) / 100, 'pos': m.start()})
    return sorted((o for o in out if o['ratio'] <= 1), key=lambda o: o['pos'])


def _total_ok(t) -> bool:
    """주주별 표 '합계' 줄을 제대로 읽었는지: 매각제한 + 유통가능 = 공모 후 보유(0.1% 안), 0 < 유통가능 < 보유.
    열 배치가 다른 옛 서식은 이 줄이 어긋난다(이닉스 유통 218% 같은 값이 나온다) → 그런 줄은 근거로 쓰지 않는다"""
    return bool(t and t.get('post') and t.get('free') and 0 < t['free'] < t['post']
                and abs((t.get('rst') or 0) + t['free'] - t['post']) <= max(2, t['post'] * 0.001))


def _vote(c: Dict, order, tol) -> tuple:
    """출처별 값 c 에서 서로 맞는 것이 가장 많은 값을 고른다(같으면 order 순서). (고른 출처, 같은 값을 낸 출처 수, 혼자 다른 출처들)"""
    keys = [k for k in order if k in c]
    same = {k: [j for j in keys if abs(c[j] - c[k]) <= tol(c[k])] for k in keys}
    src = max(keys, key=lambda k: (len(same[k]), -keys.index(k)))
    return src, len(same[src]), [k for k in keys if k not in same[src]]


def listing_shares(xml_text: str, lad=None, hold=None) -> Optional[Dict]:
    """상장 예정 주식수(공모 후 발행주식 총수. 주식매수선택권 같은 잠재 주식은 뺀다). 시가총액 = 공모가 × 이 값.
    ① 주주별 매각제한 표 '합계' 줄의 공모 후 보유주식(그 줄이 제대로 읽힌 때만) ② 유통 사다리 마지막 줄(100%)
    ③ '상장예정주식수는 N주' 문장 중 가장 많이 나온 값(같으면 뒤 = 정정 후). 서로 맞는 출처가 많은 값을 쓴다.
    공모가 산정표의 '적용 주식수'는 희석 주식을 넣은 값이라(다비오 8,925,821 vs 상장 예정 8,401,071) 쓰지 않는다"""
    c = {}
    t = (hold or {}).get('total') or {}
    if _total_ok(t):
        c['주주별 표 합계'] = t['post']
    if lad and lad[-1].get('sh') and lad[-1].get('pct') and lad[-1]['pct'] >= 0.9999:
        c['유통 사다리 표'] = lad[-1]['sh']
    vs = [num(m.group(1)) for m in re.finditer(r'상장\s*예정\s*주식\s*수[는은]?\s*(?:총\s*)?([\d,]{6,})\s*주', clean(xml_text))]
    if vs:
        c['문장'] = max(set(vs), key=lambda v: (vs.count(v), len(vs) - vs[::-1].index(v)))
    if not c:
        return None
    src, agree, _ = _vote(c, ('주주별 표 합계', '유통 사다리 표', '문장'), lambda v: 1)
    return {'sh': c[src], 'src': src, 'agree': agree, 'cands': c}


def float_info(xml_text: str, lad=None, hold=None) -> Optional[Dict]:
    """상장일 유통 가능 물량(신고서 기준, 기관 확약 배정 전).
    ① 주주별 매각제한 표 '합계' 줄의 유통가능물량(그 줄이 제대로 읽힌 때만) ② 유통 사다리 표의 '상장일' 줄(둘 다 마지막 표 = 정정 후)
    ③ 문장(주식수 ÷ 상장 예정 주식수 = 적힌 비율인 것 중 마지막. 그런 문장이 없으면 표가 하나도 없을 때만 마지막 문장).
    서로 맞는(0.5%p) 출처가 가장 많은 값을 쓴다. 맞는 짝이 없고 출처끼리 1%p 넘게 다르면 conflict(화면에 '확인 필요').
    2026-12-13 전에는 문서에서 처음 걸리는 문장을 써서 다비오 49.74%(바른 값 37.77%), 채비 61.36%(23.18%), 져스텍 1.33%(29.4%)였다"""
    c = {}
    t = (hold or {}).get('total') or {}
    if _total_ok(t):
        c['주주별 표 합계'] = {'sh': t['free'], 'ratio': round(t['free'] / t['post'], 4), 'total': t['post']}
    st0 = next((x for x in lad or [] if x.get('n') == 0), None)
    last = (lad or [None])[-1]
    tot = last['sh'] if last and last.get('sh') and last.get('pct') and last['pct'] >= 0.9999 else None
    if st0 and st0.get('sh'):
        r = st0['pct'] if st0.get('pct') else (st0['sh'] / tot if tot else None)
        if r and 0 < r < 1:
            c['유통 사다리 표'] = {'sh': st0['sh'], 'ratio': round(r, 4), 'total': tot}
    ss = float_sentences(xml_text)
    ls = listing_shares(xml_text, lad, hold) or {}
    tots = [ls['sh']] if ls.get('src') in ('주주별 표 합계', '유통 사다리 표') else list((ls.get('cands') or {}).values())
    good = [o for o in ss if o['sh'] and 0 < o['ratio'] < 1 and any(abs(o['sh'] / T - o['ratio']) <= 0.0006 for T in tots if T)]
    if good:
        c['문장'] = {'sh': good[-1]['sh'], 'ratio': round(good[-1]['ratio'], 4), 'total': None}
    elif ss and not c and 0 < ss[-1]['ratio'] < 1:
        c['문장'] = {'sh': ss[-1]['sh'], 'ratio': round(ss[-1]['ratio'], 4), 'total': None, 'unchecked': True}
    if not c:
        return None
    rs = {k: v['ratio'] for k, v in c.items()}
    src, agree, other = _vote(rs, ('주주별 표 합계', '유통 사다리 표', '문장'), lambda v: 0.005)
    lone = agree == 1 and any(abs(rs[k] - rs[src]) > 0.01 for k in other)
    return {**{k: v for k, v in c[src].items() if k != 'unchecked'}, 'src': src, 'agree': agree, 'conflict': bool(lone),
            'single': bool(c[src].get('unchecked')),          # 문장 하나뿐이고 주식수로 되짚어 볼 표가 없다(값은 쓰되 표시해 둔다)
            'cands': rs}


def float_ratio(xml_text: str) -> Optional[float]:
    """문장만으로 읽은 상장일 유통 가능 비율(표가 없는 문서용). 표까지 보는 것은 float_info"""
    ss = float_sentences(xml_text)
    return ss[-1]['ratio'] if ss else None


# ---------- 공모 조건: 증권 수량, 가액, 청약, 납입, 배정 (DART 자동 수집, 2026-12-13) ----------
def kdate(s) -> Optional[str]:
    """'2026년 12월 09일', '2026.12.09' → '2026-12-09'"""
    m = re.search(r'(20\d\d)\s*[년.\-/]\s*(\d{1,2})\s*[월.\-/]\s*(\d{1,2})', s or '')
    return f'{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}' if m else None


def _span(s) -> Optional[List[float]]:
    """'250,000 주~ 300,000 주' → [250000, 300000], '212,500 주' → [212500, 212500], '25.0%~ 30.0%' → [25, 30]"""
    v = [num(x) for x in re.findall(r'\d[\d,]*(?:\.\d+)?', s or '')]
    v = [x for x in v if x is not None]
    return [v[0], v[-1]] if v else None


ALLOC_LABS = {'우리사주조합': '우리사주조합', '일반청약자': '일반청약자', '일반투자자': '일반청약자', '기관투자자': '기관투자자',
              '합계': '합계', '계': '합계'}


def offer_terms(tbs) -> Optional[Dict]:
    """신고서 본문의 공모 조건 표(마지막 표 = 정정 후 본문).
      sec   '증권의 종류, 증권 수량, 액면가액, 모집(매출)가액, 모집(매출)총액, 모집(매출)방법' → 공모 주식수, 주당 가액, 총액
      sched '청약기일, 납입기일, 청약공고일, 배정공고일, 배정기준일' → 청약 시작, 끝, 납입일
      alloc '공모대상, 주식수, 비율' → 우리사주조합, 일반청약자, 기관투자자 배정(확정 전에는 범위)
    가액은 확정 전에는 희망 밴드 하단, [발행조건확정] 뒤에는 확정가다(어느 쪽인지는 공시 단계로 판단 — 여기서는 적힌 값만 읽는다).
    상장 예정일은 신고서에 없다(거래소가 정함) → KIND 일정을 쓴다"""
    sec = sched = alloc = None
    for rows in tbs:
        if len(rows) < 2:
            continue
        h = [re.sub(r'\s', '', c) for c in rows[0]]
        if '증권수량' in h and any(c.startswith('모집(매출)가액') for c in h) and len(rows[1]) >= len(h):
            r = rows[1]
            g = lambda k: next((r[i] for i, c in enumerate(h) if c.startswith(k)), None)      # noqa: E731
            sec = {'kind': g('증권의종류'), 'shares': num(g('증권수량')), 'par': num(g('액면가액')), 'price': num(g('모집(매출)가액')),
                   'amount': num(g('모집(매출)총액')), 'method': g('모집(매출)방법')}
        elif '청약기일' in h and '납입기일' in h and len(rows[1]) >= 2:
            r = rows[1]
            g = lambda k: r[h.index(k)] if k in h and h.index(k) < len(r) else None           # noqa: E731
            sub = g('청약기일') or ''
            d0 = kdate(sub)
            d1 = kdate(sub.split('~', 1)[1]) if '~' in sub else d0
            if d0 and not d1:                           # '2026.12.9(수)~12.10(목)' — 뒤 날짜에 해가 없다
                m = re.search(r'(\d{1,2})\s*[월.\-/]\s*(\d{1,2})', sub.split('~', 1)[1])
                if m:
                    d1 = f'{d0[:4]}-{int(m.group(1)):02d}-{int(m.group(2)):02d}'
                    if d1 < d0:                         # 해를 넘기는 청약(12월 말 ~ 1월 초)
                        d1 = f'{int(d0[:4]) + 1}{d1[4:]}'
            sched = {'sub_from': d0, 'sub_to': d1, 'pay': kdate(g('납입기일')),
                     'notice': kdate(g('청약공고일')), 'alloc_notice': kdate(g('배정공고일'))}
        elif h[0] in ('공모대상', '구분', '청약대상', '배정대상'):
            i_sh = next((i for i, c in enumerate(h) if c.endswith('주식수')), None)
            i_pc = next((i for i, c in enumerate(h) if c.endswith('비율')), None)
            if i_sh is None or i_pc is None:
                continue
            a = {}
            for r in rows[1:]:
                k = ALLOC_LABS.get(re.sub(r'\s|\(.*?\)|주\d+\)?', '', r[0]) if r else '')
                if k and len(r) > max(i_sh, i_pc):
                    sh, pc = _span(r[i_sh]), _span(r[i_pc])
                    if sh and sh[0] >= 1:
                        a[k] = {'sh': sh, 'pct': [round(x / 100, 4) for x in pc] if pc else None}
            if '합계' in a and len(a) >= 3:              # 배정 대상이 둘 이상이고 합계가 있는 표만(기관만 적은 요약 표는 건너뛴다)
                alloc = a
    if not (sec or sched or alloc):
        return None
    ok = None
    if alloc and alloc.get('합계'):
        parts = [v['sh'] for k, v in alloc.items() if k != '합계']
        t = alloc['합계']['sh'][0]
        ok = sum(p[0] for p in parts) <= t + 1 <= sum(p[1] for p in parts) + 2          # 범위 배정이면 합계가 그 사이
    return {'sec': sec, 'sched': sched, 'alloc': alloc, 'alloc_ok': ok}


# ---------- 2단계: 투자설명서(전문)에서 더 읽는 표 ----------
def tables_ctx(xml: str) -> List[tuple]:
    """(줄 목록, 표 바로 앞 글 300자) — 앞 글에서 '(단위: 천원)' 같은 단위를 읽는다"""
    out = []
    for m in re.finditer(r'<TABLE[^>]*>(.*?)</TABLE>', xml, re.S):
        rows = []
        for tr in re.findall(r'<TR[^>]*>(.*?)</TR>', m.group(1), re.S):
            cells = [clean(c) for c in re.findall(r'<(?:TD|TH|TE)(?:\s[^>]*)?>(.*?)</(?:TD|TH|TE)>', tr, re.S)]
            if any(cells):
                rows.append(cells)
        out.append((rows, clean(xml[max(0, m.start() - 1500):m.start()])[-300:]))
    return out


def signed(s) -> Optional[float]:
    """'(1,826,074)' · '△1,826' · '-1,826' → 음수"""
    s = str(s or '').strip()
    v = num(s)
    if v is None:
        return None
    return -abs(v) if s.startswith('(') or s.startswith('△') or s.startswith('▲') or s.startswith('-') else v


def peers(tbs) -> Optional[Dict]:
    """유사기업 최종 표: 첫 줄 = 구분 + 회사 이름들, 'PER'(또는 EV/EBITDA·PBR·PSR) 줄, '적용 …' 줄. 마지막 표(정정 후)를 쓴다"""
    hit = None
    for rows in tbs:
        if len(rows) < 3 or rows[0][0].replace(' ', '') not in ('구분', '') or len(rows[0]) < 2:
            continue
        # 줄 이름 앞 기호('E. 최종 PER (D/C)' · '(E) PER')는 떼고 본다 — 삼진식품
        labs = {re.sub(r'^(?:\([A-Z]\)|[A-Z]\.)', '', r[0].replace(' ', '')).replace('최종', ''): r for r in rows if r}
        # 줄 이름 서식: 'PER' · 'PER(E=D/C)' · 'PER(배)(E=…)' / 적용 줄: '적용 PER' · '평균 PER' · '3개사 평균 PER(배)'
        metric = mrow = None
        for m_ in ('EV/EBITDA', 'PER', 'PBR', 'PSR'):
            mrow = next((v for k, v in labs.items() if k.startswith(m_) and not any(w in k for w in ('평균', '적용', '거래배수'))), None)
            if mrow:
                metric = m_
                break
        applied = next((v for k, v in labs.items() if metric and metric in k and any(w in k for w in ('적용', '평균', '거래배수'))), None) \
            or next((v for k, v in labs.items() if metric and re.fullmatch(r'(단순|산술)?평균(\(배\))?|적용(배수)?(\(배\))?', k) and len(v) > 1 and num(v[-1]) is not None), None)
        if not (metric and applied):
            continue
        # '한계'·'산식' 설명 표도 같은 줄 이름을 가진다 → 숫자가 붙은 회사가 하나는 있어야 유사기업 표(2026-12-01 8곳이 '한계' 표를 잡았다)
        names = [re.sub(r'\(주\)|㈜|주식회사', '', n).strip() for n in rows[0][1:]]
        vals = [num(v) for v in mrow[1:]][:len(names)]
        keep = [(n, v) for n, v in zip(names, vals) if re.sub(r'\s', '', n) not in PEER_JUNK]
        if any(v is not None for _, v in keep):
            hit = (metric, keep, applied)
    if not hit:
        return None
    metric, keep, applied = hit
    return {'metric': metric, 'names': [n for n, _ in keep], 'values': [v for _, v in keep],
            'applied': next((num(v) for v in reversed(applied[1:]) if num(v) is not None), None)}   # '평균 PER | 3개사 | 16.75' — 마지막 숫자


PEER_JUNK = {'산식', '한계', '비고', '국내', '해외', '산출근거', '평균', '구분', '적용', '합계', '내용'}


def est_calc(tbs) -> Optional[Dict]:
    """추정 이익 현재가치 계산 표: 'YYYY년 추정 당기순이익' → '연 할인율' → 현재가치 → 적용 주식수 → 적용 PER → 주당 평가가액"""
    for rows in tbs:
        labs = [r[0].replace(' ', '') for r in rows if r]
        if not any('할인율' in l and ('연' in l or '연간' in l) for l in labs):
            continue
        d = {}
        for r in rows:
            k = r[0].replace(' ', '')
            v = r[1] if len(r) > 1 else ''
            m = re.search(r'(20\d\d)년', k)
            if m and '추정' in k and '현재가치' not in k and '현가' not in k and 'raw' not in d:
                d['year'], d['raw'], d['item'] = int(m.group(1)), v, r[0]
            elif '할인율' in k and 'rate' not in d:
                d['rate'] = num(v) / 100 if num(v) and num(v) > 1 else num(v)
            elif ('현재가치' in k or '현가' in k) and 'pv' not in d:
                d['pv'] = v
        if 'raw' in d and 'rate' in d:
            return d
    return None


UNIT = {'원': 1e-8, '천원': 1e-5, '백만원': 1e-2, '억원': 1.0}


def estimates(ctx, calc: Optional[Dict] = None) -> Optional[Dict]:
    """추정 손익 표: 머리 줄에 'YYYY년(E)' 가 있고 매출액·영업이익 줄이 있는 첫 표 → 억원.
    단위는 표 앞 글 '(단위: 천원)' 에서, 없으면 추정 이익 현가 표의 원 이익(백만원)과 견줘 정한다"""
    for rows, before in ctx:
        if len(rows) < 3:
            continue
        head = rows[0]
        if not re.search(r'20\d\d\s*(?:년도?)?\s*\(?\s*[EF]\b', ' '.join(head)):      # 2026년(E) · 2026년도(E) · 2027F
            continue
        labs = {}
        for r in rows:
            k = re.sub(r'\s|\(손실\)|\(이익\)', '', r[0])
            if k in ('매출액', '영업수익', '매출') and 'sales' not in labs:
                labs['sales'] = r
            elif (k.startswith('영업이익') or k.startswith('영업손익')) and 'op' not in labs:
                labs['op'] = r
            elif (k.startswith('당기순이익') or k.startswith('당기순손익') or k in ('순이익', '순손익')) and 'ni' not in labs:
                labs['ni'] = r
        if 'sales' not in labs or 'op' not in labs:
            continue
        years = []
        for c in head[1:]:
            m = re.search(r'(20\d\d)', c)
            kind = 'E' if re.search(r'\(?\s*[EF]\s*\)?(?![a-z])', c.replace('(A)', '')) and not re.search(r'\(A\)', c) else ('H' if '반기' in c or '분기' in c else 'A')
            years.append({'y': int(m.group(1)) if m else None, 'k': kind, 'label': c})
        mu = re.search(r'단위\s*[:：]?\s*(백만원|천원|억원|원)', before)
        unit = UNIT[mu.group(1)] if mu else None
        n = len(years)
        vals = {k: [signed(c) for c in r[1:1 + n]] for k, r in labs.items()}
        if unit is None and calc and calc.get('year') and 'ni' in vals:
            raw = num(calc['raw'])
            idx = next((i for i, y in enumerate(years) if y['y'] == calc['year']), None)
            v = vals['ni'][idx] if idx is not None and idx < len(vals['ni']) else None
            if raw and v:
                scale = v / raw                       # 원 이익은 보통 백만원
                unit = 1e-5 if 300 < scale < 3000 else 1e-2 if 0.3 < scale < 3 else 1e-8 if scale > 3e5 else None
        if unit is None:
            return {'years': years, 'unit': None, **{k: v for k, v in vals.items()}}
        return {'years': years, 'unit': '억원', **{k: [round(x * unit, 1) if x is not None else None for x in v] for k, v in vals.items()}}
    return None


LADDER = re.compile(r'상장\s*(?:일|후\s*(\d+)\s*(일|개월|년))\s*(?:뒤|후)?\s*(?:추가\s*)?(?:유통|출회)\s*가')


def ladder(tbs) -> Optional[List[Dict]]:
    """'상장일 유통가능 / 상장후 15일 뒤 / 1개월 … / 3년 뒤' 누적 표 → [{'d': 일수(달·년은 달력), 'unit', 'n', 'sh', 'pct', 'sh_opt'}]
    sh_opt = 주식매수선택권·신주인수권까지 넣은 주식수(있으면). 마지막 표(정정 후)를 쓴다. 기관 확약 배정 전 기준"""
    hit = None
    for rows in tbs:
        head = ' '.join(' '.join(r) for r in rows[:2]).replace(' ', '')
        cum2 = '누적' in head and '추가' in head          # 서식 2: 추가(주식수·지분율) | 누적(주식수·지분율)
        steps = []
        for r in rows:
            m = LADDER.search(r[0])
            if not m:
                continue
            ns = [num(c) for c in r[1:] if num(c) is not None]
            if not ns:
                continue
            n, u = (int(m.group(1)), m.group(2)) if m.group(1) else (0, '일')
            if cum2 and len(ns) >= 4:
                steps.append({'n': n, 'unit': u, 'sh': ns[2], 'pct': ns[3] / 100 if ns[3] <= 100 else None, 'sh_opt': None})
            else:                                          # 서식 1: 누적(주식수·비율) | 선택권 포함 누적(주식수·비율)
                steps.append({'n': n, 'unit': u, 'sh': ns[0], 'pct': ns[1] / 100 if len(ns) > 1 and ns[1] <= 100 else None,
                              'sh_opt': ns[2] if len(ns) > 2 else None})
        if len(steps) >= 3:
            # 서식 3: 시점마다 '새로 풀리는 수량'만 적은 표(니어스랩) — 값이 줄어들면 누적이 아니므로 더해서 누적으로 바꾼다
            if any(b['sh'] < a['sh'] for a, b in zip(steps, steps[1:])):
                acc = pacc = 0
                for st in steps:
                    acc += st['sh']
                    pacc += st['pct'] or 0
                    st['sh'], st['pct'], st['sh_opt'] = acc, round(pacc, 4) if pacc else None, None
            hit = steps
    return hit


def result_report(tbs) -> Dict:
    """증권발행실적보고서: 최종 배정(기관·일반·우리사주·인수회사=미달 인수) + 기관 확약 기간별 배정 수량"""
    out = {}
    for rows in tbs:
        h = ' '.join(rows[0]).replace(' ', '') if rows else ''
        if '최초배정' in h and '최종배정' in h and len(rows) > 2:
            sub = [c.replace(' ', '') for c in rows[1]]          # 둘째 줄: 수량·비율·건수·수량·금액·비율·건수·수량·금액·비율
            qi = max((i for i, c in enumerate(sub) if c == '수량'), default=None)
            for r in rows[2:]:
                k = r[0].replace(' ', '')
                if k in ('우리사주조합', '기관투자자', '일반투자자', '인수회사', '계', '합계') and qi is not None and len(r) > qi + 1:
                    out.setdefault('alloc', {})[k] = num(r[qi + 1]) if r[qi + 1] not in ('-', '') else 0
        if ('확약' in h or h.startswith('보호예수') or h.startswith('의무보유')) and any(r and r[0].replace(' ', '') == '미확약' for r in rows):
            # 줄 이름이 '6개월 확약' 인 문서도, '6개월', '15일' 만 적은 문서도 있다(하나에어로 — 2026-12-13 전에는 뒤쪽을 못 읽어
            # 확약 배정이 한 줄도 안 나왔다). 저장 이름은 'N개월확약' 으로 맞춘다. 값 = 마지막 묶음(합계)의 수량
            lock = {}
            for r in rows:
                k = r[0].replace(' ', '')
                m = COMMIT_ROW.fullmatch(k)
                key = '미확약' if k == '미확약' else '계' if k in ('합계', '계', '총계') else f"{m.group(1)}{m.group(2).replace('주일', '주')}확약" if m else None
                if key and len(r) >= 3:
                    lock[key] = num(r[-2]) if r[-2] not in ('-', '') else 0
            tot = lock.get('계')
            if tot:
                out['lock'] = lock
                got = sum(v or 0 for k, v in lock.items() if k != '계')
                out['lock_ok'] = abs(got - tot) <= max(2, tot * 1e-5)          # 기간별 + 미확약 = 계
                out['lock_commit'] = round(1 - (lock.get('미확약') or 0) / tot, 4)   # 배정 기준 확약 비율
    return out


def major_holder(tbs) -> Optional[Dict]:
    """주주별 매각제한 표에서 최대주주 등 합(공모 전·후 지분율). 지수 유동시총 근사(1 − 최대주주 등)에 쓴다 (3단계)
    서식: ① '최대주주등 소계' 한 줄 ② '최대주주 등' 묶음 뒤 첫 '소계' ③ 최대주주 쪽만 담은 표의 '합계'(100% 미만). 마지막 표(정정 후)를 쓴다"""
    def pct2(r):
        p = [num(c) for c in r[1:] if '%' in c and num(c) is not None]
        return {'pre': round(p[0] / 100, 4), 'post': round(p[1] / 100, 4)} if len(p) >= 2 and p[0] > 0 and 1 <= p[1] <= 100 else None   # 공모 전 0% 줄은 다른 표
    hit = None
    for rows in tbs:
        in_major = False
        for r in rows:
            k = r[0].replace(' ', '')
            if k.startswith('최대주주'):
                if '소계' in k or '합계' in k:
                    hit = pct2(r) or hit
                    in_major = False
                else:
                    in_major = True
            elif in_major and k in ('소계', '계'):
                hit = pct2(r) or hit
                in_major = False
            elif in_major and k.startswith('합계'):
                v = pct2(r)
                if v and v['post'] < 0.95:
                    hit = v
                in_major = False
    return hit


# ---------- 주주별 보유·매각제한 (2026-12-03 사용자 요청: 주주별 지분 분해·풀리는 순서) ----------
STOCK_TYPES = {'보통주', '우선주', '종류주', '전환우선주', '상환전환우선주'}
SUBTOTAL = re.compile(r'^(소\s*계|합\s*계|총\s*계|계|.*소계|.*합계)$')


def is_num_cell(c: str) -> bool:
    t = (c or '').strip()
    return bool(t) and bool(re.fullmatch(r'[-−]|\(?-?[\d,]+(?:\.\d+)?\)?\s*%?', t))


def period_of(s: str) -> Optional[Dict]:
    """'36개월' · '상장일로부터 3년' · '2년6개월' · '15일' → {'n', 'u'} (add_period 단위), '-'·없음 → None"""
    t = re.sub(r'\s', '', s or '')
    y, m, d = re.search(r'(\d+)년', t), re.search(r'(\d+)개월', t), re.search(r'(\d+)일', t)
    if re.search(r'20\d\d년', t):
        return None
    if y and m:
        return {'n': int(y.group(1)) * 12 + int(m.group(1)), 'u': '개월'}
    if y:
        return {'n': int(y.group(1)), 'u': '년'}
    if m:
        return {'n': int(m.group(1)), 'u': '개월'}
    if d:
        return {'n': int(d.group(1)), 'u': '일'}
    return None


def months(p: Optional[Dict]) -> float:
    if not p:
        return 0.0
    return p['n'] * {'년': 12, '개월': 1, '일': 1 / 30}[p['u']]


def sub_kind(lead) -> Optional[str]:
    """줄 머리 칸들이 소계, 합계 줄이면 'sub', 'total'. '소 계(9인)', '소계 (22인)', '최대주주등 소계', '공모 후 합계' 모두 잡는다
    (2026-12-13 전에는 '소 계(9인)' 를 주주로 읽어 엠비디 주주 합이 상장 주식수를 넘었다)"""
    t = re.sub(r'\s', '', ' '.join(lead))
    if re.search(r'합계|총계', t):
        return 'total'
    if re.search(r'소계', t) or any(re.fullmatch(r'계(\(\d+[인명]\))?', re.sub(r'\s', '', c)) for c in lead):
        return 'sub'
    return None


def is_share_cell(c: str) -> bool:
    """주식수로 보이는 칸: % 가 없고 소수점이 없는 100 넘는 수"""
    t = (c or '').strip()
    return '%' not in t and '.' not in t and (num(t) or 0) > 100


DASH = ('-', '−')


def _misaligned(nums) -> int:
    """[주식수, 지분율] 짝에서 홀수 자리(지분율 자리)에 주식수가 온 칸 수"""
    return sum(1 for i, c in enumerate(nums[:8]) if i % 2 == 1 and is_share_cell(c))


def _sum_ok(sum_post, total) -> Optional[bool]:
    """읽은 주주 줄의 공모 후 보유 합 = 표 '합계' 줄인지. True 맞음, False 안 맞음, None 대조 못 함(합계 줄이 없거나 그 줄을 믿기 어려움).
    합이 정확히 맞으면 우연일 수 없으니 그대로 True. 안 맞을 때는 합계 줄이 제대로 읽힌 경우(매각제한 + 유통가능 = 보유)만 False"""
    if not total or not total.get('post') or total['post'] < 100:
        return None
    if abs(sum_post - total['post']) <= max(2, total['post'] * 0.0005):
        return True
    return False if _total_ok(total) else None


def _split_cols(head_row) -> Optional[Dict]:
    """머리 줄이 한 줄이고 [공모 전 주식수, 지분율, 공모 후 주식수, 지분율, 매각제한 주식수, 지분율, 기간, 사유, 유통가능 주식수, 지분율] 처럼
    매각제한과 유통가능 사이에 글자 칸이 낀 표의 칸 자리. 그런 표가 아니면 None"""
    hs = [re.sub(r'\s', '', c) for c in head_row]
    def find(pat):
        return next((i for i, c in enumerate(hs) if re.search(pat, c)), None)
    pre, post = find(r'공모전.*주식수'), find(r'공모후.*주식수')
    rst, free = find(r'(?:매각제한|의무보유|보호예수).*(?:주식수|물량|수량)$'), find(r'유통가능.*(?:주식수|물량|수량)$')
    if None in (pre, post, rst, free) or not (pre < post < rst < free) or free - rst <= 2:
        return None
    return {'pre': pre, 'post': post, 'rst': rst, 'free': free}


PUBLIC_ROW = re.compile(r'공모주주|공모주식|신주모집|구주매출|일반공모')


def holders(tbs) -> Optional[Dict]:
    """신고서 '주주별 공모 전후 보유·매각제한물량·매각제한기간' 표(마지막 = 정정 후) → 주주마다 보유와 풀리는 순서.
    한 주주가 여러 기간으로 나눠 묶으면 아래 줄에 [주식수, 지분율, 기간] 만 이어진다(엘리스파트너스 2개월 456,593 + 3개월 456,592).
    매각제한, 유통가능 열 순서는 회사마다 달라 머리 줄에서 읽는다.
    total = 표의 '합계' 줄(공모 전, 공모 후 보유, 매각제한, 유통가능), sum_ok = 읽은 줄의 공모 후 보유 합이 그 합계와 같은지"""
    hit = None
    for rows in tbs:
        if len(rows) < 5:
            continue
        head = ' '.join(' '.join(r) for r in rows[:3])
        if re.search(r'주주명|성\s*명|명\s*칭|회사명', head) and re.search(r'매각\s*제한|의무\s*보유|보호\s*예수', head) \
                and re.search(r'공모\s*(?:전|후)', head) and (not hit or len(rows) >= len(hit)):
            hit = rows                              # 가장 긴 표(같으면 뒤 = 정정 후) — 공동목적보유확약 같은 짧은 표는 건너뛴다
    if not hit:
        return None
    head = ' '.join(' '.join(r) for r in hit[:3])
    hs = re.sub(r'\s', '', head)
    m_r = re.search(r'(?:매각제한|의무보유|보호예수)(?:물량|주식|수량)', hs) or re.search(r'의무보유|매각제한', hs)
    i_r, i_f = (m_r.start() if m_r else -1), hs.find('유통가능')
    restricted_first = i_f < 0 or (0 <= i_r < i_f)
    split = _split_cols(hit[0])                      # 매각제한과 유통가능 사이에 기간, 사유 칸이 낀 한 줄짜리 머리(범한메카텍)
    if split:
        restricted_first = True
    k = next((j for j, c in enumerate(hit[0]) if re.search(r'공모|소유|보유', c)), 2)
    # 첫 칸이 '주주명' 인 표에는 구분 칸이 없다. 전에는 그런 표에서 주주 이름이 구분으로, 관계가 이름으로 밀렸다(범한메카텍, 덕양에너젠)
    has_group = not re.search(r'주주|성명|명칭|회사명', re.sub(r'\s', '', hit[0][0]))
    out, group, cur, total = [], None, None, None
    pend, g0, subs = [], 0, []          # 소계 줄에서 가릴 보류 줄, 지금 묶음이 시작한 자리, 묶음별 소계 대조
    for r in hit[1:]:
        cells = [c for c in r if c is not None]
        if split and len(cells) == len(hit[0]):         # 칸 자리로 읽어 [줄 머리, 공모 전, 공모 후, 매각제한, 유통가능, 기간, 사유] 순서로 다시 놓는다
            a, b_, c_, d = split['pre'], split['post'], split['rst'], split['free']
            mid = [x for i, x in enumerate(cells) if c_ + 2 <= i < d]
            cells = cells[:a] + cells[a:a + 2] + cells[b_:b_ + 2] + cells[c_:c_ + 2] + cells[d:d + 2] + mid + cells[d + 2:]
        # 숫자 자리를 빈칸으로 둔 줄(씨아이에스케미칼 공모주주: '신주모집 | (빈칸) | (빈칸) | 4,000,000 | 12.94%')은 빈칸을 '-' 로 본다.
        # 줄 머리 글 뒤에 있고, 다음에 오는 글자가 숫자 칸인 빈칸만
        for i, c in enumerate(cells):
            if c.strip() == '' and any(x.strip() for x in cells[:i]):
                nxt = next((x for x in cells[i + 1:] if x.strip()), None)
                if nxt is not None and is_num_cell(nxt):
                    cells[i] = '-'
        lead = []
        j = 0
        # 줄 머리 = 숫자 칸이 이어지기 전까지. 관계 칸 '-' 뒤에 '보통주' 같은 글자 칸이 오면 아직 줄 머리다(엠비디 공모주주 줄)
        while j < len(cells) and (not is_num_cell(cells[j]) or (cells[j].strip() in DASH and j + 1 < len(cells) and not is_num_cell(cells[j + 1]))):
            lead.append(cells[j].strip())
            j += 1
        nums = []
        while j < len(cells) and is_num_cell(cells[j]):
            nums.append(cells[j])
            j += 1
        # 숫자 칸은 [주식수, 지분율] 짝이라 주식수는 짝수 자리에만 온다. 관계 칸이 '-' 인 줄은 그 '-' 가 숫자 칸으로 섞여 한 칸씩 밀린다
        # ('기타 65인 | - | 1,466,182 | 11.96%' 는 지분율 11.96 이 주식수로 읽혔고, '신주모집 | - | - | - | 1,000,000' 은 공모 후가 0 이 됐다 - 엠비디, 다비오)
        if lead and nums and nums[0].strip() in DASH and _misaligned(nums) and not _misaligned(nums[1:]):
            nums = nums[1:]
        tail = cells[j:]
        per = next((period_of(c) for c in tail if period_of(c)), None)
        lead = [c for c in lead if c and c not in STOCK_TYPES]
        if not lead:                                   # 주주 이름 칸이 위 줄과 합쳐진 이어지는 줄
            if cur is not None and nums:
                while nums and nums[-1].strip() in DASH:       # 끝의 '-' 는 기간, 사유 칸이다(다비오 '- | - | 172,550 | 2.05% | - | -')
                    nums = nums[:-1]
                if not nums:
                    continue
                sh = num(nums[0]) or 0
                v = [num(c) or 0 for c in nums] + [0] * 8
                full = len(nums) >= 6
                pick = lambda a_, b_: (a_, b_) if restricted_first else (b_, a_)       # noqa: E731
                if full and per and not sh and v[2] > 0:
                    # 공모 전 0, 공모 후만 있는 줄 = 같은 주주의 추가 보유(인터엑스 상장주선인 추가 의무인수 24,000주, 6개월).
                    # 전에는 아래 '같은 주식 다른 기간' 줄로 읽혀 앞 72,000주의 기간만 6개월로 바뀌고 24,000주가 빠졌다
                    rst, free = pick(v[4], v[6])
                    cur['post'] += v[2]
                    if rst > 0:
                        cur['tr'].append({'sh': rst, **(per or {'n': 0, 'u': '개월'})})
                    cur['free'] += free if rst else v[2]
                elif full and per and cur['tr'] and abs(sh - cur['pre']) <= 1:
                    # 같은 주식이 다른 기간으로 한 번 더 묶인 줄(빅웨이브: 1년 + 3년) — 긴 쪽이 풀리는 날.
                    # 주식수가 우연히 같은 다른 보유분일 수도 있어(인텔리빅스 160,850주 두 줄) 소계 줄에서 가린다(pend)
                    was = dict(cur['tr'][-1])
                    if months(per) > months(cur['tr'][-1]):
                        cur['tr'][-1].update(per)
                    pend.append({'h': cur, 'kind': 'dup', 'pre': v[0], 'post': v[2], 'rf': pick(v[4], v[6]), 'per': per, 'was': was})
                elif len(nums) == 6 and not cur['pre'] and sh:
                    # 공모 전 칸까지 위 줄과 합쳐진 줄: [공모 후, 지분율, 매각제한, 지분율, 유통가능, 지분율] (딜리셔스 의무인수 22,000주)
                    rst, free = pick(v[2], v[4])
                    cur['post'] += sh
                    if rst > 0:
                        cur['tr'].append({'sh': rst, **(per or {'n': 0, 'u': '개월'})})
                    cur['free'] += free
                elif full and sh:
                    # 같은 주주의 다른 보유분이 줄 전체로 이어진 것(인텔리빅스 160,850주, 삼진식품) — 보유도 같이 더한다
                    rst, free = pick(v[4], v[6])
                    cur['pre'] += v[0]
                    cur['post'] += v[2]
                    if rst > 0:
                        cur['tr'].append({'sh': rst, **(per or {'n': 0, 'u': '개월'})})
                    cur['free'] += free
                elif per and sh > 0:                    # 짧은 줄 [주식수, 지분율, 기간]: 매각제한을 기간별로 나눈 것
                    cur['tr'].append({'sh': sh, **per})
                    pend.append({'h': cur, 'kind': 'short', 'post': sh})      # 보유까지 따로인 줄일 수도 있다(레메디 추가 의무인수 36,000주)
                elif sh > 0 and len(nums) >= 4 and abs(v[2] - sh) <= 1:
                    # 기간 칸이 '-' 인 짧은 줄 [공모 후, 지분율, 매각제한, 지분율] (스카이랩스 추가 의무인수 20,000주): 소계가 맞을 때만 더한다
                    pend.append({'h': cur, 'kind': 'noper', 'post': sh})
            continue
        sk = sub_kind(lead)
        if len(nums) < 6 or sk:
            if sk and len(nums) >= 6:
                # 소계 대조: 묶음의 공모 후 보유 합이 소계보다 모자라고, 보류한 줄을 더하면 맞을 때만 그 줄을 따로 가진 주식으로 친다
                sub_post = (num(nums[2]) or 0) if sk == 'sub' else None
                same = [h for h in out[g0:] if h['g'] == group] or out[g0:]      # 소계 없는 묶음(공모주주 한 줄)이 앞에 끼면 뺀다
                gsum = sum(h['post'] for h in same)
                mine = [p_ for p_ in pend if any(p_['h'] is h for h in same)]
                if sub_post and mine and abs(gsum - sub_post) > 1 and abs(gsum + sum(p_['post'] for p_ in mine) - sub_post) <= 1:
                    for p_ in mine:
                        h = p_['h']
                        h['post'] += p_['post']
                        if p_['kind'] == 'noper':
                            h['tr'].append({'sh': p_['post'], 'n': 0, 'u': '개월'})      # 기간을 못 읽은 매각제한(다른 줄과 같은 표기)
                        if p_['kind'] == 'dup':
                            h['pre'] += p_['pre']
                            h['tr'][-1].update(p_['was'])
                            if p_['rf'][0] > 0:
                                h['tr'].append({'sh': p_['rf'][0], **p_['per']})
                            h['free'] += p_['rf'][1]
                    gsum = sub_post
                if sk == 'sub' and sub_post:
                    subs.append({'g': group, 'sum': gsum, 'sub': sub_post, 'ok': abs(gsum - sub_post) <= 1})
                pend, g0 = [], len(out)
            if sk == 'total':
                while nums and nums[0].strip() in DASH:      # 합계 줄의 공모 전 보유는 비지 않는다 → 앞의 '-' 는 관계, 주식 종류 칸
                    nums = nums[1:]
                solid = [c for c in nums if c.strip() not in DASH]
                if len(solid) >= 8:                          # 숫자 여덟 칸이 다 있으면 사이의 '-' 는 기간, 사유 칸이다(범한메카텍)
                    nums = solid
            if sk == 'total' and len(nums) >= 6:
                v = [num(c) or 0 for c in nums] + [0] * 8
                a_, b_ = v[4], v[6]
                rst, free = (a_, b_) if restricted_first else (b_, a_)
                total = {'pre': v[0], 'post': v[2], 'rst': rst, 'free': free}       # 마지막 합계 줄 = 표 전체
            if has_group and len(lead) >= k - 1 and not sk and len(nums) < 6:
                group = lead[0]
            cur = None
            continue
        if has_group and len(lead) >= k - (1 if any(c in STOCK_TYPES for c in r) else 0) and len(lead) >= 2:
            group, lead = lead[0], lead[1:]
        name, rel = lead[0], (lead[1] if len(lead) > 1 else '')
        if rel in DASH:
            rel = ''
        v = [num(c) or 0 for c in nums]
        while len(v) < 8:
            v.append(0)
        pre, post = v[0], v[2]
        a, b = v[4], v[6]
        rst, free = (a, b) if restricted_first else (b, a)
        pub = bool(PUBLIC_ROW.search(name) or (PUBLIC_ROW.fullmatch(re.sub(r'\s', '', group or '')) and not pre))
        cur = {'g': group, 'n': name, 'rel': rel, 'pre': pre, 'post': post, 'free': free, 'tr': [], 'pub': pub}
        if rst > 0:
            cur['tr'].append({'sh': rst, **(per or {'n': 0, 'u': '개월'})})
        out.append(cur)
    if not out:
        return None
    for h in out:
        locked = sum(t['sh'] for t in h['tr'])
        if not h['free'] and h['post'] - locked > max(2, h['post'] * 0.01):
            h['free'], h['free_implied'] = h['post'] - locked, True      # 유통가능 칸이 '-' 인 표(다비오) — 보유 − 매각제한
        h['ok'] = abs(h['free'] + locked - h['post']) <= max(2, h['post'] * 0.01)
    sum_post = sum(h['post'] for h in out)
    return {'rows': out, 'restricted_first': restricted_first, 'ok': sum(h['ok'] for h in out),
            'total': total, 'sum_post': sum_post, 'pub_post': sum(h['post'] for h in out if h['pub']),
            'subs_bad': [x for x in subs if not x['ok']] or None,        # 소계와 안 맞는 묶음(어느 묶음의 줄을 잘못 읽었는지)
            'sum_ok': _sum_ok(sum_post, total)}


# ---------- 증자 내역 → 라운드별 발행가(무상증자·분할 반영) ----------
def issues(tbs) -> Optional[List[Dict]]:
    """'발행일자 · 발행형태 · 주식종류 · 발행수량 · 주당발행가액 · 발행 후 총 주식수 · 주요 투자자' 표 → 라운드마다
    {d, kind, qty, price, total, who, adj}. adj = 그 뒤 무상증자·액면분할을 반영한 지금 주식 기준 가격(발행 후 총 주식수 비율)"""
    hit = None
    for rows in tbs:
        h0 = ' '.join(rows[0]) if rows else ''
        if re.search(r'발행\s*일자|일\s*자', h0) and re.search(r'발행\s*가', h0) and len(rows) >= 3:
            hit = rows
    if not hit:
        return None
    inv_col = next((j for j, c in enumerate(hit[0]) if re.search(r'투자자|배정\s*대상|인수인|행사자', c)), None)
    out = []
    for r in hit[1:]:
        d = next((c for c in r if re.fullmatch(r'\s*\d{4}[.-]\s*\d{1,2}[.-]\s*\d{1,2}\.?\s*', c or '')), None)
        if not d:
            continue
        dd = re.sub(r'\s', '', d).replace('.', '-').rstrip('-')
        y, mo, da = dd.split('-')[:3]
        kind = next((c for c in r if re.search(r'증자|전환|분할|무상|행사|합병|설립|병합', c or '')), '')
        nums = [None if re.fullmatch(r'\s*[-−]\s*', c) else num(c) for c in r if is_num_cell(c)]   # '-' 는 빈칸으로 자리 유지
        qty = nums[0] if nums else None
        price = nums[1] if len(nums) > 1 and not re.search(r'무상|분할|병합|전환', kind) else None
        total = next((x for x in reversed(nums) if x is not None), None) if len(nums) >= 3 else None
        who = ''
        if inv_col is not None:
            tail = [c for c in r[-2:] if c and not is_num_cell(c)]
            who = tail[-1] if tail else ''
        out.append({'d': f'{y}-{int(mo):02d}-{int(da):02d}', 'kind': kind, 'qty': qty, 'price': price, 'total': total, 'who': who})
    if not out:
        return None
    # 뒤에 온 무상증자·분할만큼 나눈다: 배수 = 그 줄 발행 후 총 주식수 ÷ 앞 줄 발행 후 총 주식수
    f = 1.0
    for i in range(len(out) - 1, -1, -1):
        out[i]['adj'] = round(out[i]['price'] / f, 1) if out[i]['price'] else None
        if re.search(r'무상|분할', out[i]['kind']) and i > 0 and out[i]['total'] and out[i - 1]['total']:
            f *= out[i]['total'] / out[i - 1]['total']
    return out


def read(xml_text: str) -> Dict:
    """1단계 항목(공모가 식, 수요예측, 유통 비율) + 2단계 항목(유사기업, 추정 현가, 추정 손익, 유통 사다리) + 3단계(최대주주 등 지분)
    float = 상장일 유통 가능 비율(표 먼저, float_info 에 주식수, 출처, 문장과 어긋남), list_sh = 상장 예정 주식수(시총 계산용)"""
    tbs = tables(xml_text)
    calc = est_calc(tbs)
    lad, hold = ladder(tbs), holders(tbs)
    fi = float_info(xml_text, lad, hold)
    return {'formula': price_formula(tbs), 'book': bookbuild(tbs, xml_text), 'float': fi['ratio'] if fi else None, 'float_info': fi,
            'list_sh': listing_shares(xml_text, lad, hold), 'offer': offer_terms(tbs),
            'peers': peers(tbs), 'calc': calc, 'est': estimates(tables_ctx(xml_text), calc), 'ladder': lad,
            'major': major_holder(tbs), 'holders': hold, 'issues': issues(tbs)}
