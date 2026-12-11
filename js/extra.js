// Beom's IPO 수급·편입 탭 보강 칸 — data/extra.json (build_extra.py, 계산은 extra.py)
//   테마 매핑 · 락업 뒤 편입 후보 · 외국인 매집 · 매수 클라이맥스
// 시총이 대표 숫자, 배수는 POR(시총 ÷ 영업이익). 점수를 합쳐 순위를 매기지 않고, 칸마다 규칙·표본 수·기간을 적는다. 과거 통계는 참고용.
(() => {
  const $ = id => document.getElementById(id);
  let X = null;

  const pctB = (v, nd = 1) => (v == null ? '<span class="muted">–</span>' : `<b class="${U.cls(v)}">${U.pct(v, nd)}</b>`);
  const pctP = (v, nd = 1) => (v == null ? '<span class="muted">–</span>' : `${(v * 100).toFixed(nd)}%`);
  const eok = v => (v == null ? '<span class="muted">–</span>' : U.eok(v));
  const eokS = v => (v == null ? '<span class="muted">–</span>' : `<b class="${U.cls(v)}">${U.eok(v, true)}</b>`);
  const md = d => (d ? `${+d.slice(5, 7)}/${+d.slice(8, 10)}` : '–');
  const nameOf = x => (x.c ? Stock.link({ c: x.c, n: x.n }) : U.esc(x.n));
  const kw = ks => (ks || []).map(k => `${U.esc(k[0])} ${k[1]}`).join(' · ');
  const porCell = x => {
    const p = x.por;
    if (!p) return '<span class="muted" data-v="">–</span>';
    if (p.por == null) return `<small class="muted" title="영업이익 ${p.op}억 (${p.y})">적자</small>`;
    return `<span data-v="${p.por}">${p.por.toFixed(1)}배 <small>${typeof p.y === 'number' ? `${String(p.y).slice(2)}E` : 'LTM'}</small></span>`;
  };
  const porEq = x => (x.por ? `${U.eok(x.mc)} ÷ ${U.eok(x.por.op)} = ${x.por.por == null ? '적자' : `${x.por.por.toFixed(1)}배`}` : '영업이익 미확보');
  const goto = id => { const b = $(id).querySelector('tbody'); if (b) b.onclick = e => { const tr = e.target.closest('tr[data-c]'); if (tr && !e.target.closest('a')) location.href = `listed.html?s=${tr.dataset.c}`; }; };
  const C = () => X.const;

  // ---------- 1. 테마 ----------
  function renderTheme() {
    const T = X.themes, r20 = T.ref.all['20'], r60 = T.ref.all['60'], ix = T.ref.idx;
    const lab = { '최근 오름': 'good', '최근 빠짐': 'bad' };
    const rows = T.rows.map(t => `<tr><td><b>${U.esc(t.theme)}</b><br><small>${t.listed.length}곳 상장 · ${t.pipe.length}곳 예정 · 합계 ${U.eok(t.mc_sum)}</small></td>
      <td class="num" data-v="${t.med20 ?? ''}">${pctB(t.med20)}<br><small>n=${t.n20}</small></td>
      <td class="num" data-v="${t.med60 ?? ''}">${pctB(t.med60)}<br><small>n=${t.n60}</small></td>
      <td><i class="ipo-k ${lab[t.label] || ''}">${t.label}</i></td>
      <td><small>${t.listed.map(m => `${nameOf(m)} <span title="시총 ${m.mc ?? '–'}억 · 근거 ${kw(m.kws)}">${U.eok(m.mc)}</span> ${m.c20 != null ? `<span class="${U.cls(m.c20)}">${U.pct(m.c20, 0)}</span>` : ''}`).join(' · ') || '–'}</small></td>
      <td><small>${t.pipe.map(p => `${U.esc(p.n)} <span class="muted">${U.esc(p.stage)}</span>`).join(' · ') || '–'}</small></td></tr>`).join('');
    $('x-theme').innerHTML = `<div class="card ipo-card"><h3>테마 매핑 <small>신고서 사업 글 + KIND 주요제품에서 키워드(theme_map.json)를 찾아 엮음 · 상장 ${T.n_tagged}/${T.n_listed}곳, 예정(신고서 낸 회사) ${T.n_pipe}곳</small></h3>
      <div class="tbl-wrap"><table class="tbl ipo-tbl x-tbl"><thead><tr><th>테마</th><th class="num" title="같은 테마 상장 종목의 최근 20거래일 시총 변화 중앙값">20일 시총 변화</th><th class="num">60일</th><th>판정</th><th>상장 종목 (시총 · 20일)</th><th>상장 예정</th></tr></thead><tbody>${rows}</tbody></table></div>
      <p class="ipo-note">규칙: 사업의 개요 앞 ${C().THEME_BIZ_CHARS.toLocaleString('ko-KR')}자에서 한 테마의 키워드가 ${C().THEME_MIN_HITS}번 이상 나오거나 KIND 주요제품에 한 번이라도 나오면 엮음(회사당 최대 ${C().THEME_MAX}개, 키워드·횟수는 종목 이름에 마우스를 올리면). 업종(sector_map.json)과 다른 층이라 한 회사가 여러 테마에 걸린다.
      판정 = 20일 중앙값 ≥ +${(C().HEAT_UP * 100).toFixed(0)}% '최근 오름', ≤ ${(C().HEAT_DOWN * 100).toFixed(0)}% '최근 빠짐', 사이 '보합권', n < ${C().HEAT_MIN_N} '표본 부족'. 시총 변화는 ${X.price_date} 기준 최근 20·60거래일(상장 후 그만큼 안 된 종목은 n 에서 빠짐).
      비교선: 상장 1년 전체 중앙값 20일 ${pctP(r20.med)}(n=${r20.n}) · 60일 ${pctP(r60.med)}(n=${r60.n}), 코스닥 지수 20일 ${pctP(ix['20'].KOSDAQ)} · 60일 ${pctP(ix['60'].KOSDAQ)}, 코스피 20일 ${pctP(ix['20'].KOSPI)} · 60일 ${pctP(ix['60'].KOSPI)}.
      시총은 증자·무상증자·CB 전환으로도 변하므로 주가 흐름과 다를 수 있다. 테마 사전은 1차 초안이고, 키워드가 안 걸린 상장 ${T.none.length}곳(${T.none.map(U.esc).join(', ') || '없음'})은 매핑 없음. 참고용이며 매매 신호가 아님.</p></div>`;
  }

  // ---------- 2. 락업 뒤 편입 후보 ----------
  function renderLock() {
    const L = X.lockup, c = C();
    const rows = L.rows.map(r => {
      const lk = r.lock;
      return `<tr data-c="${r.c}"><td class="name-cell">${nameOf(r)}<br><small>${r.mk === 'KOSDAQ' ? '코스닥' : '코스피'}</small></td>
      <td class="num" data-v="${r.mc ?? ''}">${eok(r.mc)}</td>
      <td class="num" data-v="${r.rank}">${r.rank}위<br><small>특례 문턱 ${r.cut}위</small></td>
      <td class="num" data-v="${r.cut_mc ?? ''}">${eok(r.cut_mc)}<br><small>${r.to_cut ? `${r.cut}위 시총까지 ${U.pct(r.to_cut, 0)}` : '문턱 안'}</small></td>
      <td class="num" data-v="${lk.remain}">${pctP(lk.remain)}<br><small>풀린 ${pctP(lk.unlocked)}</small></td>
      <td class="num"><small>가장 큰 지난 해제 ${md(lk.big.d)} ${pctP(lk.big.add)}<br>${lk.next ? `다음 ${md(lk.next.d)} ${pctP(lk.next.add)}` : '남은 일정 없음'}</small></td>
      <td class="num" data-v="${r.etf_n ?? 0}">${r.etf_n ? `${r.etf_n}개 · ${U.eok(r.etf_val)}` : '<span class="muted">0</span>'}</td>
      <td class="num" data-v="${r.c20 ?? ''}">${pctB(r.c20)}</td>
      <td class="num">${porCell(r)}<br><small>${porEq(r)}</small></td></tr>`;
    }).join('');
    const near = L.near_only.slice(0, 8).map(r => `${U.esc(r.n)} ${r.rank}위(남은 해제 ${pctP(r.remain, 0)})`).join(' · ');
    $('x-lock').innerHTML = `<div class="card ipo-card"><h3>락업 뒤 편입 후보 <small>상장 1년 ${L.n_all}곳 중 두 조건을 다 만족 ${L.rows.length}곳 · 메모: 락업이 풀려서 이미 팔아놓은 주식 중 ETF·지수에 편입될 가능성이 있는 주식</small></h3>
      <div class="tbl-wrap"><table class="tbl ipo-tbl x-tbl"><thead><tr><th>종목</th><th class="num">시총</th><th class="num">시장 내 순위</th><th class="num">문턱 순위의 시총</th><th class="num" title="상장 주식 대비, 신고서 유통 사다리 기준">남은 해제</th><th class="num">해제 일정</th><th class="num">담은 ETF</th><th class="num">20일 시총</th><th class="num">POR</th></tr></thead>
      <tbody>${rows || '<tr><td class="muted" colspan="9">두 조건을 다 만족하는 종목 없음</td></tr>'}</tbody></table></div>
      <p class="ipo-note">규칙 두 개(둘 다 만족한 종목만 표에 둔다, 점수 합산 없음): ① 남은 해제 물량 ≤ ${pctP(c.LOCK_REMAIN_MAX, 0)}(= 1 − 지금까지 유통가능 누적 비율)이고 이미 지난 해제 가운데 한 번에 ${pctP(c.LOCK_BIG_STEP, 0)} 이상 풀린 적이 있음 → ${L.n_lock}곳.
      ② 시장 내 시총 순위가 특례 문턱(코스닥 30위·코스피 50위)의 ${c.NEAR_RANK_MULT}배 안(코스닥 ${30 * c.NEAR_RANK_MULT}위·코스피 ${50 * c.NEAR_RANK_MULT}위) → ${L.n_near}곳. 신고서 사다리가 없는 ${L.n_nolock}곳은 ①을 판정하지 못해 빠짐.
      '문턱 순위의 시총' = 그 시장에서 문턱 순위 종목의 지금 시총, 괄호는 거기까지 필요한 상승률. 사다리는 기관 확약 배정 전 기준이라 확약분이 섞여 실제 남은 물량은 더 많을 수 있다.
      정기변경 편입 문턱은 방법론·유동시총 조건이 따로 있어 여기서는 순위 근접만 본다(${c.NEAR_RANK_MULT}배는 가정). ② 만 만족: ${near || '없음'}. 참고용이며 편입 확률이 아님.</p></div>`;
    goto('x-lock');
  }

  // ---------- 3. 외국인 매집 ----------
  function renderForeign() {
    const F = X.foreign, c = C();
    if (!F.available || !F.rows.length) {
      $('x-foreign').innerHTML = `<div class="card ipo-card"><h3>외국인 매집 <small>상장 뒤 외국인 누적 순매수(유통 시총 대비)·순매수한 날 비율 · 메모: 외인들이 기간 들여 매집한 주식</small></h3>
        <p class="muted small">수집 안 됨 — 외국인 일별 순매수(db/ipo.db flow)가 비어 있다. <code>python3 collect.py --flow</code> 를 18:30·21:20 회차에서 돌리면 채워진다.</p></div>`;
      return;
    }
    const flagCls = { '꾸준한 순매수': 'good', '순매도 우위': 'bad' };
    const rows = F.rows.map(r => `<tr data-c="${r.c}"><td class="name-cell">${nameOf(r)}<br><small>${md(r.ld)} 상장${r.full ? '' : ` · 수급 ${md(r.from)}부터(일부)`}</small></td>
      <td class="num" data-v="${r.mc ?? ''}">${eok(r.mc)}</td>
      <td class="num" data-v="${r.cum}">${eokS(r.cum)}<br><small>최근 20일 ${U.eok(r.last20, true)}</small></td>
      <td class="num" data-v="${r.pct_float ?? ''}">${r.pct_float == null ? '–' : `<b class="${U.cls(r.pct_float)}">${U.pct(r.pct_float, 1)}</b>`}<br><small>순위 ${r.rk_pct ?? '–'}</small></td>
      <td class="num" data-v="${r.up_ratio}">${pctP(r.up_ratio, 0)}<br><small>${r.up}/${r.days}일 · 순위 ${r.rk_up ?? '–'}</small></td>
      <td><i class="ipo-k ${flagCls[r.flag] || ''}">${r.flag}</i></td>
      <td class="num"><small>${r.float_mc ? `${U.eok(r.mc)} × ${(r.ratio * 100).toFixed(1)}% = ${U.eok(r.float_mc)}` : '–'}</small></td>
      <td class="num">${porCell(r)}</td></tr>`).join('');
    $('x-foreign').innerHTML = `<div class="card ipo-card"><h3>외국인 매집 <small>상장일~${md(F.flow_to)} 외국인 순매수 거래대금 누적 · ${F.rows.length}/${F.n_all}곳 · 메모: 외인들이 기간 들여 매집한 주식</small></h3>
      <div class="tbl-wrap"><table class="tbl ipo-tbl x-tbl"><thead><tr><th>종목</th><th class="num">시총</th><th class="num">누적 순매수</th><th class="num" title="누적 순매수 ÷ 유통 시총">유통 시총 대비</th><th class="num">순매수한 날 비율</th><th>구분</th><th class="num">유통 시총 식</th><th class="num">POR</th></tr></thead>
      <tbody>${rows}</tbody></table></div>
      <p class="ipo-note">유통 시총 = 지금 시총 × 유동비율(1 − 최대주주 등 지분, 신고서 공모 후, 없으면 KIND 유통가능 비율). 누적 순매수는 그 시총으로 나눈 값이라 해제·증자로 주식 수가 늘면 비율이 달라진다. 두 순위는 따로 매기며 합치지 않는다(열 머리글을 누르면 정렬).
      구분 규칙: 수급 ${c.FOREIGN_MIN_DAYS}거래일 미만 '기간 짧음', 누적 > 0 이고 순매수한 날 ≥ ${pctP(c.FOREIGN_UP_RATIO, 0)} '꾸준한 순매수', 누적 > 0 이면 '순매수 우위(날 비율 낮음)', 그 밖 '순매도 우위'. 순매수한 날 = 외국인 순매수 거래대금 > 0 인 날 ÷ 수급이 있는 날.
      출처: KIS 투자자별 순매수(collect.py --flow, 범스보드 flow_detail 우선). 상장 직후 며칠은 수요예측·청약 물량이 섞이고 상장 1년 안 종목만이라 표본이 짧다. 참고용.</p></div>`;
    goto('x-foreign');
  }

  // ---------- 4. 매수 클라이맥스 ----------
  function renderClimax() {
    const K = X.climax.rows, c = C();
    const rows = K.map(r => `<tr data-c="${r.c}"><td class="name-cell">${nameOf(r)}<br><small>${md(r.ld)} 상장</small></td>
      <td class="num" data-v="${r.mc_now ?? ''}">${eok(r.mc_now)}</td>
      <td class="num" data-v="${r.d}">${md(r.d)}${r.early ? ' <i class="ipo-k" title="상장 후 5거래일 안 — 공모 물량·청약 효과가 섞임">초반</i>' : ''}<br><small>${r.days_after}거래일 전</small></td>
      <td class="num" data-v="${r.tv}">${U.eok(r.tv)}</td>
      <td class="num" data-v="${r.chg ?? ''}">${pctB(r.chg)}<br><small>${r.mc_peak ? `${U.eok(r.mc_peak)} → ${U.eok(r.mc_now)}` : ''}</small></td>
      <td class="num" data-v="${r.rec_pct ?? ''}"><b>${pctP(r.rec_pct, 0)}</b><br><small>${U.eok(r.rec5)} ÷ ${U.eok(r.tv)}</small></td>
      <td class="num">${porCell(r)}</td></tr>`).join('');
    $('x-climax').innerHTML = `<div class="card ipo-card"><h3>매수 클라이맥스 <small>상장 뒤 거래대금 최고일 · 그날 이후 시총 변화 · 최근 거래대금 비율 · ${K.length}곳</small></h3>
      <div class="tbl-wrap"><table class="tbl ipo-tbl x-tbl"><thead><tr><th>종목</th><th class="num">지금 시총</th><th class="num">거래대금 최고일</th><th class="num">그날 거래대금</th><th class="num">그날 이후 시총 변화</th><th class="num" title="최근 5거래일 평균 거래대금 ÷ 최고일 거래대금">최근 거래대금 / 최고일</th><th class="num">POR</th></tr></thead>
      <tbody>${rows}</tbody></table></div>
      <p class="ipo-note">최고일 = 상장일부터 ${X.price_date} 까지 일별 거래대금(억)이 가장 큰 날. 그날 이후 시총 변화 = 지금 시총 ÷ 최고일 시총 − 1. 최근 비율 = 최근 5거래일 평균 거래대금 ÷ 최고일 거래대금.
      최고일이 상장 후 ${c.CLIMAX_EARLY_DAYS}거래일 안이면 '초반' 표시(공모 물량·청약 효과가 섞임). 비율이 낮을수록 관심이 식었다는 뜻이고 시장 전체 거래대금 변화는 반영하지 않는다. 시총에는 증자 영향이 섞인다. 참고용이며 매매 신호가 아님.</p></div>`;
    goto('x-climax');
  }

  async function load() {
    try {
      X = await U.json('data/extra.json');
    } catch (e) {
      $('x-msg').textContent = `보강 칸 데이터를 못 읽었다: ${e.message} (python3 build_extra.py)`;
      return;
    }
    $('x-msg').remove();
    renderTheme(); renderLock(); renderForeign(); renderClimax();
  }
  load();
})();
