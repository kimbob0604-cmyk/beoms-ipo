// Beom's IPO 4단계 목표 시총 — target.py 의 compute 와 같은 식(한 글자씩 맞출 것).
//   기본(12개월 목표) = PER × 이익 × 달성률 ÷ (1 + d)^max(0, 그해 말까지 남은 해 − h)
//   엄격(지금 가치)   = PER × 이익 × 달성률 ÷ (1 + r)^그해 말까지 남은 해 ÷ (1 + 희석)
// 칸을 바꾸면 브라우저에서 다시 계산해 종목별로 저장(localStorage ipo.tg.<코드>)하고, 처음 값이면 서버 값과 대조한다.
window.Target = (() => {
  const yearsTo = (y, today) => {
    if (!y) return 0;
    const [a, b, c] = today.split('-').map(Number);
    return (Date.UTC(+y, 11, 31) - Date.UTC(a, b - 1, c)) / 864e5 / 365.25;
  };
  const r1 = v => Math.round(v * 10) / 10;

  function compute(inp) {
    const { m, e, a } = inp;
    if (m == null || e == null || a == null || Number.isNaN(m) || Number.isNaN(e) || Number.isNaN(a)) return { base: null, strict: null, t: 0 };
    const t = yearsTo(inp.y, inp.today);
    const core = m * e * a;
    const base = core / Math.pow(1 + inp.d, Math.max(0, t - inp.h));
    const strict = core / Math.pow(1 + inp.r, Math.max(0, t)) / (1 + (inp.dil || 0));
    return { base: r1(base), strict: r1(strict), t };
  }

  // ---------- 저장 ----------
  const KEY = x => `ipo.tg.${x.c || x.n}`;
  const saved = x => { try { return JSON.parse(localStorage.getItem(KEY(x)) || 'null'); } catch (e) { return null; } };
  const save = (x, v) => { try { v ? localStorage.setItem(KEY(x), JSON.stringify(v)) : localStorage.removeItem(KEY(x)); } catch (e) { /* 사생활 모드 */ } };
  const inputsOf = x => ({ ...x.tg.inp, ...(saved(x) || {}) });
  const mcOf = x => x.mc ?? x.tg?.mc ?? null;          // 상장 종목은 장중 시세가 덧입혀진 x.mc

  // 표·목록에 쓰는 값 (저장한 칸이 있으면 그것으로)
  function value(x) {
    const tg = x.tg;
    if (!tg || !tg.inp) return null;
    const s = saved(x);
    const r = s ? compute({ ...tg.inp, ...s }) : { base: tg.base, strict: tg.strict };
    const mc = mcOf(x);
    return { base: r.base, strict: r.strict, up: r.base && mc ? r.base / mc - 1 : null, custom: !!s, na: s ? null : tg.na };
  }

  // ---------- 포맷 ----------
  const E = v => (v == null ? '–' : U.eok(v));
  const P = (v, nd = 0) => (v == null ? '–' : `${(v * 100).toFixed(nd)}%`);
  const X = v => (v == null ? '–' : `${v.toFixed(v >= 100 ? 0 : 1)}배`);
  const UP = v => (v == null ? '<span class="muted">–</span>' : `<b class="${U.cls(v)}">${U.pct(v, 0)}</b>`);
  const N1 = v => (v == null ? '–' : v.toLocaleString('ko-KR', { maximumFractionDigits: 1 }));
  const ACCN = { ni: '순이익', sales: '매출', op: '영업이익' };

  // 시나리오: Bear = PER 하위 25% · 과거 같은 연차 달성률 하위 25% / Bull = 상위 25% · 상위 25% (서버 a_lo·a_hi, 칸을 바꾸면 그 값과 견줘 낮은·높은 쪽)
  function scen(tg, inp) {
    const ms = tg.ms || {};
    return [['Bear', ms.p25 ?? inp.m, tg.a_lo != null ? Math.min(inp.a, tg.a_lo) : inp.a],
      ['Base', inp.m, inp.a],
      ['Bull', ms.p75 ?? inp.m, tg.a_hi != null ? Math.max(inp.a, tg.a_hi) : inp.a]].map(([k, m, a]) => ({ k, m, a, cap: compute({ ...inp, m, a }).base }));
  }

  // ---------- 계산 결과(칸을 바꿀 때마다 다시 그림) ----------
  function outTop(x, inp, ctx) {
    const tg = x.tg, mc = mcOf(x), r = compute(inp);
    const acc = ACCN[tg.acc] || '이익';
    const yl = inp.y ? `${inp.y}E ${acc}` : `${tg.e_src || acc}`;
    const t = r.t, t1 = Math.max(0, t - inp.h);
    const one = compute({ ...inp, a: 1 }).base;
    const imp = tg.kind === '추정' && mc && one > 0 ? mc / one : null;
    const capLabel = ctx.pipe ? (x.mc_fixed ? '확정 시총' : '밴드 상단 시총') : '지금 시총';
    const sc = scen(tg, inp);
    const bio = tg.bio && tg.bio.model ? `<div><span>범스 바이오 rNPV</span><b>${E(tg.bio.base)}</b><small>Bear ${E(tg.bio.bear)} ~ Bull ${E(tg.bio.bull)}</small></div>` : '';
    return `<div class="ipo-tg-sum">
        <div><span>${capLabel}</span><b>${E(mc)}</b>${tg.uw?.fair && mc ? `<small>주관사 적정의 ${P(mc / tg.uw.fair)}</small>` : ''}</div>
        <div><span>주관사 적정 <small>할인 전</small></span><b>${E(tg.uw?.fair)}</b>${tg.uw?.swap ? `<small>배수만 지금 값: ${E(tg.uw.swap)}</small>` : ''}</div>
        <div class="key"><span>기본 목표 <small>12개월</small></span><b>${E(r.base)}</b><small>${mc && r.base != null ? UP(r.base / mc - 1) : ''}</small></div>
        <div><span>엄격 <small>지금 가치</small></span><b>${E(r.strict)}</b><small>${mc && r.strict != null ? UP(r.strict / mc - 1) : ''}</small></div>
        <div><span>Bear ~ Bull</span><b>${E(sc[0].cap)} ~ ${E(sc[2].cap)}</b></div>
        ${imp != null ? `<div><span>시장이 믿는 달성률</span><b>${P(imp)}</b><small>${capLabel} ÷ 달성률 100% 목표</small></div>` : ''}
        ${bio}
      </div>
      <div class="ipo-eq">
        <div><b>기본</b> = 유사기업 ${U.esc(tg.model)} <b>${X(inp.m)}</b> × ${U.esc(yl)} <b>${E(inp.e)}</b> × 달성률 <b>${P(inp.a, 1)}</b>
          ${inp.y ? ` ÷ (1 + ${P(inp.d, 0)})<sup>${t1.toFixed(2)}</sup>` : ''} = <b>${E(r.base)}</b>
          ${mc && r.base != null ? ` → ${capLabel} ${E(mc)}의 <b>${X(r.base / mc)}</b>` : ''}</div>
        <div><b>엄격</b> = ${X(inp.m)} × ${E(inp.e)} × ${P(inp.a, 1)}${inp.y ? ` ÷ (1 + ${P(inp.r, 0)})<sup>${t.toFixed(2)}</sup>` : ''}${inp.dil ? ` ÷ (1 + 희석 ${P(inp.dil, 1)})` : ''} = <b>${E(r.strict)}</b></div>
        ${inp.y ? `<div class="muted">${inp.y}년 말까지 ${t.toFixed(2)}년 — 기본은 1년 뒤(목표 시점 ${inp.h}년) 값이라 남은 ${t1.toFixed(2)}년만 ${P(inp.d, 0)}로, 엄격은 지금까지 신고서 할인율 ${P(inp.r, 0)}로 할인</div>` : ''}
        ${tg.kind === '추정' ? `<div class="muted">달성률 근거: ${U.esc(tg.a_src || '–')}${tg.hist?.ni_med != null ? ` · 참고로 과거 ${U.esc(tg.hist.label)} <b>순이익</b> 달성률 중앙은 ${P(tg.hist.ni_med)}(${tg.hist.n_ni}곳) — 매출보다 훨씬 나쁘다` : ''}</div>` : ''}
        ${tg.na && !saved(x) ? `<div class="down">${U.esc(tg.na)}</div>` : ''}
      </div>`;
  }

  function outBottom(x, inp, ctx) {
    const tg = x.tg, mc = mcOf(x);
    const r = compute(inp);
    const sc = scen(tg, inp);
    const srow = s => `<tr class="${s.k === 'Base' ? 'ipo-hl' : ''}"><td>${s.k}</td><td class="num">${X(s.m)}</td><td class="num">${P(s.a, 1)}</td><td class="num"><b>${E(s.cap)}</b></td><td class="num">${mc && s.cap != null ? UP(s.cap / mc - 1) : '–'}</td></tr>`;
    const por = porHtml(tg, mc, inp.a, r.base, ctx);
    return `<div class="ipo-two"><div>
        <h4>시나리오 <small>Bear = 유사기업 ${U.esc(tg.model)} 하위 25%${tg.kind === '추정' && tg.hist ? ` · 과거 ${U.esc(tg.hist.label)} 달성률 하위 25%` : ''} / Bull = 상위 25%${tg.kind === '추정' && tg.hist ? ' · 상위 25%' : ''}</small></h4>
        <div class="tbl-wrap"><table class="tbl" data-nosort><thead><tr><th></th><th class="num">${U.esc(tg.model)}</th><th class="num">달성률</th><th class="num">목표 시총</th><th class="num">여력</th></tr></thead>
        <tbody>${sc.map(srow).join('')}</tbody></table></div></div>
        <div>${por}</div></div>`;
  }

  // POR = 시총 ÷ 영업이익 (추정 연도는 달성률을 곱한 영업이익, 그리고 지금 최근 4개 분기)
  function porHtml(tg, mc, a, base, ctx) {
    const ps = (tg.por || []).map(p => ({ ...p, opa: p.k === 'E' ? p.op * a : p.op }));
    if (!ps.length || !mc) return '';
    const key = p => (p.k === 'E' && p.y === ctx.year1 ? ' class="key"' : '');
    const lab = p => (p.k === 'E' ? `${String(p.y).slice(2)}E${p.y === ctx.year1 ? '<small>내년</small>' : ''}` : `<small>${U.esc(String(p.y))}</small>`);
    const por = (v, op) => (op > 0 && v ? `<b>${X(v / op)}</b>` : '<span class="muted">적자</span>');
    return `<h4>POR <small>시총 ÷ 영업이익 · 추정 연도는 영업이익 × 달성률 ${P(a, 1)}</small></h4>
      <div class="por"><div class="por-eq"><b>POR</b> = 시총 <b>${E(mc)}</b> ÷ 영업이익</div>
      <table class="por-tbl"><thead><tr><th></th>${ps.map(p => `<th${key(p)}>${lab(p)}</th>`).join('')}</tr></thead>
      <tbody><tr><th>영업이익${tg.kind === '추정' ? ' (추정)' : ''}</th>${ps.map(p => `<td${key(p)}><span class="${p.op < 0 ? 'down' : ''}">${E(p.op)}</span></td>`).join('')}</tr>
        <tr><th>× 달성률</th>${ps.map(p => `<td${key(p)}>${p.k === 'E' ? E(p.opa) : '<span class="muted">실제</span>'}</td>`).join('')}</tr>
        <tr class="por-x"><th>지금 POR</th>${ps.map(p => `<td${key(p)}>${por(mc, p.opa)}</td>`).join('')}</tr>
        <tr><th>목표 POR</th>${ps.map(p => `<td${key(p)}>${por(base, p.opa)}</td>`).join('')}</tr></tbody></table></div>`;
  }

  // ---------- 칸 ----------
  function inputsHtml(x, inp, ctx) {
    const tg = x.tg, ms = tg.ms || {};
    const est = x.doc?.est;
    const years = tg.kind === '추정' && est ? est.years.filter((z, i) => z.k === 'E' && (est[tg.acc] || [])[i] != null && est[tg.acc][i] > 0).map(z => z.y) : [];
    const q = (k, v, label) => (v == null ? '' : `<button type="button" data-tgset="${k}" data-v="${v}">${label}</button>`);
    const custom = !!saved(x);
    const base0 = compute(tg.inp);
    const same = base0.base == null || tg.base == null ? null : Math.abs(base0.base - tg.base) < 0.11 && Math.abs(base0.strict - tg.strict) < 0.11;
    const status = custom ? '<b>바꾼 값</b> · 이 브라우저에 저장됨' : same === true ? '<span class="up">✓ 화면 계산 = 서버 계산</span>'
      : same === false ? `<span class="down">✗ 서버 ${E(tg.base)} · 화면 ${E(base0.base)}</span>` : '';
    return `<div class="ipo-tg-inp">
      <label>유사기업 ${U.esc(tg.model)} <span><input data-tg="m" type="number" step="0.1" value="${inp.m ?? ''}"> 배</span>
        <i>${q('m', ms.avg, '평균')}${q('m', ms.med, '중앙')}${q('m', ms.p25, '하위 25%')}${q('m', ms.p75, '상위 25%')}${q('m', ms.filing, '신고서')}</i></label>
      ${years.length ? `<label>이익 연도 <span><select data-tg="y">${years.map(y => `<option ${+inp.y === y ? 'selected' : ''}>${y}</option>`).join('')}</select></span><i>신고서 추정</i></label>` : ''}
      <label>${inp.y ? `${inp.y}E ` : ''}${ACCN[tg.acc] || '이익'} <span><input data-tg="e" type="number" step="0.1" value="${inp.e ?? ''}"> 억</span><i>${U.esc(tg.e_src || '')}</i></label>
      ${tg.kind === '추정' ? `<label>달성률 <span><input data-tg="a" type="number" step="1" value="${inp.a != null ? r1(inp.a * 100) : ''}"> %</span>
        <i>${q('a', tg.hist ? Math.min(1, tg.hist.med * (tg.a_rel || 1)) : null, '과거 기준')}${q('a', tg.a_lo, '하위 25%')}${q('a', tg.a_hi, '상위 25%')}${q('a', 1, '100%')}</i></label>` : ''}
      ${inp.y ? `<label>기본 할인율 <span><input data-tg="d" type="number" step="1" value="${r1(inp.d * 100)}"> %</span><i>목표 시점 <input data-tg="h" type="number" step="0.5" value="${inp.h}"> 년 뒤</i></label>
      <label>엄격 할인율 <span><input data-tg="r" type="number" step="1" value="${r1(inp.r * 100)}"> %</span><i>신고서 현가 할인율</i></label>` : ''}
      <label>희석 <span><input data-tg="dil" type="number" step="0.1" value="${r1((inp.dil || 0) * 100)}"> %</span><i>잠재 주식 ÷ 상장 주식(엄격만)</i></label>
      <p class="ipo-tg-st">${status} <button type="button" data-tgreset ${custom ? '' : 'hidden'}>처음 값으로</button></p>
    </div>`;
  }

  const PCT = new Set(['a', 'd', 'r', 'dil']);
  // 칸에 보이는 값은 반올림돼 있으니, 사용자가 건드린 칸만 읽고 나머지는 원래 값(소수 끝까지)을 쓴다
  const touched = el => (el.tagName === 'SELECT' ? !([...el.options].find(o => o.defaultSelected) || el.options[0]).selected : el.value !== el.defaultValue);
  function readInputs(box, x) {
    const out = { ...inputsOf(x) };
    box.querySelectorAll('[data-tg]').forEach(el => {
      const k = el.dataset.tg;
      if (!touched(el) || el.value === '') return;
      const v = parseFloat(el.value);
      if (Number.isNaN(v)) return;
      out[k] = k === 'y' ? +el.value : PCT.has(k) ? v / 100 : v;
    });
    return out;
  }

  // ---------- 근거 표 ----------
  function peersHtml(tg) {
    if (!tg.peers?.length) return '';
    const m = tg.model, acc = ACCN[tg.acc] || '이익';
    const rows = tg.peers.map(p => `<tr class="${p.ex ? 'muted' : ''}"><td>${p.c ? Stock.link({ c: p.c, n: p.n }) : U.esc(p.n)}${p.t ? ` <small>${U.esc(p.t)}</small>` : ''}</td><td>${U.esc(p.src || '–')}</td>
      <td class="num">${X(p.f)}</td><td class="num"><b>${X(p.now)}</b></td><td class="num">${p.mc != null ? E(p.mc) : '–'}</td>
      <td class="num">${p.e != null ? `${E(p.e)} <small>${U.esc(p.el || '')}</small>` : '–'}</td><td class="num">${X(p.fwd)}</td><td>${U.esc(p.ex || '')}</td></tr>`).join('');
    const ms = tg.ms || {};
    return `<h4>유사기업 지금 ${U.esc(m)} <small>신고서 최종 표의 회사 그대로 · 국내 = 지금 시총 ÷ 최근 4개 분기 ${acc}(DART) · 해외 = 야후 trailing · 적자·${m === 'PSR' ? 50 : 100}배 넘는 것은 뺀다 · 선행 = 내년 컨센서스(국내 범스보드·해외 야후)</small></h4>
      <div class="tbl-wrap"><table class="tbl" data-nosort><thead><tr><th>회사</th><th>구분</th><th class="num">신고서</th><th class="num">지금</th><th class="num">지금 시총</th><th class="num">최근 4개 분기 ${acc}</th><th class="num">선행</th><th>뺀 이유</th></tr></thead>
      <tbody>${rows}<tr class="ipo-hl"><td>평균</td><td>${ms.n}/${ms.n_all}곳</td><td class="num">${X(ms.filing)}</td><td class="num"><b>${X(ms.avg)}</b></td><td colspan="4" class="muted">중앙 ${X(ms.med)} · 하위 25% ${X(ms.p25)} · 상위 25% ${X(ms.p75)}</td></tr></tbody></table></div>`;
  }

  function avsHtml(tg) {
    if (!tg.avs?.length) return '';
    const rows = [];
    for (const r of tg.avs) {
      for (const [k, l] of [['sales', '매출'], ['op', '영업이익'], ['ni', '순이익']]) {
        const v = r.acc[k];
        if (!v) continue;
        rows.push(`<tr><td>${r.y}</td><td>${U.esc(r.kind)}</td><td>${l}</td><td class="num">${N1(v.est)}</td><td class="num"><span class="${v.act < 0 ? 'down' : ''}">${N1(v.act)}</span></td>
          <td class="num">${v.prog != null ? P(v.prog) : r.kind === '연간' ? '' : '–'}</td><td class="num" title="${U.esc(v.s_src || '')}">${v.share != null ? `${P(v.share)}${v.s_src === '분기 수' ? ' <small>분기 수</small>' : ''}` : ''}</td>
          <td class="num"><b class="${v.ratio != null ? (v.ratio >= 1 ? 'up' : v.ratio < 0.7 ? 'down' : '') : ''}">${v.ratio != null ? P(v.ratio) : v.est <= 0 ? '<small class="muted">적자 추정</small>' : '–'}</b></td></tr>`);
      }
    }
    return `<h4>추정 vs 실제 <small>억원 · 신고서 추정 연도마다 DART 실적 · 연간이 나오기 전엔 누적 ÷ 추정(진척)을 작년 같은 기간 비중으로 나눠 계절을 맞춘다 · 상장 뒤 분기마다 늘어난다</small></h4>
      <div class="tbl-wrap"><table class="tbl" data-nosort><thead><tr><th>연도</th><th>기준</th><th>항목</th><th class="num">추정</th><th class="num">실제</th><th class="num">진척</th><th class="num" title="작년 같은 기간 누적 ÷ 작년 연간 — 계절을 맞추는 기준. 작년 값이 없거나 이상하면 분기 수 ÷ 4">작년 같은 기간 비중</th><th class="num">달성률</th></tr></thead>
      <tbody>${rows.join('')}</tbody></table></div>`;
  }

  // ---------- 상세 칸 ----------
  function html(x, ctx) {
    const tg = x.tg;
    if (!tg) return '';
    const head = `<h4 id="tg">목표 시총 <small>지금 유사기업 ${U.esc(tg.model)} × 신고서 ${tg.kind === '추정' ? '추정 이익 × 달성률' : '기준 실적 → 지금 최근 4개 분기'} · 칸을 바꾸면 다시 계산(이 브라우저에 저장)</small></h4>`;
    const noteHtml = noteList(x);
    if (!tg.inp) {
      const mc = mcOf(x);
      return `${head}<div class="ipo-eq">주관사 적정 시총(할인 전) <b>${E(tg.uw?.fair)}</b>${mc && tg.uw?.fair ? ` · ${ctx.pipe ? '밴드 상단' : '지금'} 시총 ${E(mc)} = 그 ${P(mc / tg.uw.fair)}` : ''}</div>${noteHtml}${porHtml(tg, mc, 1, null, ctx)}${avsHtml(tg)}`;
    }
    return `${head}<div class="ipo-tg" data-tgid="${U.esc(x.c || x.n)}">${boxInner(x, ctx)}</div>`;
  }

  function boxInner(x, ctx) {
    const tg = x.tg, inp = inputsOf(x);
    const notes = noteList(x);
    return `<div data-tgout="top">${outTop(x, inp, ctx)}</div>
      ${inputsHtml(x, inp, ctx)}
      <div data-tgout="bottom">${outBottom(x, inp, ctx)}</div>
      ${notes}${peersHtml(tg)}${avsHtml(tg)}`;
  }

  function noteList(x) {
    const tg = x.tg;
    const notes = [...(tg.note || [])];
    if (x.sec === '바이오·신약') notes.push(tg.bio?.model ? '바이오 — 범스 바이오 rNPV 값을 위에 같이 보인다.' : '바이오 기술특례는 PER 식이 잘 맞지 않는다(기술이전·임상 가치) — 범스 바이오 rNPV 모델이 생기면 그 값을 쓴다' + (tg.bio ? '(지금은 범스 바이오 감시 종목).' : '.'));
    return notes.length ? `<ul class="ipo-tg-notes">${notes.map(n => `<li>${U.esc(n)}</li>`).join('')}</ul>` : '';
  }

  // 칸 이벤트 — onSave: 표 다시 그리기 등
  function bind(root, x, ctx, onSave) {
    const box = root.querySelector('.ipo-tg');
    if (!box || box.dataset.bound) return;
    box.dataset.bound = '1';
    const keep = inp => {          // 처음 값과 같으면 저장을 지운다
      const same = Object.keys(x.tg.inp).every(k => k === 'today' || Math.abs((inp[k] ?? 0) - (x.tg.inp[k] ?? 0)) < 1e-9);
      save(x, same ? null : Object.fromEntries(Object.entries(inp).filter(([k]) => k !== 'today')));
    };
    const partial = () => {         // 타자 치는 중: 칸은 그대로 두고 결과만
      const inp = readInputs(box, x);
      keep(inp);
      box.querySelector('[data-tgout="top"]').innerHTML = outTop(x, inp, ctx);
      box.querySelector('[data-tgout="bottom"]').innerHTML = outBottom(x, inp, ctx);
      const fresh = document.createElement('div');
      fresh.innerHTML = inputsHtml(x, inp, ctx);
      box.querySelector('.ipo-tg-st').innerHTML = fresh.querySelector('.ipo-tg-st').innerHTML;
      if (onSave) onSave();
    };
    const full = () => { box.innerHTML = boxInner(x, ctx); if (onSave) onSave(); };
    box.addEventListener('input', e => {
      const el = e.target.closest('[data-tg]');
      if (!el) return;
      if (el.dataset.tg === 'y') {                 // 연도를 바꾸면 그해 추정 이익으로 (칸을 다시 그린다)
        const est = x.doc?.est;
        const i = est ? est.years.findIndex(z => z.y === +el.value && z.k === 'E') : -1;
        const v = i >= 0 ? (est[x.tg.acc] || [])[i] : null;
        keep({ ...readInputs(box, x), y: +el.value, ...(v != null ? { e: v } : {}) });
        full();
        return;
      }
      partial();
    });
    box.addEventListener('click', e => {
      const b = e.target.closest('[data-tgset]');
      if (b) {
        keep({ ...readInputs(box, x), [b.dataset.tgset]: parseFloat(b.dataset.v) });
        full();
      }
      if (e.target.closest('[data-tgreset]')) {
        save(x, null);
        full();
      }
    });
  }

  // 화면 계산 = 서버 계산 대조 (처음 값으로)
  function check(rows) {
    let n = 0, ok = 0;
    const bad = [];
    for (const x of rows) {
      if (!x.tg?.inp || x.tg.base == null) continue;
      n++;
      const r = compute(x.tg.inp);
      if (Math.abs(r.base - x.tg.base) < 0.11 && Math.abs(r.strict - x.tg.strict) < 0.11) ok++;
      else bad.push(x.n);
    }
    return { n, ok, bad };
  }

  return { compute, value, html, bind, check, saved };
})();
