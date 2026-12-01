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


def bookbuild(tbs, xml_text: str) -> Optional[Dict]:
    """[발행조건확정] 수요예측 결과: 건수·신청 수량 합계, 확약 비율, 기관 배정 주식수 → 기관 경쟁률"""
    tot = None
    for rows in tbs:
        txt = ' '.join(' '.join(r) for r in rows)
        if '참여건수' in txt and '신청수량' in txt:
            for r in rows:
                if r and r[0].replace(' ', '') in ('합계', '계', '총계') and len(r) > 3:
                    tot = {'n': num(r[1]), 'qty': num(r[3])}
            if tot:
                break
    if not tot:
        return None
    # 확약 기간별 표는 문서에 여러 개(정정 전·후, 국내·전체)다 — 합계 수량이 수요예측 전체 신청 수량에 가장 가까운 표를 쓴다
    commit, best = None, None
    for rows in tbs:
        labs = [r[0].replace(' ', '') for r in rows if r]
        if '미확약' in labs and '합계' in labs:
            q = lambda r: sum(num(c) or 0 for c in r[2::3] if c not in ('-', ''))   # noqa: E731  (건수·수량·신청가격 셋씩 → 수량만)
            unc = q(next(r for r in rows if r[0].replace(' ', '') == '미확약'))
            all_ = q(next(r for r in rows if r[0].replace(' ', '') == '합계'))
            if all_ and tot['qty']:
                gap = abs(all_ / tot['qty'] - 1)
                if best is None or gap < best:
                    best, commit = gap, round(1 - unc / all_, 4)
    full = clean(xml_text)
    m = re.search(r'기관투자자\s*배정\s*주식수\s*[:：]?\s*([\d,]+)\s*주', full)
    inst = num(m.group(1)) if m else None
    return {'n': tot['n'], 'qty': tot['qty'], 'commit': commit, 'inst_shares': inst,
            'inst_ratio': round(tot['qty'] / inst, 1) if inst and tot['qty'] else None}


def float_ratio(xml_text: str) -> Optional[float]:
    full = clean(xml_text)
    m = re.search(r'유통\s*가능\s*(?:물량|주식수?)[^.%]{0,80}?([\d,]{5,})\s*주\s*\(([^)]{0,40}?)([\d\.]+)\s*%', full)
    return float(m.group(3)) / 100 if m else None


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
            for r in rows:
                k = r[0].replace(' ', '')
                if re.fullmatch(r'\d+(일|개월)확약|미확약|합계|계', k) and len(r) >= 3:
                    out.setdefault('lock', {})[k] = num(r[-2]) if r[-2] not in ('-', '') else 0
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


def read(xml_text: str) -> Dict:
    """1단계 항목(공모가 식·수요예측·유통 비율) + 2단계 항목(유사기업·추정 현가·추정 손익·유통 사다리) + 3단계(최대주주 등 지분)"""
    tbs = tables(xml_text)
    calc = est_calc(tbs)
    return {'formula': price_formula(tbs), 'book': bookbuild(tbs, xml_text), 'float': float_ratio(xml_text),
            'peers': peers(tbs), 'calc': calc, 'est': estimates(tables_ctx(xml_text), calc), 'ladder': ladder(tbs),
            'major': major_holder(tbs)}
