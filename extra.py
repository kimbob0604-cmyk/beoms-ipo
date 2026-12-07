"""S7 IPO 보강 — 테마 매핑 · 락업 뒤 편입 후보 · 외국인 매집 · 매수 클라이맥스 (순수 계산, 네트워크·DB 없음)

입력은 build_extra.py 가 읽어 넘긴다: ipo.json 의 listed·pipeline, 신고서 사업 글, ipo.db flow(외국인 순매수), 범스보드 hp(시총·거래대금).
점수를 합쳐 순위를 매기지 않는다. 칸마다 규칙은 문장으로, 표본 수(n)와 기간을 같이 보인다. 과거 통계는 참고용.
"""

import re
import statistics
from typing import Dict, List, Optional, Tuple

# ---------- 문턱값 (화면에도 그대로 적는다) ----------
THEME_MIN_HITS = 3          # 신고서 사업 글에서 한 테마의 키워드가 이만큼 나오면 엮음(제품 칸에 한 번이라도 나오면 바로 엮음)
THEME_BIZ_CHARS = 12000     # 사업의 개요부터 읽는 글자 수
THEME_MAX = 3               # 회사 하나에 붙이는 테마 수(많이 나온 순)
HEAT_WINDOWS = (20, 60)     # 시총 변화를 보는 거래일
HEAT_MIN_N = 3              # 이 수보다 적으면 표본 부족
HEAT_UP = 0.10              # 20일 중앙값이 +10% 이상이면 '최근 오름'
HEAT_DOWN = -0.10           # −10% 이하이면 '최근 빠짐'
LOCK_REMAIN_MAX = 0.35      # 남은 해제 물량(상장 주식 대비)이 이 이하
LOCK_BIG_STEP = 0.10        # 이미 지난 해제 가운데 한 번에 이 비율 이상 풀린 적이 있음
NEAR_RANK_MULT = 4          # 특례 순위 문턱(코스닥 30·코스피 50)의 이 배수 순위 안이면 '문턱 근처'
FOREIGN_MIN_DAYS = 20       # 수급 자료가 이 거래일 미만이면 매집 판단 안 함
FOREIGN_UP_RATIO = 0.55     # 순매수한 날이 이 비율 이상이면 '꾸준히'
CLIMAX_EARLY_DAYS = 5       # 최고일이 상장 후 이 거래일 안이면 '상장 초반'(수요예측·청약 물량 효과가 섞임)


def med(v) -> Optional[float]:
    v = [x for x in v if x is not None]
    return statistics.median(v) if v else None


# ---------- 1. 테마 매핑 ----------
def strip_tags(xml: str) -> str:
    t = re.sub(r'<[^>]+>', ' ', xml)
    return re.sub(r'\s+', ' ', t)


def biz_text(xml: str, n: int = THEME_BIZ_CHARS) -> str:
    """신고서 원문에서 'II. 사업의 내용 > 1. 사업의 개요 > 가. 개요' 뒤 n 글자.
    목차·요약에도 같은 말이 나오므로 '사업의 개요 가. 개요' 가 붙은 마지막 곳을 쓰고, 없으면 마지막 '사업의 개요'"""
    t = strip_tags(xml)
    hits = [m.start() for m in re.finditer(r'사업의 개요\s*가\.\s*개요', t)]
    if not hits:
        hits = [m.start() for m in re.finditer(r'사업의 개요', t)]
    if not hits:
        return ''
    return t[hits[-1]: hits[-1] + n]


def _count(text: str, kw: str) -> int:
    if re.fullmatch(r'[A-Za-z0-9\-\+\. ]+', kw):          # 영문 키워드는 앞뒤가 영문이 아닐 때만(AI 가 MAIN 안에서 잡히지 않게)
        return len(re.findall(r'(?<![A-Za-z])' + re.escape(kw) + r'(?![A-Za-z])', text))
    return text.count(kw)


def match_themes(prod: str, biz: str, themes: Dict[str, List[str]]) -> List[Dict]:
    """회사 하나가 엮이는 테마. 제품 칸(KIND 주요제품)에 키워드가 있거나 사업 글에 THEME_MIN_HITS 번 이상.
    반환 [{theme, kws:[[키워드, 횟수]], hits, in_prod}] — 많이 나온 순, THEME_MAX 개까지(순서는 근거 정렬일 뿐 점수 합산이 아님)"""
    out = []
    for th, kws in themes.items():
        found, hits, in_prod = [], 0, False
        for kw in kws:
            c = _count(biz or '', kw)
            p = _count(prod or '', kw)
            if p:
                in_prod = True
            if c or p:
                found.append([kw, c + p])
                hits += c + p
        if found and (in_prod or hits >= THEME_MIN_HITS):
            out.append({'theme': th, 'kws': sorted(found, key=lambda z: -z[1])[:4], 'hits': hits, 'in_prod': in_prod})
    out.sort(key=lambda z: (-z['hits'], z['theme']))
    return out[:THEME_MAX]


def mc_change(series: List[Tuple[str, Optional[float]]], n: int) -> Optional[float]:
    """series [(날짜, 시총)] 오름차순 → 마지막 값 ÷ n 거래일 전 값 − 1. 모자라면 None"""
    s = [x for x in series if x[1]]
    if len(s) <= n:
        return None
    return s[-1][1] / s[-1 - n][1] - 1


def heat_label(m20: Optional[float], n20: int) -> str:
    if n20 < HEAT_MIN_N or m20 is None:
        return '표본 부족'
    if m20 >= HEAT_UP:
        return '최근 오름'
    if m20 <= HEAT_DOWN:
        return '최근 빠짐'
    return '보합권'


def theme_heat(members: List[Dict]) -> Dict:
    """members: [{'chg': {20: 값|None, 60: 값|None}}] → 기간마다 n·중앙값"""
    out = {}
    for w in HEAT_WINDOWS:
        v = [m['chg'].get(w) for m in members if m['chg'].get(w) is not None]
        out[f'n{w}'] = len(v)
        out[f'med{w}'] = round(med(v), 4) if v else None
    out['label'] = heat_label(out.get('med20'), out.get('n20', 0))
    return out


# ---------- 2. 락업 뒤 편입 후보 ----------
def lock_state(ladder: Optional[List[Dict]], today: str) -> Optional[Dict]:
    """신고서 유통 사다리(누적 pct) → 풀린 비율·남은 비율·지난 가장 큰 해제·다음 해제.
    사다리는 기관 확약 배정 전 기준이라 확약분이 있으면 실제 남은 물량은 이보다 많을 수 있다"""
    if not ladder:
        return None
    rows = sorted((r for r in ladder if r.get('d') and r.get('pct') is not None), key=lambda r: (r['d'], r['pct']))
    if not rows:
        return None
    prev, steps = 0.0, []
    for r in rows:
        add = r['pct'] - prev
        if r.get('n') and add > 0.0005:
            steps.append({'d': r['d'], 'add': round(add, 4), 'cum': round(r['pct'], 4)})
        prev = max(prev, r['pct'])
    past = [r for r in rows if r['d'] <= today]
    cum = max((r['pct'] for r in past), default=0.0)
    cum = min(cum, 1.0)
    passed = [s for s in steps if s['d'] <= today]
    nxt = next((s for s in steps if s['d'] > today), None)
    big = max(passed, key=lambda s: s['add']) if passed else None
    return {'unlocked': round(cum, 4), 'remain': round(max(0.0, 1 - cum), 4), 'passed': len(passed),
            'big': big, 'next': nxt}


def lockup_candidate(ls: Optional[Dict], rank: Optional[int], cut: Optional[int]) -> Dict:
    """두 조건을 따로 판정(합산 점수 없음)"""
    lock_ok = bool(ls and ls['remain'] <= LOCK_REMAIN_MAX and ls['big'] and ls['big']['add'] >= LOCK_BIG_STEP)
    near_ok = bool(rank and cut and rank <= cut * NEAR_RANK_MULT)
    return {'lock_ok': lock_ok, 'near_ok': near_ok, 'ok': lock_ok and near_ok}


def cut_cap(caps_by_market: Dict[str, List[float]], mk: str, rank: int) -> Optional[float]:
    """시장 시총 내림차순 목록에서 rank 번째 시총(억)"""
    v = caps_by_market.get(mk) or []
    return v[rank - 1] if 0 < rank <= len(v) else None


# ---------- 3. 외국인 매집 ----------
def foreign_stats(rows: List[Tuple[str, Optional[float]]], float_mc: Optional[float]) -> Optional[Dict]:
    """rows [(날짜, 외국인 순매수 백만원)] → 누적(억)·유통 시총 대비·순매수한 날 비율.
    값이 없는 날(None)은 세지 않는다. 0 은 '순매수 아님'으로 센다"""
    v = [(d, x) for d, x in rows if x is not None]
    if not v:
        return None
    cum = sum(x for _, x in v) / 100
    up = sum(1 for _, x in v if x > 0)
    last20 = sum(x for _, x in v[-20:]) / 100
    return {'days': len(v), 'from': v[0][0], 'to': v[-1][0], 'cum': round(cum, 1), 'last20': round(last20, 1),
            'up': up, 'up_ratio': round(up / len(v), 4),
            'pct_float': round(cum / float_mc, 4) if float_mc else None}


def foreign_flag(fs: Optional[Dict]) -> str:
    if not fs or fs['days'] < FOREIGN_MIN_DAYS:
        return '기간 짧음'
    if fs['cum'] > 0 and fs['up_ratio'] >= FOREIGN_UP_RATIO:
        return '꾸준한 순매수'
    if fs['cum'] > 0:
        return '순매수 우위(날 비율 낮음)'
    return '순매도 우위'


def rank_by(rows: List[Dict], key: str, out_key: str) -> None:
    """rows 에 key 값 내림차순 순위(1 위부터)를 out_key 로 적는다. 값 없는 줄은 순위 없음"""
    ok = sorted((r for r in rows if r.get(key) is not None), key=lambda r: -r[key])
    for i, r in enumerate(ok):
        r[out_key] = i + 1


# ---------- 4. 매수 클라이맥스 ----------
def climax(series: List[Tuple[str, Optional[float], Optional[float]]]) -> Optional[Dict]:
    """series [(날짜, 시총 억, 거래대금 억)] 상장일부터 오름차순 → 거래대금 최고일과 그 뒤 시총 변화·최근 거래대금 비율"""
    s = [x for x in series if x[2] is not None]
    if len(s) < 2:
        return None
    ip = max(range(len(s)), key=lambda i: s[i][2])
    peak = s[ip]
    last = s[-1]
    rec = [x[2] for x in s[-5:]]
    rec5 = sum(rec) / len(rec)
    mc_now = last[1]
    chg = (mc_now / peak[1] - 1) if mc_now and peak[1] else None
    return {'d': peak[0], 'tv': round(peak[2], 1), 'mc_peak': round(peak[1], 1) if peak[1] else None, 'idx': ip,
            'early': ip < CLIMAX_EARLY_DAYS, 'days_after': len(s) - 1 - ip,
            'mc_now': round(mc_now, 1) if mc_now else None, 'chg': round(chg, 4) if chg is not None else None,
            'rec5': round(rec5, 1), 'rec_pct': round(rec5 / peak[2], 4) if peak[2] else None,
            'last_tv': round(last[2], 1), 'days_n': len(s)}
