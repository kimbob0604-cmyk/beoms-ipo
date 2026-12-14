// Beom's IPO 사후 통계 탭 (stats.html) — data/stats.json (stats.py). 표본 수·기간을 같이 적고 과장하지 않는다.
// 수익률 = 공모가 대비(첫날 종가 ÷ 공모가, 그 뒤는 시총 변화를 이어 붙임 — 무상증자·분할 때문에 종가로 잇지 않는다), 지수 대비 = 같은 기간 코스피·코스닥을 뺀 값.
(() => {
  const $ = id => document.getElementById(id);
  const pg = U.page({ h: 'd60', rel: 'r' }, () => render());
  const st = pg.state;
  const HL = { d0: '첫날', d5: '1주', d20: '1개월', d60: '3개월', d120: '6개월', d250: '1년' };
  let S = null;

  const P = (v, nd = 1) => (v == null ? '<span class="muted">–</span>' : `<b class="${U.cls(v)}">${U.pct(v, nd)}</b>`);
  const R = v => (v == null ? '–' : `${(v * 100).toFixed(0)}%`);
  const val = (o, k) => (st.rel === 'x' ? o.xmed : o.med)[k];

  function kpis() {
    const o = S.overall;
    $('skpis').innerHTML = `<div class="ipo-kpis">${S.hor.map(h => `<div class="card"><span>${HL[h]} <small>${st.rel === 'x' ? '지수 대비' : '공모가 대비'} 중앙값</small></span>
      <b class="${U.cls(val(o, h))}">${U.pct(val(o, h), 1)}</b><small>${o.nh[h]}곳 · 공모가 위 ${R(o.win[h])}</small></div>`).join('')}</div>`;
  }

  function controls() {
    $('scontrols').innerHTML = `<div class="frow">${pg.seg('h', S.hor.map(h => [h, HL[h]]))}
      ${pg.seg('rel', [['r', '공모가 대비'], ['x', '지수 대비']])}
      <span class="muted small">표본 ${S.from.slice(0, 7)} ~ ${S.to.slice(0, 7)} 상장 일반 IPO ${S.n}곳 (${Object.entries(S.by_year).map(([y, n]) => `${y} ${n}`).join(' · ')})</span></div>`;
    pg.bind($('scontrols'));
  }

  function groups() {
    const h = st.h;
    const card = g => {
      const rows = g.b.map(b => `<tr><td>${U.esc(b.k)}</td><td class="num">${b.nh[h]}</td><td class="num">${P(val(b, h))}</td><td class="num">${R(b.win[h])}</td>
        <td class="num"><small>${S.hor.filter(k => k !== h).map(k => `${HL[k]} ${val(b, k) == null ? '–' : U.pct(val(b, k), 0)}`).join(' · ')}</small></td></tr>`).join('');
      const n = g.b.reduce((a, b) => a + b.nh[h], 0);
      return `<div class="card ipo-card"><h3>${U.esc(g.label)} <small>${n}곳</small></h3>
        <div class="tbl-wrap"><table class="tbl" data-nosort><thead><tr><th>구간</th><th class="num">n</th><th class="num">${HL[h]} 중앙값</th><th class="num">공모가 위</th><th class="num">다른 기간</th></tr></thead>
        <tbody>${rows}</tbody></table></div></div>`;
    };
    $('sgroups').innerHTML = `<h2 class="ipo-h">조건별 ${HL[h]} 수익률 <small>${st.rel === 'x' ? '지수 대비 초과' : '공모가 대비'} · 구간마다 표본 수가 다르다 — n 이 작은 칸(10 미만)은 참고만</small></h2>
      <div class="ipo-grid2">${S.groups.map(card).join('')}</div>
      <p class="ipo-note">기관 경쟁률·확약은 신고서([발행조건확정]·투자설명서)를 읽은 회사만(${S.cover.inst}·${S.cover.commit}곳), 유통·청약은 KIND 상장 상세(${S.cover.float}·${S.cover.sub}곳), 밴드 위치 ${S.cover.bpos}곳.
        조건과 수익률이 같이 움직였다는 것이지 원인이라는 뜻은 아니다(같은 해 시장 분위기가 둘 다를 움직인다 — 상장 연도 표를 같이 볼 것).</p>`;
  }

  // 산점도: 가로 = 기관 경쟁률(로그) 또는 확약 비율, 세로 = 고른 기간 수익률
  function scatter(xk, xl, logx) {
    const h = st.h;
    const pts = S.rows.filter(r => r[xk] != null && (st.rel === 'x' ? r.x : r.r)[h] != null).map(r => ({ x: logx ? Math.log10(Math.max(1, r[xk])) : r[xk], y: (st.rel === 'x' ? r.x : r.r)[h], r }));
    if (pts.length < 5) return `<p class="muted small">${xl}: 점 ${pts.length}개 — 표본이 모이면 그린다</p>`;
    const W = 460, H = 260, L = 44, B = 28, T = 10, Rr = 10;
    const xs = pts.map(p => p.x), ys = pts.map(p => p.y).sort((a, b) => a - b);
    const x0 = Math.min(...xs), x1 = Math.max(...xs);
    const y0 = Math.max(-1, ys[0]), y1 = Math.min(ys[Math.floor(ys.length * 0.97)], 4);
    const X = v => L + (v - x0) / (x1 - x0 || 1) * (W - L - Rr), Y = v => T + (1 - (Math.max(y0, Math.min(y1, v)) - y0) / (y1 - y0 || 1)) * (H - T - B);
    const ticks = logx ? [1, 2, 3].filter(e => e >= x0 && e <= x1).map(e => [e, `${10 ** e}:1`]) : [0, 0.25, 0.5, 0.75].filter(v => v >= x0 && v <= x1).map(v => [v, `${v * 100}%`]);
    const yt = [-0.5, 0, 0.5, 1, 2, 3].filter(v => v >= y0 && v <= y1);
    return `<figure class="ipo-sc"><figcaption>${xl} × ${HL[h]} ${st.rel === 'x' ? '지수 대비' : '수익률'} <small>${pts.length}곳 · 위쪽 3%는 잘라 그림</small></figcaption>
      <svg viewBox="0 0 ${W} ${H}" width="100%">
        ${yt.map(v => `<line x1="${L}" x2="${W - Rr}" y1="${Y(v)}" y2="${Y(v)}" class="${v === 0 ? 'z' : 'g'}"/><text x="${L - 4}" y="${Y(v) + 4}" text-anchor="end">${v * 100}%</text>`).join('')}
        ${ticks.map(([v, l]) => `<text x="${X(v)}" y="${H - 8}" text-anchor="middle">${l}</text>`).join('')}
        ${pts.map(p => `<circle cx="${X(p.x).toFixed(1)}" cy="${Y(p.y).toFixed(1)}" r="3" class="${p.y > 0 ? 'up' : 'down'}"><title>${U.esc(p.r.n)} ${p.r.ld} · ${U.pct(p.y, 0)}</title></circle>`).join('')}
      </svg></figure>`;
  }

  function scatters() {
    $('sscatter').innerHTML = `<div class="card ipo-card"><h3>점으로 보기 <small>점에 마우스를 올리면 종목</small></h3>
      <div class="ipo-grid2">${scatter('inst', '기관 경쟁률', true)}${scatter('commit', '의무보유 확약 비율', false)}</div></div>`;
  }

  function unlock() {
    const u = S.unlock;
    const row = b => `<tr><td>${U.esc(b.k)}</td><td class="num">${b.n}</td><td class="num">${P(b.pre5)}</td><td class="num">${P(b.d0)}</td><td class="num">${P(b.d5)}</td><td class="num">${R(b.neg5)}</td></tr>`;
    const head = '<tr><th></th><th class="num">사건</th><th class="num">5일 전 → 전날</th><th class="num">당일</th><th class="num">5일 뒤</th><th class="num">5일 뒤 하락 비율</th></tr>';
    $('sunlock').innerHTML = `<div class="card ipo-card"><h3>보호예수·확약 해제 전후 <small>${u.n}건 · 지수 대비 시총 변화 중앙값 · 해제 전날 기준 · 상장 주식의 0.5% 넘는 해제만</small></h3>
      <div class="ipo-grid2"><div class="tbl-wrap"><table class="tbl" data-nosort><thead>${head.replace('<th></th>', '<th>종류</th>')}</thead><tbody>${u.by_kind.map(row).join('')}</tbody></table></div>
      <div class="tbl-wrap"><table class="tbl" data-nosort><thead>${head.replace('<th></th>', '<th>크기(상장 주식 대비)</th>')}</thead><tbody>${u.by_size.map(row).join('')}</tbody></table></div></div>
      <p class="ipo-note">'5일 전 → 전날'이 이미 마이너스면 해제 전부터 빠지던 것 — 상장 직후 1~2달은 해제와 상관없이 흘러내리는 종목이 많아서, 해제 효과는 '당일·5일 뒤'에서 '5일 전'을 빼서 본다.
        종류: 기관 N = 실적보고서 기관 확약 배정, 상장 N = 신고서 유통 사다리(최대주주·벤처금융·기존 주주 등).</p></div>`;
  }

  function ach() {
    const a = S.ach;
    const row = (b, label) => `<tr><td>${U.esc(label || b.k)}</td><td class="num">${b.n_ni}</td><td class="num"><b class="${b.ni_med == null ? '' : b.ni_med >= 1 ? 'up' : 'down'}">${R(b.ni_med)}</b></td>
      <td class="num"><small>${R(b.ni_p25)} ~ ${R(b.ni_p75)}</small></td><td class="num">${R(b.ni_hit)}</td><td class="num">${R(b.ni_loss)}</td>
      <td class="num">${b.n_sales}</td><td class="num">${R(b.sales_med)}</td><td class="num">${R(b.sales_hit)}</td></tr>`;
    const rows = a.rows.filter(z => z.ni || z.sales).sort((p, q) => (q.ld > p.ld ? 1 : -1)).map(z => `<tr><td>${U.esc(z.n)}</td><td class="num">${z.ld}</td><td class="num">${z.y}E${z.calc ? ' <small>공모가</small>' : ''}</td>
      <td class="num">${z.sales ? `${U.eok(z.sales[0])} → ${U.eok(z.sales[1])} <b>${R(z.sales[2])}</b>` : '–'}</td>
      <td class="num">${z.op ? `${U.eok(z.op[0])} → <span class="${z.op[1] < 0 ? 'down' : ''}">${U.eok(z.op[1])}</span>` : '–'}</td>
      <td class="num">${z.ni ? `${U.eok(z.ni[0])} → <span class="${z.ni[1] < 0 ? 'down' : ''}">${U.eok(z.ni[1])}</span> <b>${z.ni[2] == null ? '' : R(z.ni[2])}</b>` : '–'}</td></tr>`).join('');
    $('sach').innerHTML = `<div class="card ipo-card"><h3>신고서 추정 vs 실제 <small>추정 연도가 끝난 회사(${a.last_fy}년 사업보고서까지) · ${a.all.n}개 회사·연도 · DART 연간 실적</small></h3>
      <div class="tbl-wrap"><table class="tbl" data-nosort><thead><tr><th>추정 연도</th><th class="num">순이익 흑자 추정</th><th class="num">순이익 달성률 중앙</th><th class="num">25~75%</th><th class="num">100% 넘음</th><th class="num">적자로 끝남</th>
        <th class="num">매출 n</th><th class="num">매출 달성률 중앙</th><th class="num">100% 넘음</th></tr></thead>
      <tbody>${a.by_off.map(b => row(b)).join('')}${row(a.calc, '공모가에 쓴 해')}</tbody></table></div>
      <p class="ipo-note">달성률 = 실제 ÷ 신고서 추정(순이익은 추정이 흑자인 회사만 — 마이너스면 흑자 추정이 적자로 끝난 것). 표본이 2022~2024년 상장사의 2023~${a.last_fy}년이라 시장이 나빴던 때가 많고 바이오(기술이전 매출)가 섞여 있다. 목표 시총 탭의 달성률 기본값은 이 표의 연차별 매출 달성률을 쓴다(2026-12-01 — 표본이 적은 3년 뒤는 2년 뒤와 합침). 해마다 사업보고서가 나오면 다시 계산된다.</p>
      <details><summary class="muted small">회사별 ${a.rows.length}줄</summary><div class="tbl-wrap"><table class="tbl" data-nosort><thead><tr><th>회사</th><th class="num">상장</th><th class="num">추정 연도</th><th class="num">매출 추정 → 실제</th><th class="num">영업이익</th><th class="num">순이익</th></tr></thead><tbody>${rows}</tbody></table></div></details></div>`;
  }

  function render() {
    if (!S) return;
    kpis(); controls(); groups(); scatters(); unlock(); ach();
  }

  (async () => {
    try { S = await U.json('data/stats.json'); } catch (e) { $('msg').textContent = `데이터를 못 읽었다: ${e.message} (python3 build.py)`; return; }
    $('msg').remove();
    $('asof').textContent = `빌드 ${U.timeLabel(S.asof)}`;
    $('foot').innerHTML = `<p class="muted small" style="text-align:center">출처: KIND 신규상장·상장 상세 · DART 증권신고서·증권발행실적보고서·사업보고서 · 시세·시총·지수는 범스보드(KRX). 범위: 국장 일반 IPO(스팩·합병·이전상장 제외).</p>`;
    render();
  })();
  U.initTheme($('theme'));
})();
