"""4단계: 목표 시총 (docs/ipo-plan.md 6절, 2026-12-01 사용자 결정 = 지금 유사기업 PER × 신고서 추정 이익 × 달성률)

같은 식을 화면(public/js/target.js compute)도 갖고 있다 — 칸을 바꾸면 브라우저에서 다시 계산하고, 처음 값이면 서버 값과 대조한다.

  기본(12개월 목표) = m × e × a ÷ (1 + d)^t1      t1 = max(0, 그해 말까지 남은 해 − h)   d = 10%, h = 1년
  엄격(지금 가치)   = m × e × a ÷ (1 + r)^t0 ÷ (1 + dil)   t0 = 그해 말까지 남은 해, r = 신고서 할인율, dil = 잠재 주식 ÷ 상장 주식
    m   = 같은 유사기업(신고서 최종 표)의 지금 PER 평균 — 국내 = 지금 시총 ÷ 최근 4개 분기 순이익(DART), 해외 = 야후 trailingPE.
          적자·100배 넘는 것은 뺀다(PSR 은 50배). 남는 게 없으면 신고서 값
    e   = 추정치 회사: 신고서가 공모가에 쓴 연도의 추정 순이익 / 실적치 회사: 지금 최근 4개 분기 순이익(DART)
    a   = 달성률(2026-12-01 사용자 결정: 과거 기준으로 낮춤): 공모가에 쓴 해의 실적이 나왔고 그해 순이익 추정이 흑자면 그 순이익 달성률
          (같은 숫자를 직접 잰다). 아니면 과거 IPO(2022~)의 '상장 N년 뒤' 매출 달성률 중앙값(사후 통계 stats.hor_table)에
          '이 회사 매출 달성률 ÷ 과거 같은 연차 중앙값'(0.25~2배)을 곱한다(100% 상한).
          실제 ÷ 추정은 연간이 나왔으면 그대로, 올해 중간이면 '누적 ÷ 추정'을 작년 같은 기간 비중으로 나눠 계절을 맞춘다
  시나리오: Bear = 유사기업 PER 하위 25% · 과거 같은 연차 달성률 하위 25% / Bull = 상위 25% · 상위 25% (같은 배수, 100% 상한)
  POR = 시총 ÷ 영업이익 (추정 연도별, 달성률 반영)
EV/EBITDA·PBR 회사는 지금 배수를 다시 재지 않고 주관사 식만 보인다. 바이오 기술특례는 PER 식이 맞지 않아 범스 바이오 rNPV 가 있으면 그것을 쓴다.
"""

import json
import re
import statistics
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional

import fin
import flows

BIO_DATA = Path.home() / "Beom's Bio" / 'public' / 'data'
D_BASE, H_BASE, R_DEFAULT = 0.10, 1.0, 0.20
CAP = {'PER': 100, 'PSR': 50}
ACC = {'PER': 'ni', 'PSR': 'sales'}


# ---------- 같은 식 (target.js compute 와 한 글자씩 맞출 것) ----------
def years_to(y: Optional[int], today: str) -> float:
    if not y:
        return 0.0
    return (date(int(y), 12, 31) - date.fromisoformat(today)).days / 365.25


def compute(inp: Dict) -> Dict:
    m, e, a = inp.get('m'), inp.get('e'), inp.get('a')
    if m is None or e is None or a is None:
        return {'base': None, 'strict': None}
    t = years_to(inp.get('y'), inp['today'])
    core = m * e * a
    base = core / (1 + inp['d']) ** max(0.0, t - inp['h'])
    strict = core / (1 + inp['r']) ** max(0.0, t) / (1 + (inp.get('dil') or 0))
    return {'base': round(base, 1), 'strict': round(strict, 1)}


# ---------- 숫자 ----------
def eok_of(s: str) -> Optional[float]:
    """'16,406 백만원' · '10,401백만원' · '5,363(백만원)' · '35.2억원' · '1,234,567천원' → 억"""
    m = re.search(r'(-?[\d,]+(?:\.\d+)?)\s*\(?\s*(백만원|억원|천원|원)', s or '')
    if not m:
        return None
    v = float(m.group(1).replace(',', ''))
    return v * {'백만원': 0.01, '억원': 1, '천원': 1e-5, '원': 1e-8}[m.group(2)]


def q(v: List[float], p: float) -> Optional[float]:
    v = sorted(x for x in v if x is not None)
    if not v:
        return None
    if len(v) == 1:
        return v[0]
    k = (len(v) - 1) * p
    lo = int(k)
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def r2(v, n=2):
    return None if v is None else round(v, n)


# ---------- 유사기업 지금 배수 ----------
class Ctx:
    """빌드 한 번에 한 번 읽는 것: KRX 이름표·지금 시총·분기 실적·컨센서스·야후"""

    def __init__(self, con, mc_now: Dict[str, float], names: Dict[str, str], codes: List[str], today: str):
        self.today = today
        self.mc = mc_now
        self.names = names
        self.rows = fin.load(con, codes)
        r = con.execute("SELECT data FROM kind_detail WHERE kind='yf' AND key='latest'").fetchone()
        self.yf = json.loads(r['data']) if r else {}
        self.fmap = {flows.peer_key(k): v for k, v in fin.peer_map().items()}
        self.cns = self._cns(codes)

    def _cns(self, codes):
        """다음 해 컨센서스 순이익(범스보드 consensus_annual 최근 날) — 참고용 선행 PER"""
        import dash
        try:
            d = dash.read_db('dashboard.db')
            m = d.execute('SELECT max(as_of) m FROM consensus_annual').fetchone()['m']
            qs = ','.join('?' * len(codes))
            out = {r['code']: r['ni'] for r in d.execute(
                f'SELECT code, ni FROM consensus_annual WHERE as_of=? AND fy=? AND is_estimate=1 AND code IN ({qs})',
                (m, date.fromisoformat(self.today).year + 1, *codes))}
            d.close()
            return out
        except Exception:  # noqa: BLE001
            return {}


def peer_rows(peers: Dict, model: str, ctx: Ctx) -> List[Dict]:
    acc = ACC.get(model)
    out = []
    for n, f in zip(peers.get('names') or [], peers.get('values') or []):
        if f is None or flows.peer_key(n) in flows.PEER_JUNK:
            continue
        row = {'n': re.sub(r'\s*주\s*\d+\)', '', n).strip(), 'f': f, 'now': None, 'src': None}
        c = flows.peer_code(n, ctx.names)
        if c:
            row.update(c=c, src='국내')
            mc = ctx.mc.get(c)
            lt = fin.ltm(ctx.rows.get(c) or {}, acc) if acc else None
            row['mc'] = round(mc, 1) if mc else None
            if lt:
                row['e'], row['el'] = round(lt['v'], 1), lt['label']
            if mc and lt and lt['v'] > 0:
                row['now'] = round(mc / lt['v'], 2)
            elif mc and lt:
                row['ex'] = '적자'
            if model == 'PER' and mc and (ctx.cns.get(c) or 0) > 0:
                row['fwd'] = round(mc / ctx.cns[c], 2)
        else:
            t = ctx.fmap.get(flows.peer_key(n))
            y = ctx.yf.get(t) if t else None
            if t:
                row.update(t=t, src='해외')
            if y and model == 'PER':
                row['now'] = r2(y.get('pe'))
                row['fwd'] = r2(y.get('fpe'))
                if row['now'] is None:
                    row['ex'] = '적자'
            elif not t:
                row['ex'] = '값 없음'
        if row['now'] is not None and row['now'] > CAP.get(model, 100):
            row['ex'] = f'{CAP.get(model, 100)}배 넘음'
        if row['now'] is None and 'ex' not in row:
            row['ex'] = '값 없음'
        out.append(row)
    return out


def mult_stats(rows: List[Dict], applied: Optional[float]) -> Dict:
    v = [r['now'] for r in rows if r['now'] is not None and 'ex' not in r]
    fv = [r['f'] for r in rows if r['f'] is not None]
    out = {'n': len(v), 'n_all': len(rows), 'filing': applied or (r2(statistics.mean(fv)) if fv else None)}
    if v:
        out.update(avg=r2(statistics.mean(v)), med=r2(statistics.median(v)), p25=r2(q(v, 0.25)), p75=r2(q(v, 0.75)))
    return out


# ---------- 추정 vs 실제 · 달성률 ----------
def actual_vs_est(est: Optional[Dict], rows: Dict) -> List[Dict]:
    """신고서 추정 연도마다 실제(연간 또는 올해 누적) — 상장 뒤 분기마다 늘어난다"""
    if not est or not rows:
        return []
    out = []
    ys = est.get('years') or []
    for i, yy in enumerate(ys):
        y, k = yy.get('y'), yy.get('k')
        if not y or k != 'E':
            continue
        ann = fin.annual(rows, y)
        row = {'y': y, 'kind': None, 'acc': {}}
        if ann:
            row['kind'] = '연간'
            for acc in ('sales', 'op', 'ni'):
                ev = (est.get(acc) or [None] * len(ys))[i]
                av = ann.get(acc)
                if ev is None or av is None:
                    continue
                row['acc'][acc] = {'est': ev, 'act': round(av, 1), 'ratio': r2(av / ev, 4) if ev > 0 else None}
        else:
            yt = fin.latest_ytd(rows, y)
            if not yt:
                continue
            _, qn, d = yt
            row['kind'] = f'{qn}분기 누적'
            row['q'] = qn
            ly = fin.annual(rows, y - 1)
            for acc in ('sales', 'op', 'ni'):
                ev = (est.get(acc) or [None] * len(ys))[i]
                if ev is None or acc not in d:
                    continue
                cum, prev = d[acc]
                if cum is None:
                    continue
                lyv = ly.get(acc)
                if lyv is None:          # 작년 연간이 DART 에 없으면 신고서의 작년 실적(A)
                    j = next((jj for jj, z in enumerate(ys) if z.get('y') == y - 1 and z.get('k') == 'A'), None)
                    lyv = (est.get(acc) or [None] * len(ys))[j] if j is not None else None
                share = prev / lyv if prev is not None and lyv and lyv > 0 and prev > 0 else None
                if share is None or not 0.3 <= share <= 1.0:
                    share, s_src = qn / 4, '분기 수'
                else:
                    s_src = '작년 같은 기간'
                prog = cum / ev if ev > 0 else None
                row['acc'][acc] = {'est': ev, 'act': round(cum, 1), 'prog': r2(prog, 4), 'share': r2(share, 4), 's_src': s_src,
                                   'ratio': r2(prog / share, 4) if prog is not None else None}
        if row['acc']:
            out.append(row)
    return out


def sales_rate(avs: List[Dict]) -> Optional[Dict]:
    """가장 최근 비교의 매출 달성률 — 100% 를 넘겨 주지 않는다(초기 해 매출 초과가 먼 해 이익 추정을 올려 주지는 않는다)"""
    for row in reversed(avs):
        s = row['acc'].get('sales') or {}
        if s.get('ratio') is not None:
            out = {'a': round(min(1.0, max(0.0, s['ratio'])), 4), 'raw': s['ratio'], 'basis': 'sales',
                   'src': f"{row['y']} {row['kind']} 매출 달성률{' (100% 상한)' if s['ratio'] > 1 else ''}"}
            ni = row['acc'].get('ni') or {}
            if (ni.get('est') or 0) > 0 and ni.get('ratio') is not None and ni['ratio'] < s['ratio'] - 0.3:
                out['warn'] = (f"{row['y']} 순이익은 추정 {ni['est']:,.0f}억인데 {row['kind']} {ni['act']:,.0f}억 — "
                               f"매출 달성률보다 크게 못 미친다(마진 미달). 먼 해 이익도 덜 나올 수 있어 달성률 칸을 낮춰 볼 것")
            return out
    return None


def own_rate(avs: List[Dict], y: Optional[int]) -> Optional[Dict]:
    """달성률 하나.
    - 공모가에 쓴 연도의 실적이 (일부라도) 나왔고 그해 순이익 추정이 흑자면 → 순이익 달성률(0~150%) — 같은 숫자를 직접 잰다
      (페스카로 2026: 매출 97% · 순이익 18% → 매출로 재면 크게 틀린다)
    - 아니면(먼 해 추정) → 매출 달성률(100% 상한). 같은 해 순이익이 크게 못 미치면 경고만 단다"""
    for row in reversed(avs):
        if row['y'] != y:
            continue
        ni = row['acc'].get('ni') or {}
        if (ni.get('est') or 0) > 0 and ni.get('ratio') is not None:
            return {'a': round(min(1.5, max(0.0, ni['ratio'])), 4), 'raw': ni['ratio'], 'basis': 'ni',
                    'src': f"{row['y']} {row['kind']} 순이익 달성률(공모가에 쓴 해)"}
    return sales_rate(avs)


# ---------- 바이오 (범스 바이오 rNPV) ----------
def bio_ref(code: str) -> Optional[Dict]:
    f = BIO_DATA / 'c' / f'{code}.json'
    if f.exists():
        try:
            d = json.loads(f.read_text(encoding='utf-8'))
            res = d.get('result') or {}
            return {'model': True, **{k: r2((res.get(k) or {}).get('target_eok'), 1) for k in ('bear', 'base', 'bull')},
                    'asof': (d.get('mkt') or {}).get('asof')}
        except Exception:  # noqa: BLE001
            return None
    w = BIO_DATA / 'watch.json'
    if w.exists():
        try:
            if any(c.get('ticker') == code for c in json.loads(w.read_text(encoding='utf-8')).get('companies') or []):
                return {'model': False}
        except Exception:  # noqa: BLE001
            return None
    return None


# ---------- 회사 하나 ----------
def first_pass(x: Dict, ctx: Ctx, mc: Optional[float], listed_sh: Optional[float]) -> Optional[Dict]:
    """달성률 표본 중앙값을 모르는 상태의 계산 — 두 번째 단계(finish)에서 빈 달성률을 채운다"""
    fm, doc = x.get('fm') or {}, x.get('doc') or {}
    model = fm.get('model')
    if not model:
        return None
    mm = re.match(r'\s*(EV/EBITDA|PER|PSR|PBR)', model)            # 'PER(주가수익비율)' → PER
    model = mm.group(1) if mm else model
    basis = fm.get('basis') or ''
    est_kind = '추정' if '추정' in basis else '실적'
    peers = doc.get('peers') or {}
    tg = {'model': model, 'kind': est_kind, 'mc': mc, 'note': []}
    fair = x.get('fair_mc') or fm.get('fair_mc')
    tg['uw'] = {'fair': fair}
    code = x.get('c')
    rows = ctx.rows.get(code) or {} if code else {}
    est = doc.get('est')
    tg['avs'] = actual_vs_est(est, rows)
    if x.get('sec') == '바이오·신약' and code:
        tg['bio'] = bio_ref(code)
    if model not in ACC:
        tg['note'].append(f'{model} 회사 — 지금 배수 다시 재기는 PER·PSR 만. 주관사 식만 보인다')
        tg['por'] = por_rows(est, mc, 1.0, None, rows)
        return tg
    acc = ACC[model]
    tg['acc'] = acc
    tg['peers'] = peer_rows(peers, model, ctx)
    tg['ms'] = ms = mult_stats(tg['peers'], peers.get('applied') or peers.get('formula_mult'))
    m = ms.get('avg')
    m_src = f"유사기업 {ms['n']}/{ms['n_all']}곳 지금 {model} 평균"
    if m is None:
        m = ms.get('filing')
        m_src = f'지금 값이 없어 신고서 {model}'
        if m is None:
            tg['note'].append('유사기업 표를 못 읽었다')
    tg['uw']['m_f'] = ms.get('filing')
    if fair and m and ms.get('filing'):
        tg['uw']['swap'] = round(fair * m / ms['filing'], 1)          # 주관사 식에서 배수만 지금 값으로
    calc = doc.get('calc') or {}
    y = e = None
    if est_kind == '추정':
        y = calc.get('year')
        ys = (est or {}).get('years') or []
        vals = (est or {}).get(acc) or []
        if not y:
            cand = [(z['y'], v) for z, v in zip(ys, vals) if z.get('k') == 'E' and v and v > 0]
            y = cand[-1][0] if cand else None
        e = next((v for z, v in zip(ys, vals) if z.get('y') == y and z.get('k') == 'E'), None)
        e_src = f'{y}E {"순이익" if acc == "ni" else "매출"}(신고서 추정)'
        if e is None and acc == 'ni':
            e = eok_of(calc.get('raw'))
            e_src = f"{y}E 순이익(신고서 공모가 식)"
        own = own_rate(tg['avs'], y)
        tg['own'] = own                       # 두 번째 단계(finish)에서 과거 연차별 달성률과 합친다
        if own and own.get('warn'):
            tg['note'].append(own['warn'])
        a = own['a'] if own and own['basis'] == 'ni' else None     # 공모가에 쓴 해를 직접 잰 것만 그대로
        if own and own['basis'] == 'ni':
            tg['a_src'], tg['a_raw'] = own['src'], own['raw']
            if own['a'] <= 0:
                tg['na'] = f"{own['src']} {own['raw'] * 100:.0f}% — 약속한 이익이 안 나와 PER 목표가 0"

    else:
        it = (fm.get('items') or [{}])[0]
        anc = fin.anchor_of(f"{it.get('name', '')} {basis}", eok_of(it.get('value')))
        lt = fin.ltm(rows, acc, anchor=anc)
        if lt and lt.get('via') != 'filing':
            e = lt['v']
            e_src = f"{lt['label']} {'순이익' if acc == 'ni' else '매출'}" + (' (신고서 LTM + 그 뒤 분기, DART)' if lt.get('via') == 'anchor' else ' (DART)')
        else:
            e, e_src = eok_of(it.get('value')), f"신고서 {it.get('name', '')}"
        a, tg['a_src'] = 1.0, '실적 기준이라 달성률 없음'
    if e is not None and e <= 0:
        tg['note'].append(f'{e_src}이 0 이하 — 배수 식으로 목표 시총을 못 낸다')
    r = calc.get('rate') if est_kind == '추정' else 0.0
    if est_kind == '추정' and r is None:
        r = R_DEFAULT
        tg['note'].append(f'신고서 할인율을 못 읽어 엄격 할인율은 {R_DEFAULT:.0%}')
    opt = (doc.get('opt') or {}).get('sh')
    dil = round(opt / listed_sh, 4) if opt and listed_sh else 0.0
    tg['inp'] = {'m': m, 'e': r2(e, 1), 'a': a, 'y': y, 'd': D_BASE, 'h': H_BASE, 'r': r, 'dil': dil, 'today': ctx.today}
    tg['m_src'], tg['e_src'] = m_src, e_src
    return tg


def hist_at(hor: Optional[Dict], off: int) -> Optional[Dict]:
    """과거 IPO 연차별 매출 달성률(stats.hor_table)에서 off 해 뒤 칸 — 마지막 칸은 그 뒤 연차를 다 맡는다"""
    if not hor or not hor.get('by'):
        return None
    off = max(0, off)
    pick = None
    for b in hor['by']:
        if b['off'] <= off:
            pick = b
    return pick


def finish(tg: Dict, hor: Optional[Dict], ld_year: int, est: Optional[Dict], rows: Dict):
    """달성률 기본값(2026-12-01 사용자 결정: 과거 기준으로 낮춤)
    - 공모가에 쓴 해 실적을 직접 잰 회사(순이익): 그 값
    - 그 밖: 과거 IPO 의 '상장 N년 뒤' 매출 달성률 중앙값(N = 공모가에 쓴 해 − 상장 연도).
      자기 매출 실적이 있으면 '과거 같은 연차 중앙값 대비 몇 배'를 곱한다(0.25~2배로 묶고 100% 상한)
    - Bear·Bull 달성률 = 같은 연차 하위·상위 25% (× 같은 배수)"""
    if not tg or 'inp' not in tg:
        return tg
    inp = tg['inp']
    tg['a_lo'] = tg['a_hi'] = None
    if tg['kind'] == '추정':
        y = inp.get('y') or ld_year
        h = hist_at(hor, y - ld_year)
        own = tg.get('own')
        if h:
            tg['hist'] = {'label': h['label'], 'med': h['med'], 'p25': h['p25'], 'p75': h['p75'], 'n': h['n'], 'ni_med': h.get('ni_med'), 'n_ni': h.get('n_ni')}
        rel, rel_src = 1.0, ''
        if own and own['basis'] == 'sales' and h:
            mo = int(re.match(r'(\d{4})', own['src']).group(1)) if re.match(r'(\d{4})', own['src'] or '') else None
            hm = hist_at(hor, (mo or ld_year) - ld_year)
            if hm and hm.get('med'):
                rel = min(2.0, max(0.25, own['raw'] / hm['med']))
                rel_src = f" × (이 회사 {own['src'].replace(' 매출 달성률', '').replace(' (100% 상한)', '')} 매출 {own['raw'] * 100:.0f}% ÷ 과거 {hm['label']} {hm['med'] * 100:.0f}% = {rel:.2f}배)"
        tg['a_rel'] = round(rel, 4)
        if inp['a'] is None:                       # 직접 잰 순이익이 없으면 과거 기준
            if h and h.get('med') is not None:
                inp['a'] = round(min(1.0, h['med'] * rel), 4)
                tg['a_src'] = f"과거 IPO {h['label']} 매출 달성률 중앙 {h['med'] * 100:.0f}%({h['n']}곳){rel_src}"
                tg['a_sample'] = not rel_src
            else:
                inp['a'] = 1.0
                tg['a_src'] = '과거 표본 없음 — 100%'
        if h:
            tg['a_lo'] = round(min(inp['a'], (h.get('p25') or h['med']) * rel), 4)
            tg['a_hi'] = round(min(1.0, max(inp['a'], (h.get('p75') or h['med']) * rel)), 4)
    if inp['e'] is not None and inp['e'] <= 0:
        inp['e'] = None
    res = compute(inp)
    tg.update(res)
    mc = tg.get('mc')
    tg['up'] = r2(res['base'] / mc - 1, 4) if res['base'] and mc else None
    one = compute({**inp, 'a': 1.0})['base']                 # 달성률 100% 일 때
    tg['a_imp'] = r2(mc / one, 4) if mc and one and one > 0 and tg['kind'] == '추정' else None   # 지금 시총이 믿는 달성률
    ms = tg.get('ms') or {}
    sc = {}
    for k, m, a in (('bear', ms.get('p25'), tg['a_lo'] if tg['a_lo'] is not None else inp['a']),
                    ('base', inp['m'], inp['a']),
                    ('bull', ms.get('p75'), tg['a_hi'] if tg['a_hi'] is not None else inp['a'])):
        if m is None:
            m = inp['m']
        v = compute({**inp, 'm': m, 'a': a})['base']
        sc[k] = {'m': m, 'a': a, 'cap': v, 'up': r2(v / mc - 1, 4) if v and mc else None}
    tg['scen'] = sc
    tg['por'] = por_rows(est, mc, inp['a'], res['base'], rows)
    tg.pop('own', None)
    return tg


def por_rows(est, mc, a, tgt, rows) -> List[Dict]:
    """POR = 시총 ÷ 영업이익 — 신고서 추정 연도별(달성률 반영) + 지금 최근 4개 분기"""
    out = []
    if est and est.get('op'):
        for z, op in zip(est.get('years') or [], est['op']):
            if z.get('k') != 'E' or op is None:
                continue
            opa = op * a
            out.append({'y': z['y'], 'k': 'E', 'op': op, 'opa': round(opa, 1),
                        'now': r2(mc / opa, 1) if mc and opa > 0 else None, 'tgt': r2(tgt / opa, 1) if tgt and opa > 0 else None})
    lt = fin.ltm(rows, 'op') if rows else None
    if lt:
        out.append({'y': lt['label'], 'k': 'LTM', 'op': round(lt['v'], 1), 'opa': round(lt['v'], 1),
                    'now': r2(mc / lt['v'], 1) if mc and lt['v'] > 0 else None, 'tgt': r2(tgt / lt['v'], 1) if tgt and lt['v'] > 0 else None})
    return out


def headline_por(tg: Dict, year: int) -> Optional[Dict]:
    """표에 쓸 POR 하나 — 내년 추정(달성률 반영), 없으면 LTM"""
    ps = (tg or {}).get('por') or []
    p = next((z for z in ps if z['k'] == 'E' and z['y'] == year), None) or next((z for z in ps if z['k'] == 'LTM'), None)
    return {'y': p['y'], 'v': p['now'], 'op': p['opa']} if p else None          # 영업이익이 0 이하면 v 없음 → 화면에 '적자'


def build_all(listed: List[Dict], pipeline: List[Dict], ctx: Ctx, today: str, hor: Optional[Dict] = None) -> Dict:
    """listed·pipeline 행에 'tg' 를 붙이고 요약을 돌려준다. hor = 사후 통계의 연차별 과거 달성률(stats.hor_table)"""
    year1 = date.fromisoformat(today).year + 1
    items = []
    for x in listed:
        items.append((x, first_pass(x, ctx, x.get('mc'), x.get('sh'))))
    for x in pipeline:
        if x.get('stage') == '철회':
            continue
        mc = x.get('mc_fixed') or (x.get('mc_band') or [None, None])[1]
        items.append((x, first_pass(x, ctx, mc, x.get('sh'))))
    ty = date.fromisoformat(today).year
    for x, tg in items:
        est = (x.get('doc') or {}).get('est')
        rows = ctx.rows.get(x.get('c')) or {} if x.get('c') else {}
        ld_year = int((x.get('ld') or '')[:4]) if (x.get('ld') or '')[:4].isdigit() else ty
        x['tg'] = finish(tg, hor, ld_year, est, rows) if tg else None
        if x['tg']:
            x['tg']['por1'] = headline_por(x['tg'], year1)
    done = [x['tg'] for x in listed if x.get('tg') and x['tg'].get('base')]
    aa = [x['tg']['inp']['a'] for x in listed if x.get('tg') and x['tg'].get('inp') and x['tg']['kind'] == '추정']
    return {'a_med': r2(statistics.median(aa), 4) if aa else None, 'a_n': len(aa), 'hor': hor, 'n': len(done),
            'up_med': r2(statistics.median([t['up'] for t in done if t.get('up') is not None]), 4) if done else None,
            'd': D_BASE, 'h': H_BASE, 'year1': year1}
