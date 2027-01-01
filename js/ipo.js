// Beom's IPO: data/ipo.json (build.py) — 국장 일반 IPO 만(스팩·스팩합병·이전상장·재상장 제외, 2026-12-01 사용자 결정)
// 탭(html)마다 아래 칸 가운데 일부만 있고, 이 파일은 그 페이지에 있는 칸만 그린다:
//   index(오늘) = 요약 숫자 · 일정판(지난 7일 ~ 앞으로 30일) · 바뀐 것(14일) · 최근 상장 · 섹터
//   pipeline(파이프라인) = 단계별 보드 · 고른 회사 상세 · 철회
//   listed(상장 1년) = 필터 · 표 · 고른 종목 상세(주관사 공모가 식 · 목표 시총 · 신고서 · 수급)
//   target(목표 시총) = 요약 · 상장 1년 표 · 상장 예정 표 · 계산 방법 — 계산 칸은 target.js
// 시총 기준으로 본다(주가는 작게). 지금 시총·가격은 장중이면 util.js 가 시세를 덧입힌다(p·mc).
(() => {
  const $ = id => document.getElementById(id);
  const has = id => !!$(id);
  const DEFAULTS = { mk: 'all', sec: 'all', q: '', sort: 'ld', dir: 'desc', s: '', tk: 'all', ts: 'up', td: 'desc' };
  const pg = U.page(DEFAULTS, (patch, typing) => render(typing));
  const st = pg.state;
  const MK = { KOSPI: '코스피', KOSDAQ: '코스닥' };
  const STAGES = ['예심 청구', '예심 승인', '신고서 제출', '수요예측', '공모가 확정', '청약', '상장 대기'];
  let data = null;

  // ---------- 포맷 ----------
  const pctB = (v, nd = 1) => (v == null ? '<span class="muted">–</span>' : `<b class="${U.cls(v)}">${U.pct(v, nd)}</b>`);
  const pctP = (v, nd = 1) => (v == null ? '<span class="muted">–</span>' : `${(v * 100).toFixed(nd)}%`);
  // 의무보유 확약: 앞 = 수요예측 신청 수량 기준(신고서), 작은 글씨 = 기관 배정 수량 기준(실적보고서). 표를 못 읽은 곳은 값 대신 '확인 필요'
  const commitCell = x => `${x.commit_chk ? '<small class="muted" title="신고서 확약 표를 읽지 못했거나 표의 줄 합이 맞지 않는다">확인 필요</small>' : pctP(x.commit)}${x.commit_alloc != null ? ` <small title="기관 배정 수량 중 확약(증권발행실적보고서)">배정 ${(x.commit_alloc * 100).toFixed(1)}%</small>` : ''}`;
  const commitText = x => `${x.commit_chk ? '확인 필요' : `신청 ${pctP(x.commit)}`}${x.commit_alloc != null ? `, 배정 ${(x.commit_alloc * 100).toFixed(1)}%` : ''}`;
  const chk = (on, why) => (on ? ` <small class="ipo-k bad" title="${why}">확인 필요</small>` : '');
  const ratio = v => (v == null ? '<span class="muted">–</span>' : `${v >= 100 ? Math.round(v).toLocaleString('ko-KR') : v.toFixed(v < 10 ? 2 : 1)}:1`);
  const eok = v => (v == null ? '<span class="muted">–</span>' : U.eok(v));
  const won = v => (v == null ? '–' : `${Math.round(v).toLocaleString('ko-KR')}원`);
  const md = d => (d ? `${+d.slice(5, 7)}/${+d.slice(8, 10)}` : '–');
  const dartUrl = r => `https://dart.fss.or.kr/dsaf001/main.do?rcpNo=${r}`;
  const ret = x => (x.p && x.price ? x.p / x.price - 1 : null);          // 장중 시세가 덧입혀지면 p 가 바뀐다
  const nameOf = x => (x.c ? Stock.link({ c: x.c, n: x.n }) : U.esc(x.n));
  const BPOS = { '상단 초과': 'good', '상단': 'good', '밴드 안': '', '하단': 'bad', '하단 미만': 'bad' };
  const bpos = v => (v ? `<i class="ipo-k ${BPOS[v] ?? ''}">${v}</i>` : '<span class="muted">–</span>');
  const rankCell = x => {
    if (!x.rank) return '<span class="muted">–</span>';
    const cut = x.rank_cut, inWin = x.td != null && x.td <= 15;
    const tip = cut ? `지수 신규상장 특례 순위 문턱: ${MK[x.mk] || ''} ${cut}위 (상장 15거래일 일평균 시총 기준, 유동시총 조건은 3단계에서 계산)` : '';
    return `<span class="ipo-rank ${inWin && cut && x.rank <= cut ? 'in' : ''}" title="${tip}">${x.rank}위</span>${inWin ? ` <small>${x.td}/15일</small>` : ''}`;
  };

  function spark(v, base, w = 92, h = 24) {
    const xs = v.filter(x => x != null);
    if (xs.length < 2) return '';
    const all = base ? [...xs, base] : xs;
    const lo = Math.min(...all), hi = Math.max(...all);
    const X = i => 1 + i / (xs.length - 1) * (w - 2), Y = y => h - 2 - (hi > lo ? (y - lo) / (hi - lo) : 0.5) * (h - 4);
    const cls = base ? U.cls(xs[xs.length - 1] - base) : '';
    return `<svg class="ipo-spark ${cls}" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}">${base ? `<line x1="0" x2="${w}" y1="${Y(base).toFixed(1)}" y2="${Y(base).toFixed(1)}"/>` : ''}<polyline points="${xs.map((y, i) => `${X(i).toFixed(1)},${Y(y).toFixed(1)}`).join(' ')}"/></svg>`;
  }

  // ---------- 주관사 공모가 식 ----------
  function formulaHtml(fm, sh, priceNow, mcNow) {
    if (!fm) return '<p class="ipo-note">신고서 공모가 산정 표를 아직 못 읽었다(이름으로 DART 회사를 못 찾았거나 표 모양이 다름).</p>';
    const items = (fm.items || []).map(it => `<b>${it.no}</b> ${U.esc(it.name)} = <b>${U.esc(it.value)}</b>`).join('<br>');
    const band = fm.band ? `${won(fm.band[0])} ~ ${won(fm.band[1])}` : '–';
    const vs = fm.fair_mc && mcNow ? ` · 지금 시총은 그 <b class="${U.cls(mcNow / fm.fair_mc - 1)}">${(mcNow / fm.fair_mc * 100).toFixed(0)}%</b>` : '';
    return `<div class="ipo-eq">
      <div class="muted">평가 모형 <b>${U.esc(fm.model || '–')}</b> · 적용 재무수치 ${U.esc(fm.basis || '–')}</div>
      ${items}
      <div>주당 평가가액 <b>${won(fm.per_share)}</b> × 주식수 ${fm.shares ? `${Math.round(fm.shares).toLocaleString('ko-KR')}주` : '–'}
        = 할인 전 평가 시총 <b>${eok(fm.fair_mc)}</b>${vs}</div>
      <div>희망 공모가 밴드 ${band}${fm.fixed ? ` → 확정 <b>${won(fm.fixed)}</b>` : ''}${fm.band && fm.shares ? ` <small class="muted">(식의 적용 주식수로는 ${U.eok(fm.band[0] * fm.shares / 1e8)} ~ ${U.eok(fm.band[1] * fm.shares / 1e8)}, 희석 주식 포함)</small>` : ''}</div>
      <div class="muted">출처: <a href="${dartUrl(fm.rcept_no)}" target="_blank" rel="noopener">${U.esc(fm.title || '')} (${U.esc(fm.rcept_dt || '')})</a></div>
    </div>`;
  }

  // ---------- 신고서 칸 (2단계): 공모 구조 · 유사기업 · 추정 손익 · 보호예수 사다리 · 자금 용도 · 정정 이력 ----------
  const sh = v => (v == null ? '–' : `${Math.round(v).toLocaleString('ko-KR')}주`);
  const shK = v => (v == null ? '–' : v >= 1e4 ? `${(v / 1e4).toLocaleString('ko-KR', { maximumFractionDigits: 1 })}만 주` : `${Math.round(v).toLocaleString('ko-KR')}주`);
  const UNITK = { 일: '일', 개월: '개월', 년: '년' };
  const dlink = (r, label) => (r ? `<a href="${dartUrl(r)}" target="_blank" rel="noopener">${label}</a>` : '');

  function docHtml(x) {
    const d = x.doc;
    if (!d) return '';
    const today = data.today;
    const out = [];
    // 공모 구조
    const s = d.struct || {};
    const al = s.alloc || {};
    const parts = [];
    if (s.new != null) parts.push(`신주 ${shK(s.new)}${s.old ? ` · 구주매출 ${shK(s.old)}` : ' · 구주매출 없음'}`);
    if (al['기관투자자'] != null) parts.push(`배정 기관 ${shK(al['기관투자자'])} · 일반 ${shK(al['일반투자자'])}${al['우리사주조합'] ? ` · 우리사주 ${shK(al['우리사주조합'])}` : ''}`);
    if (d.under) parts.push(`<b class="down">청약 미달 — 주관사 인수 ${shK(d.under)}</b>`);
    if (s.fee) parts.push(`인수 수수료 ${U.eok(s.fee)}${s.fee_pct ? ` (인수 금액의 ${(s.fee_pct * 100).toFixed(1)}% · 신고서 요약 기준이라 밴드 하단 가격일 수 있음)` : ''}${s.uw && s.uw.length ? ` · ${s.uw.map(U.esc).join(', ')}` : ''}`);
    if (s.sellers) parts.push(`구주 매출: ${s.sellers.map(z => `${U.esc(z.n)}${z.sh ? ` ${shK(z.sh)}` : ''}`).join(', ')}`);
    if (parts.length) out.push(`<h4>공모 구조 <small>KIND 상세 · DART 신고서 요약(estkRs) · 증권발행실적보고서</small></h4><div class="ipo-eq">${parts.join('<br>')}</div>`);
    // 유사기업 · 추정 현가
    if (d.peers) {
      const p = d.peers;
      out.push(`<h4>유사기업 <small>신고서 최종 표 · ${U.esc(p.metric)} · 지금 값은 위 '목표 시총' 칸</small></h4>
        <div class="tbl-wrap"><table class="tbl" data-nosort><thead><tr><th>회사</th>${p.names.map(n => `<th class="num">${U.esc(n)}</th>`).join('')}<th class="num">적용</th></tr></thead>
        <tbody><tr><td>${U.esc(p.metric)}</td>${p.values.map(v => `<td class="num">${v == null ? '–' : `${v.toFixed(2)}배`}</td>`).join('')}<td class="num"><b>${p.applied ? `${p.applied.toFixed(2)}배` : '–'}</b></td></tr></tbody></table></div>
        ${p.match === false ? `<p class="ipo-note down">이 표의 적용 배수(${p.applied}배)가 공모가 식의 배수(${p.formula_mult ?? '–'}배)와 다르다 — 정정 전 표이거나 다른 평가 방법의 표일 수 있으니 원문으로 확인.</p>` : ''}`);
    }
    if (d.calc) {
      const c = d.calc;
      out.push(`<p class="ipo-note">공모가에 쓴 이익: <b>${U.esc(c.item || '')} ${U.esc(c.raw || '')}</b>${c.rate != null ? ` → 연 ${(c.rate * 100).toFixed(0)}% 로 할인` : ''}${c.pv ? ` = 현재가치 <b>${U.esc(c.pv)}</b>` : ''}</p>`);
    }
    // 추정 손익
    if (d.est) {
      const e = d.est;
      const ks = [['sales', '매출액'], ['op', '영업이익'], ['ni', '순이익']].filter(([k]) => e[k]);
      const hl = i => (d.calc && e.years[i].y === d.calc.year && e.years[i].k === 'E' ? ' class="num ipo-hl"' : ' class="num"');
      out.push(`<h4>신고서 추정 손익 <small>억원 · A 실적 · H 반기 · E 추정 · 진한 칸 = 공모가에 쓴 연도 · 실제와의 비교는 위 '추정 vs 실제'</small></h4>
        <div class="tbl-wrap"><table class="tbl" data-nosort><thead><tr><th></th>${e.years.map((y, i) => `<th${hl(i)}>${y.y ?? ''}${y.k === 'A' ? '' : y.k}</th>`).join('')}</tr></thead>
        <tbody>${ks.map(([k, l]) => `<tr><td>${l}</td>${e[k].map((v, i) => `<td${hl(i)}>${v == null ? '–' : `<span class="${v < 0 ? 'down' : ''}">${v.toLocaleString('ko-KR', { maximumFractionDigits: 1 })}</span>`}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`);
    }
    // 보호예수 사다리
    if (d.ladder || d.lock) {
      const lrows = (d.ladder || []).map(r => {
        const past = r.d && r.d <= today, next = !past && r.d && !(d.ladder || []).some(z => z.d && z.d > today && z.d < r.d && z.add > 0);
        return `<tr class="${past ? 'muted' : next && r.add > 0 ? 'ipo-next' : ''}"><td>${r.n === 0 ? '상장일' : `${r.n}${UNITK[r.u] || r.u} 뒤`}</td><td class="num">${md(r.d)}</td>
          <td class="num">${shK(r.add)}</td><td class="num">${r.val != null ? U.eok(r.val) : '–'}</td><td class="num">${r.days != null ? `${r.days}일치` : '–'}</td>
          <td class="num">${shK(r.sh)} <small>${r.pct != null ? `${(r.pct * 100).toFixed(1)}%` : ''}</small></td></tr>`;
      }).join('');
      const krows = (d.lock || []).map(r => `<tr class="${r.d && r.d <= today ? 'muted' : ''}"><td>기관 ${U.esc(r.k)} 확약</td><td class="num">${md(r.d)}</td><td class="num">${shK(r.sh)}</td>
          <td class="num">${r.val != null ? U.eok(r.val) : '–'}</td><td class="num">${r.days != null ? `${r.days}일치` : '–'}</td><td></td></tr>`).join('');
      out.push(`<h4>보호예수·확약 해제 <small>신고서 유통가능 사다리(기관 확약 배정 전) + 실적보고서 기관 확약 배정 · 금액은 지금 주가 · 며칠치 = 20일 평균 거래대금 대비</small></h4>
        <div class="tbl-wrap"><table class="tbl" data-nosort><thead><tr><th>시점</th><th class="num">날짜</th><th class="num">새로 풀리는 주식</th><th class="num">금액</th><th class="num">거래대금</th><th class="num">누적 유통 가능</th></tr></thead>
        <tbody>${lrows}${krows}</tbody></table></div>
        ${d.rest ? `<p class="ipo-note">표의 마지막 시점 뒤에도 묶인 물량: ${shK(d.rest.sh)} (상장 주식의 ${(d.rest.pct * 100).toFixed(1)}%) — 신고서 사다리에 해제 시점이 안 적혀 있다(보통 최대주주 2.5~3년).</p>` : ''}
        ${d.opt && d.opt.sh > 0 ? `<p class="ipo-note">잠재 주식(주식매수선택권·신주인수권): ${shK(d.opt.sh)} — 상장 주식의 ${(d.opt.pct * 100).toFixed(1)}%</p>` : ''}
        ${d.lock_total ? `<p class="ipo-note">기관 배정 ${shK(d.lock_total)} 중 확약 ${shK((d.lock || []).reduce((a, r) => a + r.sh, 0))}${d.lock_commit != null ? ` (배정 기준 ${(d.lock_commit * 100).toFixed(1)}%)` : ''}${d.lock_free != null ? `, 미확약 ${shK(d.lock_free)}` : ''}.${d.lock_ok === false ? ' 기간별 수량과 합계가 맞지 않아 확인이 필요하다.' : ''} 신고서 사다리의 상장일 유통 가능에는 기관 배정분이 다 들어 있어, 확약 물량은 해제일 전까지 실제로는 묶여 있다.</p>` : ''}`);
    }
    // 주주별 물량 (2026-12-03): 보유·평단·지금 주가 대비·풀리는 순서
    if (d.holders && d.holders.rows.length) out.push(holdersHtml(d.holders, x.p, today));
    // 자금 용도
    if (s.funds) out.push(`<h4>자금 용도 <small>신고서 요약(estkRs) · 억원</small></h4><div class="ipo-eq">${s.funds.map(f => `${U.esc(f.k)} <b>${U.eok(f.v)}</b>`).join(' · ')}</div>`);
    // 정정 이력
    if (d.versions && d.versions.length > 1) {
      const vrow = v => `<tr><td class="num">${md(v.dt ? `${v.dt.slice(0, 4)}-${v.dt.slice(4, 6)}-${v.dt.slice(6)}` : '')}</td><td>${dlink(v.rcept_no, U.esc(v.title.replace('증권신고서(지분증권)', '신고서')))}</td>
        <td class="num">${v.band ? `${won(v.band[0])}~${won(v.band[1])}` : '–'}${v.fixed ? ` → <b>${won(v.fixed)}</b>` : ''}</td><td class="num">${won(v.per_share)}</td>
        <td class="num">${U.esc(v.mult || '–')}</td><td class="num">${U.esc(v.disc || '–')}</td>
        <td class="num">${v.est_last ? `${v.est_last.y} ${U.eok(v.est_last.ni)}` : '–'}</td>
        <td>${v.peer_chg ? `${v.peer_chg.add.length ? `<span class="up">+${v.peer_chg.add.map(U.esc).join(', ')}</span> ` : ''}${v.peer_chg.drop.length ? `<span class="down">−${v.peer_chg.drop.map(U.esc).join(', ')}</span>` : ''}` : ''}</td></tr>`;
      out.push(`<h4>정정 이력 <small>신고서·기재정정·발행조건확정 판본마다 · 마지막 추정 순이익 = 추정 손익 표의 마지막 연도</small></h4>
        <div class="tbl-wrap"><table class="tbl" data-nosort><thead><tr><th class="num">날짜</th><th>문서</th><th class="num">밴드 → 확정</th><th class="num">주당 평가가액</th><th class="num">배수</th><th class="num">할인율</th><th class="num">마지막 추정 순이익</th><th>유사기업 바뀜</th></tr></thead>
        <tbody>${d.versions.map(vrow).join('')}</tbody></table></div>`);
    }
    out.push(`<p class="ipo-note">원문: ${dlink(d.full_rcept, '신고서·투자설명서 전문')}${d.result_rcept ? ` · ${dlink(d.result_rcept, '증권발행실적보고서')}` : ''}</p>`);
    return out.join('');
  }

  // ---------- 주주별 물량 ----------
  const TRC = m => (m <= 0 ? '#cfe1fb' : m <= 1 ? '#7fb2f2' : m <= 2 ? '#4a8fe8' : m <= 3 ? '#2563c9' : m <= 6 ? '#1b4a99' : '#5b6575');
  const dday = (d, today) => Math.round((Date.parse(d) - Date.parse(today)) / 864e5);
  function holdersHtml(h, price, today) {
    const max = Math.max(...h.rows.map(r => r.post));
    const bar = r => `<div class="ipo-trk">${r.tr.map(t => `<i style="width:${(t.sh / max * 100).toFixed(2)}%;background:${TRC(t.m)}" class="${t.d && t.d <= today ? 'past' : ''}"
      title="${U.esc(t.lab)} · ${t.d || ''} · ${Math.round(t.sh).toLocaleString('ko-KR')}주${t.d && t.d > today ? ` · D-${dday(t.d, today)}` : ''}"></i>`).join('')}</div>`;
    const row = r => `<tr class="${r.ok ? '' : 'ipo-warn'}"><td><b>${U.esc(r.n)}</b><br><small>${U.esc([r.rel, r.g].filter(Boolean).join(' · '))}</small></td>
      <td class="num">${r.avg ? `${won(r.avg)} <small>${U.esc(r.avg_src)}</small>` : '<span class="muted">미공시</span>'}</td>
      <td class="num">${r.avg && price ? `<b>${(price / r.avg).toFixed(1)}배</b>` : '<span class="muted">–</span>'}</td>
      <td>${bar(r)}</td><td class="num">${Math.round(r.post).toLocaleString('ko-KR')}<br><small>${r.pct != null ? `${(r.pct * 100).toFixed(1)}%` : ''}</small></td></tr>`;
    const head = '<tr><th>주주</th><th class="num">평단</th><th class="num">지금 주가 대비</th><th>풀리는 순서</th><th class="num">보유</th></tr>';
    const top = h.rows.slice(0, 20), rest = h.rows.slice(20);
    const legend = [['상장일', 0], ['1개월', 1], ['2개월', 2], ['3개월', 3], ['6개월', 6], ['1년 이상', 12]].map(([l, m]) => `<span><i style="background:${TRC(m)}"></i>${l}</span>`).join('');
    const rounds = (h.rounds || []).map(r => `${U.esc(r.d)} ${U.esc(r.kind)} <b>${won(r.adj)}</b>${r.price && Math.abs(r.price - r.adj) > 1 ? ` <small>(당시 ${won(r.price)})</small>` : ''}${r.who ? ` <small>${U.esc(r.who.slice(0, 60))}</small>` : ''}`).join('<br>');
    return `<h4>주주별 물량 <small>신고서 '주주별 매각제한' 표 · ${h.n}명 · 막대 길이 = 보유, 칸 = 풀리는 시점(지난 것은 흐리게) · 평단은 증자 내역에 이름이 나온 ${h.n_avg}명만(무상증자·분할 반영 발행가) · 지금 주가 ${won(price)}</small></h4>
      <div class="tbl-wrap"><table class="tbl ipo-hold" data-nosort><thead>${head}</thead><tbody>${top.map(row).join('')}</tbody></table></div>
      ${rest.length ? `<details><summary class="muted small">나머지 ${rest.length}명</summary><div class="tbl-wrap"><table class="tbl ipo-hold" data-nosort><tbody>${rest.map(row).join('')}</tbody></table></div></details>` : ''}
      <p class="ipo-note ipo-leg">${legend}${h.ok < h.n ? ` · <span class="down">붉은 줄 = 보유와 풀리는 물량 합이 안 맞음(${h.n - h.ok}명, 원문 확인)</span>` : ''}</p>
      ${h.total ? `<p class="ipo-note">합계 대조: 주주 ${Math.round(h.sum).toLocaleString('ko-KR')}주${h.pub ? ` + 공모주주 ${Math.round(h.pub).toLocaleString('ko-KR')}주` : ''} = ${Math.round(h.sum + (h.pub || 0)).toLocaleString('ko-KR')}주, 신고서 표의 합계 ${Math.round(h.total).toLocaleString('ko-KR')}주. ${h.sum_ok === true ? '맞음' : h.sum_ok === false ? '<span class="down">안 맞음(원문 확인 필요)</span>' : '합계 줄을 읽지 못해 대조하지 못함'}</p>` : ''}
      ${rounds ? `<details><summary class="muted small">증자 내역 — 지금 주식 기준 발행가(평단 계산에 쓴 값)</summary><div class="ipo-eq">${rounds}</div></details>` : ''}`;
  }

  // ---------- 3단계: 수급·편입 ----------
  const RCOLS = { frgn: '외국인', org: '기관', ind: '개인' };
  const eokS = v => (v == null ? '<span class="muted">–</span>' : `<span class="${v > 0 ? 'up' : v < 0 ? 'down' : ''}">${v > 0 ? '+' : ''}${U.eok(v)}</span>`);

  function raceCells(r) {
    if (!r) return '';
    const ok = v => (v ? '<i class="ipo-k good">충족</i>' : '<i class="ipo-k bad">미달</i>');
    return `<td class="num">${r.n_days}/15일${r.done ? '' : ' <small>진행</small>'}</td>
      <td class="num">${U.eok(r.avg)}</td><td class="num">${r.rank}위 <small>/ ${r.cut}위 (${U.eok(r.cut_mc)})</small> ${ok(r.ok_rank)}</td>
      <td class="num">${U.eok(r.ff)} <small>≥ ${U.eok(r.ff_need)}</small> ${ok(r.ok_ff)}</td>
      <td class="num">${md(r.effective)}${r.day15_est ? ' <small>어림</small>' : ''}</td>
      <td class="num">${r.ok ? `<b>${U.eok(r.inflow)}</b>` : `<small class="muted">충족 시 ${U.eok(r.inflow_if)}</small>`}</td>
      <td><small>${r.regular_new ? `<b class="up">${U.esc(r.regular_event)} 편입</b>` : `${U.esc(r.review?.month || '–')} 정기변경부터 심사`}</small></td>`;
  }

  function renderRace() {
    const xs = data.listed.filter(x => x.race).sort((a, b) => a.race.rank - b.race.rank);
    const ck = data.race_check;
    const ref = data.index_ref || {};
    const head = '<th>종목</th><th>지수</th><th class="num">경과</th><th class="num">일평균 시총</th><th class="num">순위 / 문턱</th><th class="num">유동시총(근사) / 필요</th><th class="num">편입일</th><th class="num">예상 유입</th><th>정기변경</th>';
    $('race').innerHTML = `<div class="card ipo-card"><h3>지수 신규상장 특례 레이스 <small>상장 30거래일 안 · 코스닥150 30위 · 코스피200 50위 · 유동시총 ≥ 문턱 종목 시총 × 0.5 · 편입일 = 15거래일 뒤 첫 분기 선물 만기 다음 거래일</small></h3>
      <div class="tbl-wrap"><table class="tbl ipo-tbl" data-nosort><thead><tr>${head}</tr></thead><tbody>
      ${xs.map(x => `<tr data-c="${x.c}"><td class="name-cell">${nameOf(x)}</td><td><small>${U.esc(x.race.index)}</small></td>${raceCells(x.race)}</tr>`).join('') || `<tr><td class="muted">${data.race_err ? '이번 계산이 실패해 비어 있습니다. 다음 갱신에서 다시 계산합니다' : '상장 30거래일 안 종목 없음'}</td></tr>`}
      ${ck && ck.rank ? `<tr class="muted"><td>검증: ${U.esc(ck.n)} <small>${U.esc(ck.ld || '')}</small></td><td><small>${U.esc(ck.index)}</small></td>${raceCells(ck)}</tr>` : ''}
      </tbody></table></div>
      <p class="ipo-note">유동시총 = 일평균 시총 × (1 − 최대주주 등 지분, 신고서 공모 후). 거래소는 의무보유를 반영해 유동비율을 따로 매기므로 근사다.
      검증 줄: ${ck ? `${U.esc(ck.n)} 실제 편입 ${md(ck.actual)} (${U.esc(ck.src)}) — 계산한 편입일 ${md(ck.effective)}` : '–'}.
      예상 유입 = 추종 자금(1배 ETF + TR, ${ref.KQ150 ? `코스닥150 ${U.eok(ref.KQ150.aum)} · 코스피200 ${U.eok(ref.K200?.aum)}, ${U.esc(ref.KQ150.asof || '')}` : '범스보드 rebal.json'}) × 유동시총 ÷ (지수 유동시총 + 유동시총). KRX300 은 두 시장 합산 50위(지금 대상 없음).</p></div>`;
    $('race').querySelector('tbody').onclick = e => { const tr = e.target.closest('tr[data-c]'); if (tr && !e.target.closest('a')) location.href = `listed.html?s=${tr.dataset.c}`; };
  }

  function renderUnlock() {
    const today = data.today;
    const who = u => (u.who || []).slice(0, 2).map(w => `${U.esc(w.n.length > 14 ? w.n.slice(0, 14) + '…' : w.n)} ${shK(w.sh)}${w.mult ? ` <b>${w.mult.toFixed(1)}배</b>` : ''}`).join('<br>');
    const dl = u => { const n = dday(u.d, today); return n < 0 ? '<span class="muted">지남</span>' : n === 0 ? '<b class="down">오늘</b>' : n <= 7 ? `<b class="down">D-${n}</b>` : `D-${n}`; };
    const rows = data.unlocks.map(u => `<tr class="${u.d < today ? 'muted' : ''}" data-c="${u.c}"><td class="num">${U.dateLabel(u.d)}</td><td class="num">${dl(u)}</td><td class="name-cell">${nameOf(u)}</td>
      <td><small>${U.esc(u.k)}</small></td><td class="num">${shK(u.sh)}</td><td class="num">${pctP(u.pct)}</td><td class="num">${u.val != null ? U.eok(u.val) : '–'}</td>
      <td class="num">${u.days != null ? `<b class="${u.days >= 5 ? 'down' : ''}">${u.days}배</b>` : '–'}</td><td><small>${who(u)}</small></td><td class="num">${pctB(u.ret)}</td></tr>`).join('');
    const soon = (lo, hi) => data.unlocks.filter(u => { const n = dday(u.d, today); return n >= lo && n <= hi && ((u.val || 0) >= 5 || (u.pct || 0) >= 0.01); });
    const strip = (t, xs) => `<div class="card ipo-card"><h3>${t} <small>${xs.length}건 · 5억↑ 또는 상장 주식 1%↑</small></h3>${xs.length ? `<ul class="ipo-chg">${xs.map(u => `<li><small>${md(u.d)}</small><span><b>${U.esc(u.n)}</b> ${U.esc(u.k)} · ${shK(u.sh)} (${pctP(u.pct)}) · <b>${U.eok(u.val)}</b> · 20일 평균 거래대금의 <b>${u.days ?? '–'}배</b>${u.who ? `<br><small>${u.who.slice(0, 3).map(w => `${U.esc(w.n)} ${shK(w.sh)}${w.avg ? ` 평단 ${won(w.avg)}(${w.mult.toFixed(1)}배)` : ''}`).join(' · ')}</small>` : ''}</span></li>`).join('')}</ul>` : '<p class="muted small">없음</p>'}</div>`;
    $('unlock').innerHTML = `<div class="ipo-two">${strip('내일·모레 풀림 (D-1~2)', soon(1, 2))}${strip('일주일 안 (D-3~7)', soon(3, 7))}</div><div class="card ipo-card"><h3>보호예수·기관 확약 해제 <small>지난 7일 ~ 앞으로 120일 · 신고서 유통 사다리(기관 확약 배정 전) + 실적보고서 기관 확약 배정 · 주말이면 다음 평일</small></h3>
      <div class="tbl-wrap"><table class="tbl ipo-tbl" data-nosort><thead><tr><th class="num">날짜</th><th class="num">남은 날</th><th>종목</th><th>무엇</th><th class="num">풀리는 주식</th><th class="num">상장 주식 대비</th>
      <th class="num">지금 주가로</th><th class="num" title="풀리는 금액 ÷ 20일 평균 거래대금">20일 평균 거래대금의</th><th>주요 주주 (평단 대비)</th><th class="num">공모가 대비</th></tr></thead><tbody>${rows || '<tr><td class="muted">없음</td></tr>'}</tbody></table></div>
      <p class="ipo-note">신고서 사다리의 '상장 N개월 뒤' 물량에는 기관 확약분이 섞여 있을 수 있어(사다리는 확약 배정 전 기준) 두 줄을 더하면 겹칠 수 있다.</p></div>`;
    $('unlock').querySelector('tbody').onclick = e => { const tr = e.target.closest('tr[data-c]'); if (tr && !e.target.closest('a')) location.href = `listed.html?s=${tr.dataset.c}`; };
  }

  // 연휴를 빼고도 오래된 값이면 그렇다고 적는다 (원천이 끊겨 열흘 가까이 옛 값이 최신처럼 보인 적이 있다)
  const etfAsof = d => !d ? '' : U.esc(d) + (dday(data.today, d) > 7 ? ` <span class="ipo-k bad">${dday(data.today, d)}일 전 자료</span>` : '');

  function renderEtf() {
    const xs = data.listed.filter(x => x.etf && (x.etf.n || x.etf.peer.length)).sort((a, b) => (b.etf.val || 0) - (a.etf.val || 0) || b.etf.peer.length - a.etf.peer.length);
    $('etf').innerHTML = `<div class="card ipo-card"><h3>ETF 편입 <small>운용사 PDF ${etfAsof(data.etf_asof)} · 처음 본 날은 2026-10-16 부터 쌓인 자료 기준 · 후보 = 신고서 유사기업을 2곳 넘게 담은 ETF(확률 아님)</small></h3>
      <div class="tbl-wrap"><table class="tbl ipo-tbl" data-nosort><thead><tr><th>종목</th><th class="num">담은 ETF</th><th class="num">보유 금액</th><th class="num">처음 본 날</th><th>담은 ETF (비중)</th><th>유사기업을 담은 ETF (유사기업 수)</th></tr></thead>
      <tbody>${xs.map(x => `<tr data-c="${x.c}"><td class="name-cell">${nameOf(x)}</td><td class="num">${x.etf.n || '<span class="muted">0</span>'}</td><td class="num">${x.etf.n ? U.eok(x.etf.val) : '–'}</td>
        <td class="num">${md(x.etf.first)}</td><td><small>${x.etf.top.slice(0, 3).map(h => `${U.esc(h.n)} ${h.wt.toFixed(2)}%`).join(' · ') || '–'}</small></td>
        <td><small>${x.etf.peer.slice(0, 3).map(p => `${p.held ? '<b>✓</b> ' : ''}${U.esc(p.n)} (${p.k}/${x.etf.peer_n})`).join(' · ') || '–'}</small></td></tr>`).join('') || '<tr><td class="muted">없음</td></tr>'}</tbody></table></div>
      <p class="ipo-note">✓ = 이미 이 종목도 담은 ETF. 테마·액티브 ETF 편입 규칙은 운용사마다 달라 확률로 바꾸지 않는다.</p></div>`;
    $('etf').querySelector('tbody').onclick = e => { const tr = e.target.closest('tr[data-c]'); if (tr && !e.target.closest('a')) location.href = `listed.html?s=${tr.dataset.c}`; };
  }

  function renderFlows() {
    const xs = data.listed.filter(x => x.flow).sort((a, b) => b.ld.localeCompare(a.ld));
    const ks = [['frgn', '외국인'], ['org', '기관'], ['trust', '투신'], ['pef', '사모'], ['pension', '연기금'], ['corp', '기타법인'], ['ind', '개인']];
    $('flows').innerHTML = `<div class="card ipo-card"><h3>상장 후 누적 순매수 <small>억원 · KIS 투자자별 순매수 거래대금 · ${xs.length}/${data.listed.length}종목 · '일부' = 상장일부터 다 채우지 못함(KIS 는 15:40 뒤에만 열려 저녁 회차에 채운다)</small></h3>
      <div class="tbl-wrap"><table class="tbl ipo-tbl" data-nosort><thead><tr><th>종목</th><th class="num">상장일</th><th class="num">기간</th>${ks.map(([, l]) => `<th class="num">${l}</th>`).join('')}<th class="num">최근 5일 외국인·기관</th></tr></thead>
      <tbody>${xs.map(x => `<tr data-c="${x.c}"><td class="name-cell">${nameOf(x)}</td><td class="num">${md(x.ld)}</td><td class="num"><small>${md(x.flow.from)}~${md(x.flow.to)}${x.flow.full ? '' : ' 일부'}</small></td>
        ${ks.map(([k]) => `<td class="num">${eokS(x.flow.cum[k])}</td>`).join('')}<td class="num">${eokS(x.flow.last5.frgn)} · ${eokS(x.flow.last5.org)}</td></tr>`).join('')}</tbody></table></div></div>`;
    $('flows').querySelector('tbody').onclick = e => { const tr = e.target.closest('tr[data-c]'); if (tr && !e.target.closest('a')) location.href = `listed.html?s=${tr.dataset.c}`; };
  }

  // 종목 상세의 수급·편입 칸: 누적 순매수 선(외국인·기관·개인) + 해제일 표시, 특례 레이스, ETF
  function flowChart(f, unl) {
    const W = 640, H = 150, P = 6;
    const ks = ['frgn', 'org', 'ind'], col = { frgn: 'var(--accent)', org: '#8b5cf6', ind: 'var(--muted)' };
    const all = ks.flatMap(k => f.ser[k]).concat([0]);
    const lo = Math.min(...all), hi = Math.max(...all), n = f.ser.d.length;
    if (n < 2) return '';
    const X = i => P + i / (n - 1) * (W - 2 * P), Y = v => H - P - (hi > lo ? (v - lo) / (hi - lo) : 0.5) * (H - 2 * P);
    const xOf = d => { let i = f.ser.d.findIndex(z => z >= d); return i < 0 ? null : X(i); };
    const marks = (unl || []).map(u => { const x = xOf(u.d); return x == null ? '' : `<line x1="${x}" x2="${x}" y1="${P}" y2="${H - P}" stroke="var(--line)" stroke-dasharray="3 3"><title>${U.esc(u.d)} 해제</title></line>`; }).join('');
    return `<svg width="100%" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" style="max-width:${W}px;height:${H}px">
      <line x1="${P}" x2="${W - P}" y1="${Y(0)}" y2="${Y(0)}" stroke="var(--line)"/>${marks}
      ${ks.map(k => `<polyline fill="none" stroke="${col[k]}" stroke-width="1.6" points="${f.ser[k].map((v, i) => `${X(i).toFixed(1)},${Y(v).toFixed(1)}`).join(' ')}"/>`).join('')}</svg>
      <p class="ipo-note">${ks.map(k => `<b style="color:${col[k]}">━</b> ${RCOLS[k]} ${eokS(f.cum[k])}`).join(' · ')} · 점선 = 지난 해제일 · ${md(f.from)}~${md(f.to)}${f.full ? '' : ' (상장일부터 다 채우지 못함)'}</p>`;
  }

  function flowHtml(x) {
    const out = [];
    if (x.race) out.push(`<h4>지수 특례 레이스 <small>${U.esc(x.race.index)} · 유동시총은 1 − 최대주주 등 지분으로 근사</small></h4>
      <div class="tbl-wrap"><table class="tbl" data-nosort><thead><tr><th class="num">경과</th><th class="num">일평균 시총</th><th class="num">순위 / 문턱</th><th class="num">유동시총 / 필요</th><th class="num">편입일</th><th class="num">예상 유입</th><th>정기변경</th></tr></thead>
      <tbody><tr>${raceCells(x.race)}</tr></tbody></table></div>`);
    if (x.flow) {
      const unl = ((x.doc || {}).ladder || []).filter(r => r.n && r.add > 0).concat((x.doc || {}).lock || []);
      out.push(`<h4>상장 후 누적 순매수 <small>억원 · KIS</small></h4>${flowChart(x.flow, unl)}
        <div class="ipo-eq">${[['trust', '투신'], ['pef', '사모'], ['pension', '연기금'], ['sec', '금융투자'], ['ins', '보험'], ['bank', '은행'], ['corp', '기타법인']].map(([k, l]) => `${l} ${eokS(x.flow.cum[k])}`).join(' · ')}</div>`);
    } else out.push('<h4>상장 후 누적 순매수</h4><p class="ipo-note">아직 수급 자료 없음 — KIS 는 15:40 뒤에 열려 저녁 회차(18:30·21:20)에 채운다.</p>');
    if (x.etf) out.push(`<h4>ETF <small>운용사 PDF ${U.esc(x.etf.asof)}</small></h4>
      <div class="ipo-eq">${x.etf.n ? `담은 ETF ${x.etf.n}개 · 보유 ${U.eok(x.etf.val)} · 처음 본 날 ${md(x.etf.first)}<br>${x.etf.top.map(h => `${U.esc(h.n)} ${h.wt.toFixed(2)}% (${U.eok(h.val)})`).join(' · ')}` : '아직 담은 ETF 없음'}
      ${x.etf.peer.length ? `<br><span class="muted">유사기업(${x.etf.peer_n}곳)을 담은 ETF:</span> ${x.etf.peer.map(p => `${p.held ? '<b>✓</b> ' : ''}${U.esc(p.n)} ${p.k}곳`).join(' · ')}` : ''}</div>`);
    return out.join('');
  }

  // ---------- 오늘 ----------
  function renderKpis() {
    const s = data.stats, pl = data.pipeline.filter(x => x.stage !== '철회');
    const live = pl.filter(x => x.si >= 2).length, rv = pl.filter(x => x.si < 2).length;
    const rets = data.listed.map(ret).filter(v => v != null).sort((a, b) => a - b);
    const medR = rets.length ? rets[Math.floor(rets.length / 2)] : null;
    const up = rets.filter(v => v > 0).length;
    $('kpis').innerHTML = `<div class="ipo-kpis">
      <div class="card"><span>최근 1년 일반 IPO</span><b>${s.n}개</b><small>스팩·합병·이전상장 제외</small></div>
      <div class="card"><span>공모가 대비 (중앙값)</span><b class="${U.cls(medR)}">${U.pct(medR)}</b><small>지금 시세 기준</small></div>
      <div class="card"><span>공모가 위</span><b>${up}/${rets.length}</b><small>${rets.length ? Math.round(up / rets.length * 100) : 0}%</small></div>
      <div class="card"><span>첫날 종가 (중앙값)</span><b class="${U.cls(s.fret_med)}">${U.pct(s.fret_med)}</b><small>공모가 대비</small></div>
      <div class="card"><span>공모 진행 중</span><b>${live}곳</b><small>신고서 제출 ~ 상장 대기</small></div>
      <div class="card"><span>예심 중·승인</span><b>${rv}곳</b><small>일반 신규상장</small></div>
    </div>`;
  }

  function renderCal() {
    const by = {};
    for (const e of data.calendar) (by[e.d] = by[e.d] || []).push(e);
    const days = Object.keys(by).sort();
    const today = data.today;
    const ev = e => {
      const extra = e.k === '수요예측' || e.k === '청약' ? (e.to && e.to !== e.d ? ` <small class="muted">~${md(e.to)}</small>` : '')
        : e.k === '상장' && e.price ? ` <small class="muted">${won(e.price)}</small>`
        : e.k === '해제' ? ` <small class="muted">${U.esc(e.what || '')}${e.val ? ` ${U.eok(e.val)}` : ''}</small>`
        : e.k === '지수 편입' ? ` <small class="muted">${U.esc(e.what || '')}${e.val ? ` 예상 ${U.eok(e.val)}` : ''}</small>` : '';
      return `<span class="ipo-ev"><i class="ipo-k ${e.k.split(' ')[0]}">${U.esc(e.k)}</i>${U.esc(e.n)}${extra}</span>`;
    };
    const rows = days.map(d => `<div class="d ${d === today ? 'today' : ''}">${U.dateLabel(d)}${d === today ? ' 오늘' : ''}</div><div>${by[d].map(ev).join('')}</div>`).join('');
    $('cal').innerHTML = `<div class="ipo-two"><div class="card ipo-card"><h3>일정 <small>지난 7일 ~ 앞으로 30일 · KIND 공모기업 현황·예심 결과</small></h3>
      ${rows ? `<div class="ipo-cal">${rows}</div>` : '<p class="muted small">일정 없음</p>'}</div><div id="changes-in"></div></div>`;
  }

  function renderChanges() {
    const box = $('changes-in') || $('changes');
    const KC = { review: '예심', price: '공모가', listing: '상장', filing: '신고서' };
    const li = data.changes.map(c => `<li><small>${md(c.d)}</small><i class="ipo-k ${c.k === 'listing' ? '상장' : /철회/.test(c.t) ? '철회' : ''}">${KC[c.k] || c.k}</i><span><b>${U.esc(c.n)}</b> ${U.esc(c.t)}</span></li>`).join('');
    box.innerHTML = `<div class="card ipo-card"><h3>바뀐 것 <small>최근 14일 · 처음 모은 날(기준)의 것은 빼고</small></h3>
      ${li ? `<ul class="ipo-chg">${li}</ul>` : '<p class="muted small">아직 없음 — 다음 수집부터 새 예심·공모가 확정·신고서·상장이 여기에 쌓인다.</p>'}</div>`;
    if ($('changes') && box !== $('changes')) $('changes').innerHTML = '';
  }

  // ---------- 4단계: 목표 시총 칸 (계산은 target.js) ----------
  const tgCtx = pipe => ({ today: data.today, a_med: data.target?.a_med, a_p25: data.target?.a_p25, year1: data.target?.year1, pipe });
  function tgCell(x) {
    const v = Target.value(x);
    if (!v) return `<span class="muted" title="${U.esc((x.tg?.note || []).join(' · '))}">${x.tg?.model && !x.tg.inp ? U.esc(x.tg.model) : '–'}</span>`;
    if (v.na) return '<small class="down" title="' + U.esc(v.na) + '">이익 미달</small>';
    return `${eok(v.base)} ${v.up != null ? `<b class="${U.cls(v.up)}">${U.pct(v.up, 0)}</b>` : ''}${v.custom ? ' <small title="이 브라우저에서 칸을 바꾼 값">*</small>' : ''}`;
  }
  function porCell(x) {
    const p = x.tg?.por1;
    if (!p || p.op == null) return '<span class="muted">–</span>';
    const mc = x.mc ?? x.tg.mc;
    return p.op > 0 && mc ? `${(mc / p.op).toFixed(1)}배 <small>${typeof p.y === 'number' ? `${String(p.y).slice(2)}E` : 'LTM'}</small>` : '<small class="muted">적자</small>';
  }

  function listedRows(xs, compact) {
    return xs.map(x => {
      const r = ret(x);
      return `<tr data-c="${x.c}" class="${st.s === x.c ? 'on' : ''}">
        <td class="name-cell">${nameOf(x)} <small>${MK[x.mk] || ''}</small></td>
        <td><small>${U.esc(x.sec)}</small></td>
        <td class="num">${md(x.ld)} <small>${x.td}일</small></td>
        <td class="num">${eok(x.omc)} → <b>${eok(x.mc)}</b></td>
        <td class="num">${pctB(r)}</td>
        <td class="num">${pctB(x.fret)}</td>
        ${compact ? '' : `<td class="num">${ratio(x.inst)}</td><td class="num">${ratio(x.sub)}</td><td class="num">${commitCell(x)}</td><td class="num">${pctP(x.float)}</td>`}
        <td>${bpos(x.bpos)}</td>
        ${compact ? '' : `<td class="num">${eok(x.fair_mc)}${x.fair_mc && x.mc ? ` <small>${(x.mc / x.fair_mc * 100).toFixed(0)}%</small>` : ''}</td>
        <td class="num">${tgCell(x)}</td><td class="num">${porCell(x)}</td>`}
        <td class="num">${rankCell(x)}</td>
        <td>${spark(x.spark, x.omc)}</td>
      </tr>`;
    }).join('');
  }

  function renderRecent() {
    const cut = new Date(Date.now() - 45 * 864e5).toISOString().slice(0, 10);
    const xs = data.listed.filter(x => x.ld >= cut);
    $('recent').innerHTML = `<div class="card ipo-card"><h3>최근 상장 <small>45일 · 상장 15거래일 안이면 시총 순위 옆에 경과일(지수 특례 심사 기간)</small></h3>
      <div class="tbl-wrap"><table class="tbl ipo-tbl" data-nosort><thead><tr><th>종목</th><th>섹터</th><th class="num">상장일</th><th class="num">공모 → 지금 시총</th>
      <th class="num">공모가 대비</th><th class="num">첫날</th><th>밴드</th><th class="num">시장 내 순위</th><th>시총 흐름</th></tr></thead>
      <tbody>${listedRows(xs, true) || '<tr><td class="muted">없음</td></tr>'}</tbody></table></div>
      <p class="ipo-note">시총 흐름의 점선 = 공모 시총. 줄을 누르면 '상장 1년' 탭에서 상세가 열린다.</p></div>`;
    $('recent').querySelector('tbody').onclick = e => {
      if (e.target.closest('a')) return;
      const tr = e.target.closest('tr[data-c]');
      if (tr) location.href = `listed.html?s=${tr.dataset.c}`;
    };
  }

  function renderSectors() {
    const rows = data.sectors.map(s => `<tr><td><button class="linkish" data-sec="${U.esc(s.sec)}">${U.esc(s.sec)}</button></td><td class="num">${s.n}</td>
      <td class="num">${U.eok(s.amt)}</td><td class="num">${pctB(s.fret)}</td><td class="num">${pctB(s.ret)}</td><td class="num">${s.up}/${s.n}</td><td class="num">${U.eok(s.mc)}</td></tr>`).join('');
    $('sectors').innerHTML = `<div class="card ipo-card"><h3>섹터 <small>최근 1년 · 섹터는 KIND 주요제품·업종 키워드로 붙인 1차 분류(sector_map.json)</small></h3>
      <div class="tbl-wrap"><table class="tbl" data-nosort><thead><tr><th>섹터</th><th class="num">개수</th><th class="num">공모 금액</th><th class="num">첫날 (중앙값)</th>
      <th class="num">공모가 대비 (중앙값)</th><th class="num">공모가 위</th><th class="num">지금 시총 합</th></tr></thead><tbody>${rows}</tbody></table></div></div>`;
    $('sectors').onclick = e => { const b = e.target.closest('[data-sec]'); if (b) location.href = `listed.html?sec=${encodeURIComponent(b.dataset.sec)}`; };
  }

  // ---------- 상장 1년 ----------
  const COLS = [['n', '종목'], ['sec', '섹터'], ['ld', '상장일'], ['mc', '공모 → 지금 시총'], ['ret', '공모가 대비'], ['fret', '첫날'], ['inst', '기관 경쟁률'],
    ['sub', '청약 경쟁률'], ['commit', '확약'], ['float', '상장일 유통'], ['bpos', '밴드'], ['fair_mc', '주관사 평가 시총'], ['tgt', '목표 시총 · 여력'], ['por', 'POR'], ['rank', '시장 내 순위'], ['', '시총 흐름']];
  const TIPS = { inst: '수요예측 신청 수량 ÷ 기관 배정 주식수 ([발행조건확정] 신고서로 계산)', commit: '앞 숫자 = 수요예측 신청 수량 중 의무보유 확약 비율(국내와 외국 기관 전체, 신고서). 작은 글씨 배정 = 기관이 실제 배정받은 수량 중 확약 비율(증권발행실적보고서). 정렬은 신청 기준',
    float: '상장일 유통가능 주식 ÷ 상장 주식 (KIND, 없으면 신고서의 주주별 매각제한 표)', fair_mc: '신고서 할인 전 주당 평가가액 × 공모 후 주식수. 옆 % = 지금 시총 ÷ 이 값',
    rank: '시장(코스피·코스닥) 보통주 시총 순위. 지수 신규상장 특례 문턱: 코스피200 50위 · 코스닥150 30위',
    tgt: '기본 목표(12개월) = 지금 유사기업 PER × 신고서 추정 이익 × 달성률 (실적 기준 회사는 최근 4개 분기 이익). 옆 % = 지금 시총 대비 여력. * = 이 브라우저에서 칸을 바꾼 값',
    por: 'POR = 지금 시총 ÷ 영업이익 — 내년 추정 영업이익 × 달성률, 없으면 최근 4개 분기' };

  function renderFilters() {
    const secs = [...new Set(data.listed.map(x => x.sec))].sort();
    const el = $('filters');
    el.innerHTML = `<div class="frow">
      ${pg.seg('mk', [['all', '전체'], ['KOSPI', '코스피'], ['KOSDAQ', '코스닥']])}
      ${has('table') ? `<select data-sel="sec"><option value="all">섹터 전체</option>${secs.map(s => `<option ${st.sec === s ? 'selected' : ''}>${U.esc(s)}</option>`).join('')}</select>
      <input type="search" data-q="q" placeholder="종목·주관사·제품 검색" value="${U.esc(st.q)}">` : ''}
    </div>`;
    if (!el.dataset.bound) { pg.bind(el); el.dataset.bound = '1'; }
  }

  function sortVal(x, k) {
    if (k === 'ret') return ret(x);
    if (k === 'bpos') return { '상단 초과': 4, '상단': 3, '밴드 안': 2, '하단': 1, '하단 미만': 0 }[x.bpos] ?? null;
    if (k === 'tgt') return Target.value(x)?.up ?? null;
    if (k === 'por') { const p = x.tg?.por1, mc = x.mc ?? x.tg?.mc; return p && p.op > 0 && mc ? mc / p.op : null; }
    return x[k];
  }

  function renderTable() {
    const q = st.q.trim().toLowerCase();
    let xs = data.listed.filter(x => (st.mk === 'all' || x.mk === st.mk) && (st.sec === 'all' || x.sec === st.sec)
      && (!q || [x.n, x.uw, x.prod, x.ind, x.sec].join(' ').toLowerCase().includes(q)));
    const k = st.sort, dir = st.dir === 'asc' ? 1 : -1;
    xs = xs.slice().sort((a, b) => {
      const va = sortVal(a, k), vb = sortVal(b, k);
      if (va == null && vb == null) return 0;
      if (va == null) return 1;
      if (vb == null) return -1;
      return (va > vb ? 1 : va < vb ? -1 : 0) * dir;
    });
    const head = COLS.map(([c, l]) => `<th class="${c && !['n', 'sec', 'bpos'].includes(c) ? 'num ' : ''}${c ? 'sortable' : ''}${st.sort === c ? ' on' : ''}" ${c ? `data-sort="${c}"` : ''} title="${TIPS[c] || ''}">${l}${st.sort === c ? (st.dir === 'asc' ? ' ▲' : ' ▼') : ''}</th>`).join('');
    $('table').innerHTML = `<div class="card tbl-wrap"><table class="tbl ipo-tbl" data-nosort><thead><tr>${head}</tr></thead><tbody>${listedRows(xs) || '<tr><td class="muted">없음</td></tr>'}</tbody></table>
      <p class="ipo-note" style="padding:0 20px 12px">${xs.length}종목 · 기관 경쟁률·확약은 신고서([발행조건확정])를 읽은 종목만(${data.stats.with_book}/${data.stats.n}), 주관사 식은 ${data.stats.with_formula}/${data.stats.n}.
      시총 흐름의 점선 = 공모 시총. 시세 ${U.esc(data.price_date || '')} 기준(장중이면 지금 시세).</p></div>`;
    const t = $('table');
    t.querySelector('thead').onclick = e => {
      const th = e.target.closest('th[data-sort]');
      if (!th) return;
      const c = th.dataset.sort;
      pg.set(st.sort === c ? { dir: st.dir === 'asc' ? 'desc' : 'asc' } : { sort: c, dir: ['n', 'sec'].includes(c) ? 'asc' : 'desc' });
    };
    t.querySelector('tbody').onclick = e => {
      if (e.target.closest('a')) return;
      const tr = e.target.closest('tr[data-c]');
      if (tr) pg.set({ s: st.s === tr.dataset.c ? '' : tr.dataset.c });
    };
  }

  function renderListedDetail() {
    const box = $('detail');
    const x = data.listed.find(y => y.c === st.s);
    if (!x) { box.innerHTML = ''; return; }
    const r = ret(x);
    box.innerHTML = `<div class="card ipo-detail" id="detail-card">
      <h3>${nameOf(x)} <small>${MK[x.mk] || ''} · ${U.esc(x.sec)} · ${U.esc(x.ind || '')} · ${U.esc(x.prod || '')}</small></h3>
      <dl class="ipo-dl">
        <div><dt>상장일</dt><dd>${U.esc(x.ld)} <small class="muted">${x.td}거래일째</small></dd></div>
        <div><dt>주관사</dt><dd>${U.esc(x.uw || '–')}</dd></div>
        <div><dt>공모가 · 공모 금액</dt><dd>${won(x.price)} · ${eok(x.amt)}</dd></div>
        <div><dt>구주매출 비중</dt><dd>${pctP(x.old)}</dd></div>
        <div><dt>공모 시총</dt><dd>${eok(x.omc)}</dd></div>
        <div><dt>첫날 시총</dt><dd>${eok(x.fmc)} ${pctB(x.fret)}</dd></div>
        <div><dt>지금 시총</dt><dd>${eok(x.mc)} ${pctB(r)} <small class="muted">${won(x.p)}</small></dd></div>
        <div><dt>시장 내 시총 순위</dt><dd>${rankCell(x)}</dd></div>
        <div><dt>수요예측</dt><dd>${x.nbb ? `${Math.round(x.nbb).toLocaleString('ko-KR')}건 · ` : ''}${ratio(x.inst)}</dd></div>
        <div><dt>의무보유 확약 <small>신청 수량 기준, 배정 수량 기준</small></dt><dd>${commitText(x)}</dd></div>
        <div><dt>청약 경쟁률</dt><dd>${ratio(x.sub)}</dd></div>
        <div><dt>상장일 유통 가능</dt><dd>${pctP(x.float)} <small class="muted">${x.float_src || ''}</small>${x.float_net != null ? ` <small class="muted">확약 배정을 빼면 ${pctP(x.float_net)}</small>` : ''}${chk(x.float_chk, '신고서의 표와 문장이 서로 다른 값을 적고 있다')}</dd></div>
      </dl>
      <h4>주관사 공모가 식 <small>신고서 '공모가 산정 요약표' 숫자 그대로</small></h4>
      ${formulaHtml(x.fm, x.sh, x.p, x.mc)}
      ${Target.html(x, tgCtx(false))}
      ${flowHtml(x)}
      ${docHtml(x)}
    </div>`;
    Target.bind(box, x, tgCtx(false), () => has('table') && renderTable());
  }

  // ---------- 파이프라인 ----------
  function chip(x) {
    const dates = x.stage === '예심 청구' ? `청구 ${md(x.req)}` : x.stage === '예심 승인' ? `승인 ${md(x.approved)} · 효력 ~${md(x.expire)}`
      : (x.stage === '수요예측' || x.stage === '신고서 제출') && x.bb ? `수요예측 ${md(x.bb[0])}~${md(x.bb[1])}`
        : x.stage === '신고서 제출' ? `신고서 ${md(x.filed)}${x.subs ? ` · 청약 예정 ${md(x.subs[0])}~${md(x.subs[1])}` : ''}`
        : x.stage === '공모가 확정' || x.stage === '청약' ? `청약 ${x.subs ? `${md(x.subs[0])}~${md(x.subs[1])}` : '–'}` : `상장 ${md(x.ld)}`;
    const mc = x.mc_fixed ? `확정 시총 ${U.eok(x.mc_fixed)}` : x.mc_band ? `밴드 시총 ${U.eok(x.mc_band[0])}~${U.eok(x.mc_band[1])}` : '';
    return `<button class="ipo-chip ${st.s === x.n ? 'on' : ''}" data-n="${U.esc(x.n)}"><b>${U.esc(x.n)}</b>
      <small>${dates}</small>${mc ? `<small>${mc}</small>` : ''}${x.inst ? `<small>기관 ${ratio(x.inst)}, 확약 ${x.commit_chk ? '확인 필요' : pctP(x.commit)}</small>` : ''}
      <small class="muted">${U.esc((x.uw || '').replace(/주식회사|\(주\)/g, '').trim())}</small></button>`;
  }

  function renderBoard() {
    const live = data.pipeline.filter(x => x.stage !== '철회');
    $('board').innerHTML = `<div class="ipo-board">${STAGES.map(sg => {
      const xs = live.filter(x => x.stage === sg);
      return `<div class="ipo-col"><h4>${sg}<small>${xs.length}</small></h4>${xs.map(chip).join('') || '<p class="muted small" style="margin:6px 2px">없음</p>'}</div>`;
    }).join('')}</div>
    <p class="ipo-note">예심 단계는 KIND 상장예비심사(일반 신규상장, 스팩 제외), 신고서 이후는 KIND 공모기업 현황 + DART 증권신고서. 예심 승인 효력은 6개월.</p>`;
    $('board').onclick = e => { const b = e.target.closest('[data-n]'); if (b) pg.set({ s: st.s === b.dataset.n ? '' : b.dataset.n }); };
  }

  function renderPipeDetail() {
    const x = data.pipeline.find(y => y.n === st.s);
    if (!x) { $('detail').innerHTML = ''; return; }
    $('detail').innerHTML = `<div class="card ipo-detail" id="detail-card"><h3>${U.esc(x.n)} <small>${U.esc(x.stage)} · ${U.esc(x.uw || '')}</small></h3>
      <dl class="ipo-dl">
        <div><dt>예심 청구 · 결과</dt><dd>${md(x.req)} · ${U.esc(x.rv_status || '–')}${x.approved ? ` ${md(x.approved)}` : ''}</dd></div>
        <div><dt>신고서 제출</dt><dd>${md(x.filed)}</dd></div>
        <div><dt>수요예측</dt><dd>${x.bb ? `${md(x.bb[0])} ~ ${md(x.bb[1])}` : '–'}</dd></div>
        <div><dt>청약 · 상장</dt><dd>${x.subs ? `${md(x.subs[0])} ~ ${md(x.subs[1])}` : '–'} · ${md(x.ld)}</dd></div>
        <div><dt>밴드 시총</dt><dd>${x.mc_band ? `${U.eok(x.mc_band[0])} ~ ${U.eok(x.mc_band[1])}` : '–'}</dd></div>
        <div><dt>확정 공모가, 시총 <small>공모가 × 상장 예정 주식수</small></dt><dd>${x.price ? `${won(x.price)}, <b>${eok(x.mc_fixed)}</b>` : '–'}${x.sh ? ` <small class="muted" title="${U.esc(x.sh_src || '')}${x.mc_dil && x.mc_dil !== x.mc_fixed ? `. 주식매수선택권 같은 희석 주식까지 넣으면 ${U.eok(x.mc_dil)}` : ''}">${Math.round(x.sh).toLocaleString('ko-KR')}주</small>` : ''}${chk(x.sh_src && x.sh_src.includes('희석'), '신고서에서 상장 예정 주식수를 읽지 못해 공모가 산정표의 적용 주식수(희석 포함)로 대신 계산했다')}</dd></div>
        <div><dt>수요예측 결과 <small>확약은 신청 수량 기준</small></dt><dd>${x.nbb ? `${Math.round(x.nbb).toLocaleString('ko-KR')}건, ${ratio(x.inst)}, 확약 ${x.commit_chk ? '확인 필요' : pctP(x.commit)}` : '–'}</dd></div>
        <div><dt>상장일 유통 가능 <small>신고서, 기관 확약 배정 전</small></dt><dd>${pctP(x.float)} <small class="muted">${U.esc(x.float_src || '')}</small>${x.float_net != null ? ` <small class="muted">확약 배정을 빼면 ${pctP(x.float_net)}</small>` : ''}${chk(x.float_chk, '신고서의 표와 문장이 서로 다른 값을 적고 있다')}</dd></div>
      </dl>
      ${x.unknown && x.unknown.length ? `<p class="ipo-note">신고서에서 아직 확인하지 못한 값: ${x.unknown.map(U.esc).join(', ')}. 어림값으로 채우지 않고 비워 둔다.</p>` : ''}
      <h4>주관사 공모가 식</h4>${formulaHtml(x.fm, x.sh_dil || x.sh, null, null)}
      ${Target.html(x, tgCtx(true))}
      ${docHtml(x)}
      <p class="ipo-note">유통 가능 비율은 신고서의 주주별 매각제한 표(기관 확약 배정 전)라 상장 뒤 KIND 값(기관 확약 반영)보다 크게 나온다. 2026-12-01 대조에서 19쌍 중 15쌍이 5%p 넘게 컸다.</p></div>`;
    Target.bind($('detail'), x, tgCtx(true));
  }

  function renderWithdrawn() {
    const xs = data.pipeline.filter(x => x.stage === '철회');
    $('withdrawn').innerHTML = xs.length ? `<details class="card ipo-card"><summary class="ipo-h">철회·미승인 <small>${xs.length}곳 · 최근 400일 예심 청구 또는 신고서 기준</small></summary>
      <ul class="ipo-chg">${xs.map(x => `<li><small>${md(x.req || x.filed)}</small><span><b>${U.esc(x.n)}</b> ${U.esc(x.rv_status || '신고서 철회')} <small>${U.esc(x.uw || '')}</small></span></li>`).join('')}</ul></details>` : '';
  }

  // ---------- 목표 시총 탭 ----------
  const medOf = v => { const a = v.filter(z => z != null && !Number.isNaN(z)).sort((p, q) => p - q); return a.length ? a[Math.floor((a.length - 1) / 2)] + (a.length % 2 ? 0 : (a[a.length / 2] - a[a.length / 2 - 1]) / 2) : null; };
  function tgKind(x) {
    const t = x.tg;
    if (!t) return '없음';
    if (!t.inp) return '주관사 식만';
    return t.kind;
  }

  function renderTargetKpis() {
    const L = data.listed, T = data.target || {};
    const vs = L.map(x => ({ x, v: Target.value(x) })).filter(z => z.v && z.v.base != null && !z.v.na);
    const imp = L.filter(x => x.tg?.a_imp != null).map(x => x.tg.a_imp);
    const disc = L.filter(x => x.tg?.uw?.fair && x.mc).map(x => x.mc / x.tg.uw.fair);
    const ck = Target.check([...L, ...data.pipeline]);
    const only = L.filter(x => x.tg && !x.tg.inp).length;
    $('tkpis').innerHTML = `<div class="ipo-kpis">
      <div class="card"><span>목표 시총 계산</span><b>${vs.length}/${L.length}</b><small>주관사 식만 ${only}곳(EV/EBITDA·PBR·표 없음)</small></div>
      <div class="card"><span>기본 목표 여력 (중앙값)</span><b class="${U.cls(medOf(vs.map(z => z.v.up)))}">${U.pct(medOf(vs.map(z => z.v.up)), 0)}</b><small>지금 시총 대비</small></div>
      <div class="card"><span>시장이 믿는 달성률 (중앙값)</span><b>${imp.length ? `${(medOf(imp) * 100).toFixed(0)}%` : '–'}</b><small>추정 회사 ${imp.length}곳 · 지금 시총 ÷ 달성률 100% 목표</small></div>
      <div class="card"><span>지금 시총 ÷ 주관사 적정</span><b>${disc.length ? `${(medOf(disc) * 100).toFixed(0)}%` : '–'}</b><small>중앙값 · ${disc.length}곳 · 적정 = 할인 전</small></div>
      <div class="card"><span>달성률 기본값 (중앙값)</span><b>${T.a_med != null ? `${(T.a_med * 100).toFixed(0)}%` : '–'}</b><small>추정 회사 ${T.a_n}곳 · 과거 연차별 ${(T.hor?.by || []).map(b => `${b.label.replace('상장 ', '')} ${(b.med * 100).toFixed(0)}%`).join(' · ')}</small></div>
      <div class="card"><span>화면 계산 = 서버 계산</span><b class="${ck.ok === ck.n ? 'up' : 'down'}">${ck.ok}/${ck.n}</b><small>${ck.bad.length ? U.esc(ck.bad.join(', ')) : '처음 값으로 다시 계산해 대조'}</small></div>
    </div>`;
  }

  function tgRow(x, pipe) {
    const t = x.tg, v = Target.value(x), i = t?.inp || {};
    const ms = t?.ms || {};
    const mc = pipe ? t?.mc : x.mc;
    const href = pipe ? `pipeline.html?s=${encodeURIComponent(x.n)}#tg` : `listed.html?s=${encodeURIComponent(x.c)}#tg`;
    const sc = t?.scen;
    return `<tr data-href="${href}">
      <td class="name-cell"><a href="${href}">${U.esc(x.n)}</a> <small>${pipe ? U.esc(x.stage) : MK[x.mk] || ''}</small></td>
      <td><small>${U.esc(x.sec || '')}</small></td>
      <td><small>${U.esc(t?.model || '–')} · ${U.esc(tgKind(x))}${i.y ? ` ${i.y}E` : ''}</small></td>
      <td class="num">${eok(mc)}</td>
      <td class="num">${eok(t?.uw?.fair)}</td>
      <td class="num"><b>${v?.na ? '<small class="down">이익 미달</small>' : eok(v?.base)}</b>${v?.custom ? ' <small>*</small>' : ''}</td>
      <td class="num">${v && !v.na ? pctB(v.up, 0) : '<span class="muted">–</span>'}</td>
      <td class="num">${eok(v?.strict)}</td>
      <td class="num">${sc && !v?.custom ? `<small>${U.eok(sc.bear.cap)} ~ ${U.eok(sc.bull.cap)}</small>` : '<span class="muted">–</span>'}</td>
      <td class="num">${t?.a_imp != null ? `${(t.a_imp * 100).toFixed(0)}%` : '<span class="muted">–</span>'}</td>
      <td class="num" title="${U.esc(t?.a_src || '')}">${t?.kind === '추정' && i.a != null ? `${(i.a * 100).toFixed(0)}%${t.a_sample ? ' <small>표본</small>' : ''}` : '<span class="muted">–</span>'}</td>
      <td class="num">${ms.filing != null || i.m != null ? `<small>${ms.filing != null ? ms.filing.toFixed(1) : '–'} →</small> <b>${i.m != null ? i.m.toFixed(1) : '–'}배</b>` : '<span class="muted">–</span>'}</td>
      <td class="num">${pipe ? '' : porCell(x)}</td>
    </tr>`;
  }

  function renderTargetTables() {
    const kinds = [['all', '전체'], ['추정', '추정 이익'], ['실적', '실적 기준'], ['주관사 식만', '주관사 식만']];
    const keyOf = { up: x => Target.value(x)?.up, mc: x => x.mc, base: x => Target.value(x)?.base, imp: x => x.tg?.a_imp, a: x => x.tg?.inp?.a, n: x => x.n };
    const dir = st.td === 'asc' ? 1 : -1;
    const srt = xs => xs.slice().sort((a, b) => {
      const f = keyOf[st.ts] || keyOf.up, va = f(a), vb = f(b);
      if (va == null && vb == null) return 0;
      if (va == null) return 1;
      if (vb == null) return -1;
      return (va > vb ? 1 : va < vb ? -1 : 0) * dir;
    });
    const L = srt(data.listed.filter(x => st.tk === 'all' || tgKind(x) === st.tk));
    const th = (k, l, cls = 'num') => `<th class="${cls}${k ? ' sortable' : ''}${st.ts === k ? ' on' : ''}" ${k ? `data-ts="${k}"` : ''}>${l}${st.ts === k ? (st.td === 'asc' ? ' ▲' : ' ▼') : ''}</th>`;
    const head = pipe => `<tr>${th('n', '종목', '')}<th>섹터</th><th>방식</th>${th('mc', pipe ? '밴드 상단·확정 시총' : '지금 시총')}<th class="num">주관사 적정</th>
      ${th('base', '기본 목표')}${th('up', pipe ? '밴드 대비' : '여력')}<th class="num">엄격</th><th class="num">Bear ~ Bull</th>${th('imp', '시장이 믿는 달성률')}${th('a', '달성률')}
      <th class="num">유사기업 배수 신고서 → 지금</th><th class="num">${pipe ? '' : 'POR'}</th></tr>`;
    $('tlist').innerHTML = `<div class="frow" id="tfilters">${pg.seg('tk', kinds)}</div>
      <div class="card tbl-wrap"><table class="tbl ipo-tbl" data-nosort><thead>${head(false)}</thead><tbody>${L.map(x => tgRow(x, false)).join('')}</tbody></table>
      <p class="ipo-note" style="padding:0 20px 12px">줄을 누르면 상장 1년 탭의 그 종목 '목표 시총' 칸(칸 조절)으로 간다. * = 이 브라우저에서 칸을 바꾼 값. 이익 미달 = 공모가에 쓴 해의 순이익이 적자로 나와 PER 목표가 0.</p></div>`;
    const P = srt(data.pipeline.filter(x => x.tg && x.stage !== '철회'));
    $('tpipe').innerHTML = P.length ? `<div class="card tbl-wrap"><h3 class="ipo-h" style="padding:14px 18px 0">상장 예정 <small>밴드 상단(확정되면 확정) 시총과 지금 잣대 · 실적이 아직 없어 달성률은 다른 IPO 중앙값</small></h3>
      <table class="tbl ipo-tbl" data-nosort><thead>${head(true)}</thead><tbody>${P.map(x => tgRow(x, true)).join('')}</tbody></table></div>` : '';
    pg.bind($('tfilters'));
    for (const id of ['tlist', 'tpipe']) {
      const el = $(id);
      el.querySelectorAll('thead').forEach(h => { h.onclick = e => {
        const t = e.target.closest('th[data-ts]');
        if (!t) return;
        const k = t.dataset.ts;
        pg.set(st.ts === k ? { td: st.td === 'asc' ? 'desc' : 'asc' } : { ts: k, td: k === 'n' ? 'asc' : 'desc' });
      }; });
      el.querySelectorAll('tbody').forEach(b => { b.onclick = e => {
        if (e.target.closest('a')) return;
        const tr = e.target.closest('tr[data-href]');
        if (tr) location.href = tr.dataset.href;
      }; });
    }
  }

  // 사후 통계(stats.py)의 과거 IPO 실제 달성률 — 달성률 기본값과 견줘 보라고
  function histAch(h) {
    if (!h || !h.by_off?.length) return '';
    const R = v => (v == null ? '–' : `${(v * 100).toFixed(0)}%`);
    return `<p class="ipo-note"><b>참고 — 과거 IPO 의 실제 달성률</b>(사후 통계 탭, ${h.last_fy}년 사업보고서까지): 공모가에 쓴 해 순이익 중앙값 <b>${R(h.calc.ni_med)}</b>(${h.calc.n_ni}곳) · 매출 ${R(h.calc.sales_med)}(${h.calc.n_sales}곳).
      상장 뒤 해마다: ${h.by_off.map(b => `${b.off ? `${b.off}년 뒤` : '상장한 해'} 순이익 ${R(b.ni_med)}(${b.n_ni}) · 매출 ${R(b.sales_med)}(${b.n_sales})`).join(' / ')}.
      기본값은 이 중 매출 달성률을 쓴다 — 순이익은 흑자 추정이 적자로 끝난 회사가 많아 곱하면 0 이 되므로 참고로만.</p>`;
  }

  function renderTargetMethod() {
    const T = data.target || {};
    $('tmethod').innerHTML = `<div class="card ipo-card"><h3>계산 방법 <small>docs/ipo-plan.md 6절 · target.py = target.js (같은 식)</small></h3>
      <div class="ipo-eq">
        <div><b>기본(12개월 목표)</b> = 유사기업 지금 PER × 이익 × 달성률 ÷ (1 + ${(T.d * 100).toFixed(0)}%)<sup>max(0, 그해 말까지 남은 해 − ${T.h}년)</sup></div>
        <div><b>엄격(지금 가치)</b> = 같은 값 ÷ (1 + 신고서 현가 할인율)<sup>그해 말까지 남은 해</sup> ÷ (1 + 희석) — 희석 = 주식매수선택권 등 잠재 주식 ÷ 상장 주식</div>
        <div><b>유사기업 지금 PER</b> = 신고서 최종 표의 회사 그대로 — 국내는 지금 시총 ÷ 최근 4개 분기 순이익(DART 분기·반기 보고서), 해외는 야후 trailing PER. 적자·100배 넘는 것은 빼고 평균(PSR 은 50배)</div>
        <div><b>이익</b> = 추정치로 공모가를 정한 회사는 신고서가 쓴 연도의 추정 순이익, 실적치 회사는 지금 최근 4개 분기 순이익(PSR 은 매출)</div>
        <div><b>달성률</b>(2026-12-01 과거 기준으로 낮춤) = 공모가에 쓴 해의 실적이 나왔고 그해 순이익 추정이 흑자면 그 순이익 달성률.
          아니면 과거 IPO(2022~)의 '상장 N년 뒤' 매출 달성률 중앙값(N = 공모가에 쓴 해 − 상장 연도: ${(T.hor?.by || []).map(b => `${b.label} ${(b.med * 100).toFixed(0)}%(${b.n}곳)`).join(' · ')})
          × 이 회사가 과거 같은 연차보다 얼마나 잘하는지(자기 매출 달성률 ÷ 과거 같은 연차 중앙값, 0.25~2배), 100% 상한. 올해 중간 실적은 작년 같은 기간 비중으로 계절을 맞춘다</div>
        <div><b>시나리오</b> Bear = PER 하위 25% · 과거 같은 연차 달성률 하위 25% / Bull = PER 상위 25% · 상위 25% (같은 배수, 100% 상한)</div>
        <div><b>시장이 믿는 달성률</b> = 지금 시총 ÷ (달성률 100% 일 때 기본 목표) — 지금 주가가 신고서 추정의 몇 %를 믿는지</div>
      </div>
      ${histAch(T.hist)}
      <p class="ipo-note">먼 해(2028~2030년) 추정일수록 과거 달성률이 낮아(상장 2년 뒤 이상 매출 중앙 ${(((T.hor?.by || []).slice(-1)[0] || {}).med * 100 || 0).toFixed(0)}%) 목표가 크게 깎인다. '시장이 믿는 달성률'과 견줘 보면 지금 주가가 과거 평균보다 추정을 더 믿는지 덜 믿는지 알 수 있다.
        EV/EBITDA·PBR 회사는 지금 배수를 다시 재지 않고 주관사 식만 보인다. 바이오 기술특례는 PER 식이 잘 맞지 않아 범스 바이오 rNPV 가 있으면 그것을 같이 보인다.</p></div>`;
  }

  // ---------- 공통 ----------
  function render(typing) {
    if (!data) return;
    if (has('filters') && has('table') && !typing) renderFilters();     // 파이프라인은 시장 구분이 없어 필터를 안 그린다
    if (has('kpis')) renderKpis();
    if (has('cal')) renderCal();
    if (has('changes')) renderChanges();
    if (has('recent')) renderRecent();
    if (has('sectors')) renderSectors();
    if (has('table')) { renderTable(); renderListedDetail(); }
    if (has('board')) { renderBoard(); renderPipeDetail(); renderWithdrawn(); }
    if (has('race')) { renderRace(); renderUnlock(); renderEtf(); renderFlows(); }
    if (has('tlist')) { renderTargetKpis(); renderTargetTables(); renderTargetMethod(); }
    if (!typing && st.s && $('detail-card')) $('detail-card').scrollIntoView({ block: 'nearest' });
  }

  async function load() {
    try {
      data = await U.json('data/ipo.json');
    } catch (e) {
      $('msg').textContent = `데이터를 못 읽었다: ${e.message} (python3 build.py)`;
      return;
    }
    $('msg').remove();
    $('asof').textContent = `빌드 ${U.timeLabel(data.asof)}`;
    $('foot').innerHTML = `<p class="muted small" style="text-align:center">출처: KIND(상장예비심사·공모기업 현황·신규상장·상장기업 상세) · DART(증권신고서·estkRs) · 시세는 범스보드(KRX·장중).
      범위: 국장 일반 IPO(스팩·스팩합병·이전상장·재상장 제외).</p>`;
    render();
    if (location.hash === '#tg' && $('tg')) $('tg').scrollIntoView({ block: 'start' });     // 목표 시총 탭에서 넘어온 경우
  }

  U.initTheme($('theme'));
  load();
})();
