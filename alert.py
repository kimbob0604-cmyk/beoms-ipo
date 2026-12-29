#!/usr/bin/env python3
"""@beomjun_ipo_bot 알림 (docs/ipo-plan.md 9절 5단계) — build.py 가 만든 public/data/ipo.json + db/ipo.db 'seen' 을 읽어 보낸다.

  python3 alert.py            # 안 보낸 알림 보내기 (run_daily.py 가 빌드 뒤에 부른다)
  python3 alert.py --dry      # 보내지 않고 글만 찍기 (보냈다고 적지도 않음)
  python3 alert.py setup      # 토큰을 .env 에 넣고 봇에게 /start 를 보낸 뒤 — 대화 번호를 찾아 .env 에 IPO_TG_CHAT 로 적는다
  python3 alert.py --test     # 시험 한 통

설정: 이 폴더 .env 의 IPO_TG_TOKEN · IPO_TG_CHAT (둘 다 있어야 보낸다. IPO_TG_ENABLED=0 이면 끔). 값은 사용자가 넣는다.
보내는 것
- 아침 브리프(하루 한 번, 첫 회차): 오늘 수요예측·청약·납입·상장, 내일 상장(D-1 — 공모 시총·경쟁률·확약·유통·목표)
- 보호예수·확약 해제 D-7·D-1(2026-12-03 사용자 요청): 풀리는 주식·상장 주식 대비·지금 주가로 금액·20일 평균 거래대금의 몇 배·주요 주주(평단·지금 몇 배).
  5억↑ 또는 상장 주식 1%↑ 만. D-7 = 7일 뒤, D-1 = 다음 영업일. 그날 첫 회차에 한 통
- 장 마감(평일 15:40 뒤 첫 회차, 보통 18:30): 최근 1년 상장 종목 전부의 오늘 등락률 — 상장 30거래일 안 먼저, 나머지는 등락률 순 (IPO_TG_DAILY=0 이면 끔)
- 그때그때: 증권신고서 제출·철회, 발행조건 확정(수요예측 결과 — 밴드 아래면 표시), 공모가 확정, 예심 승인·미승인·철회,
  지수 특례 문턱 근접(15거래일 안, 순위가 문턱의 1.3배 안) · 충족
같은 알림은 한 번만(db alert_sent). 처음 실행 때 이미 있던 것은 보내지 않고 '보낸 것'으로만 적는다(한꺼번에 쏟아지지 않게).
"""

import html
import json
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

import dart_ipo
import db

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'public' / 'data' / 'ipo.json'
ENV = ROOT / '.env'
LIMIT = 3900
SITE = 'https://kimbob0604-cmyk.github.io/beoms-ipo/'

SCHEMA = 'CREATE TABLE IF NOT EXISTS alert_sent (key TEXT PRIMARY KEY, sent_at TEXT, text TEXT)'


# ---------- 설정·전송 (컨슈머 bot.py 와 같은 방식) ----------
def _file() -> dict:
    out = {}
    if ENV.exists():
        for line in ENV.read_text(encoding='utf-8').splitlines():
            k, _, v = line.strip().partition('=')
            if k and not k.startswith('#'):
                out[k.strip()] = v.strip().strip('"\'')
    return out


def setting(name: str) -> str:
    return (os.environ.get(name) or _file().get(name) or '').strip()


def target():
    tok, chat = setting('IPO_TG_TOKEN'), setting('IPO_TG_CHAT')
    return tok, chat, bool(tok and chat) and setting('IPO_TG_ENABLED') != '0'


def why_off() -> str:
    """알림이 꺼진 까닭 한 줄 (값은 찍지 않는다)"""
    if not ENV.exists():
        return f'{ENV} 가 없다'
    try:
        ENV.read_text(encoding='utf-8')
    except OSError as e:
        return f'{ENV.name} 를 읽지 못함({type(e).__name__}) — 이 셸에서 비밀 파일 읽기가 막혀 있을 수 있다. 터미널이나 launchd 회차에서는 읽힌다'
    miss = [k for k in ('IPO_TG_TOKEN', 'IPO_TG_CHAT') if not setting(k)]
    if miss:
        return f"{' · '.join(miss)} 값이 없다" + (' — 봇에게 /start 를 보낸 뒤 python3 alert.py setup' if miss == ['IPO_TG_CHAT'] else '')
    if setting('IPO_TG_ENABLED') == '0':
        return 'IPO_TG_ENABLED=0 으로 꺼 둠'
    return '알 수 없음'


def chunks(text: str, limit: int = LIMIT) -> list:
    out, cur = [], ''
    for line in text.split('\n'):
        if len(cur) + len(line) + 1 > limit and cur:
            out.append(cur)
            cur = line
        else:
            cur = f'{cur}\n{line}' if cur else line
    if cur:
        out.append(cur)
    return out


def send(text: str, token: str, chat: str) -> None:
    for part in chunks(text):
        r = requests.post(f'https://api.telegram.org/bot{token}/sendMessage',
                          data={'chat_id': chat, 'text': part, 'parse_mode': 'HTML', 'disable_web_page_preview': 'true'}, timeout=20)
        if r.status_code != 200 or not r.json().get('ok'):
            raise RuntimeError(f'텔레그램 전송 실패 HTTP {r.status_code}: {r.text[:200]}')


def set_env(name: str, value: str) -> None:
    lines = ENV.read_text(encoding='utf-8').splitlines() if ENV.exists() else []
    out, done = [], False
    for line in lines:
        k = line.split('=', 1)[0].strip().lstrip('#').strip()
        if k == name:
            out.append(f'{name}={value}')
            done = True
        else:
            out.append(line)
    if not done:
        out.append(f'{name}={value}')
    ENV.write_text('\n'.join(out) + '\n', encoding='utf-8')


def setup() -> int:
    tok = setting('IPO_TG_TOKEN')
    if not tok:
        print('.env 에 IPO_TG_TOKEN 이 없다 — BotFather 에서 받은 @beomjun_ipo_bot 토큰을 IPO_TG_TOKEN=… 으로 넣고 다시')
        return 1
    me = requests.get(f'https://api.telegram.org/bot{tok}/getMe', timeout=20).json()
    if not me.get('ok'):
        print('토큰이 맞지 않다(getMe 실패)')
        return 1
    up = requests.get(f'https://api.telegram.org/bot{tok}/getUpdates', timeout=20).json().get('result') or []
    chats = [u.get('message', {}).get('chat', {}) for u in up if u.get('message')]
    if not chats:
        print(f"@{me['result'].get('username')} 에게 텔레그램에서 /start 를 먼저 보내고 다시 실행")
        return 1
    c = chats[-1]
    set_env('IPO_TG_CHAT', str(c['id']))
    print(f"IPO_TG_CHAT 을 .env 에 적었다 (대화: {c.get('title') or c.get('username') or c.get('first_name')})")
    return 0


# ---------- 글 ----------
E = html.escape


def eok(v):
    if v is None:
        return '–'
    return f'{v / 10000:,.1f}조' if abs(v) >= 10000 else f'{v:,.0f}억'


def pct(v, nd=0):
    return '–' if v is None else f'{v * 100:+.{nd}f}%'


def ratio(v):
    return '–' if v is None else f'{v:,.0f}:1' if v >= 100 else f'{v:.1f}:1'


def md(d):
    return f'{int(d[5:7])}/{int(d[8:10])}' if d else '–'


def next_bday(d: date, n: int = 1) -> date:
    while n:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d


def tg_line(x) -> str:
    """목표 시총 한 줄 (있으면)"""
    t = x.get('tg') or {}
    if t.get('na'):
        return '목표: 이익 미달(공모가에 쓴 해 순이익 적자)'
    if t.get('base') is None:
        return f"주관사 적정 {eok((t.get('uw') or {}).get('fair'))}" if (t.get('uw') or {}).get('fair') else ''
    i = t.get('inp') or {}
    up = f" ({pct(t['up'])})" if t.get('up') is not None else ''
    return (f"목표(12개월) <b>{eok(t['base'])}</b>{up} = {E(t['model'])} {i.get('m', 0):.1f}배 × {E(t.get('e_src') or '')} {eok(i.get('e'))}"
            + (f" × 달성률 {i['a'] * 100:.0f}%" if t.get('kind') == '추정' else '') + f" · 주관사 적정 {eok((t.get('uw') or {}).get('fair'))}")


def pipe_card(x, head: str) -> str:
    lines = [f"<b>[IPO] {head}</b> {E(x['n'])}" + (f" <i>{E(x['sec'])}</i>" if x.get('sec') else '')]
    if x.get('band'):
        lines.append(f"밴드 {x['band'][0]:,.0f}~{x['band'][1]:,.0f}원" + (f" · 밴드 시총 {eok(x['mc_band'][0])}~<b>{eok(x['mc_band'][1])}</b>" if x.get('mc_band') else ''))
    if x.get('price'):
        bp = ''
        if x.get('band'):
            lo, hi = x['band']
            bp = ' (밴드 위)' if x['price'] > hi else ' (상단)' if x['price'] == hi else ' (<b>밴드 하단 미만</b>)' if x['price'] < lo else ' (하단)' if x['price'] == lo else ' (밴드 안)'
        lines.append(f"확정 {x['price']:,.0f}원{bp} · 시총 <b>{eok(x.get('mc_fixed'))}</b>")
    if x.get('inst'):
        lines.append(f"기관 {ratio(x['inst'])}" + (f", 확약(신청 수량 기준) {x['commit'] * 100:.1f}%" if x.get('commit') is not None else '') + (f", {x['nbb']:,.0f}건" if x.get('nbb') else ''))
    dates = []
    if x.get('bb'):
        dates.append(f"수요예측 {md(x['bb'][0])}~{md(x['bb'][1])}")
    if x.get('subs'):
        dates.append(f"청약 {md(x['subs'][0])}~{md(x['subs'][1])}")
    if x.get('ld'):
        dates.append(f"상장 {md(x['ld'])}")
    if dates:
        lines.append(' · '.join(dates))
    t = tg_line(x)
    if t:
        lines.append(t)
    if x.get('uw'):
        lines.append(f"<i>{E(x['uw'])}</i>")
    return '\n'.join(lines)


def close_card(data, today: date) -> str:
    """장 마감: 종목별 오늘 등락률 · 시총 · 공모가 대비"""
    t = today.isoformat()
    xs = [x for x in data['listed'] if x.get('chd') == t and x.get('ch') is not None]
    if len(xs) < max(5, len(data['listed']) // 2):          # 오늘 시세가 아직 없다(휴장·수집 전)
        return ''
    pc = lambda v, b=5: (f"<b>{v:+.1f}%</b>" if abs(v) >= b else f"{v:+.1f}%")   # noqa: E731
    up = sum(1 for x in xs if x['ch'] > 0)
    dn = sum(1 for x in xs if x['ch'] < 0)
    chs = sorted(x['ch'] for x in xs)
    medv = chs[len(chs) // 2] if len(chs) % 2 else (chs[len(chs) // 2 - 1] + chs[len(chs) // 2]) / 2
    ix = data.get('index_chg') or {}
    idx = ' · '.join(f"{n} {ix[k]['ch']:+.2f}%" for k, n in (('KOSPI', '코스피'), ('KOSDAQ', '코스닥')) if (ix.get(k) or {}).get('d') == t)
    line = lambda x: (f"{pc(x['ch'])} {E(x['n'])} {eok(x.get('mc'))}"                                  # noqa: E731
                      + (f" · 공모가 {pct(x['ret'])}" if x.get('ret') is not None else ''))
    new = sorted([x for x in xs if (x.get('td') or 999) <= 30], key=lambda x: x['ld'], reverse=True)
    rest = sorted([x for x in xs if (x.get('td') or 999) > 30], key=lambda x: -x['ch'])
    lines = [f"<b>[IPO] {today.month}/{today.day} 마감 — 최근 1년 상장 {len(xs)}종목</b>",
             (f"{idx} · " if idx else '') + f"상승 {up} · 하락 {dn} · 중앙 {medv:+.1f}%"]
    if new:
        lines.append('\n<b>상장 30거래일 안</b>')
        lines += [line(x) + f" <i>{x['td']}일째</i>" for x in new]
    lines.append('\n<b>나머지 — 등락률 순</b>')
    lines += [line(x) for x in rest]
    lines.append(f'\n<a href="{SITE}listed.html">범스 IPO 상장 1년</a> · 굵게 = ±5% 넘게')
    return '\n'.join(lines)


DOW = '월화수목금토일'


def unlock_card(evs, data, head: str) -> str:
    """해제 알림 한 통 — 같은 날 같은 종목은 한 묶음(상장 N개월 + 기관 확약)"""
    listed = {x['c']: x for x in data['listed']}
    by = {}
    for u in evs:
        by.setdefault((u['d'], u['c']), []).append(u)
    lines = [head]
    for (d, c), us in sorted(by.items(), key=lambda kv: (kv[0][0], -sum(u.get('val') or 0 for u in kv[1]))):
        x = listed.get(c) or {}
        sh = sum(u['sh'] for u in us)
        val = sum(u.get('val') or 0 for u in us)
        pctv = sum(u.get('pct') or 0 for u in us)
        tv = x.get('tv20')
        dt = date.fromisoformat(d)
        lines.append(f"\n<b>{E(us[0]['n'])}</b> · {dt.month}/{dt.day}({DOW[dt.weekday()]}) · {E(' + '.join(u['k'] for u in us))}")
        lines.append(f"풀리는 주식 <b>{sh:,.0f}주</b> (상장 주식의 {pctv * 100:.1f}%) · 지금 주가로 <b>{eok(val)}</b>"
                     + (f"\n20일 평균 거래대금 {eok(tv)}의 <b>{val / tv:.1f}배</b>" if tv else '')
                     + (f" · 지금 시총 {eok(x.get('mc'))} · 공모가 {pct(x['ret'])}" if x.get('ret') is not None else ''))
        who = [w for u in us for w in (u.get('who') or [])]
        if who:
            lines.append('주요: ' + ' · '.join(f"{E(w['n'])} {w['sh']:,.0f}주" + (f"(평단 {w['avg']:,.0f}원 · 지금 {w['mult']:.1f}배)" if w.get('avg') and w.get('mult') else '')
                                              for w in sorted(who, key=lambda w: -w['sh'])[:4]))
    lines.append(f'\n<a href="{SITE}flow.html">범스 IPO 수급·편입</a>')
    return '\n'.join(lines)


def listed_card(x) -> str:
    """상장 D-1 — 공모 시총·경쟁률·확약·유통·목표 (파이프라인 '상장 대기' 행이든 상장 1년 행이든)"""
    cap = x.get('omc') or x.get('mc_fixed')
    lines = [f"• <b>{E(x['n'])}</b>{' ' + E(x['mk']) if x.get('mk') else ''} · 공모 {x.get('price') or 0:,.0f}원 · 공모 시총 <b>{eok(cap)}</b>"]
    s = []
    if x.get('inst'):
        s.append(f"기관 {ratio(x['inst'])}")
    if x.get('commit') is not None:
        s.append(f"확약(신청) {x['commit'] * 100:.1f}%")
    if x.get('commit_alloc') is not None:
        s.append(f"확약(배정) {x['commit_alloc'] * 100:.1f}%")
    if x.get('sub'):
        s.append(f"청약 {ratio(x['sub'])}")
    if x.get('float') is not None:
        s.append(f"상장일 유통 {x['float'] * 100:.1f}%" + ('' if x.get('float_src') == 'KIND' else '(신고서, 확약 전)'))
    if (x.get('doc') or {}).get('under'):
        s.append('<b>청약 미달 — 주관사 인수</b>')
    if s:
        lines.append('  ' + ' · '.join(s))
    t = tg_line(x)
    if t:
        lines.append('  ' + t)
    return '\n'.join(lines)


# ---------- 알림 모으기 ----------
def events(con, data, now: datetime):
    """[(key, text)] — 날짜로 정해지는 아침 브리프 + 새로 본 것"""
    out = []
    today = now.date()
    pipe = {x['n']: x for x in data['pipeline']}
    listed = {x['n']: x for x in data['listed']}
    byname = {**pipe, **listed}

    # 1) 아침 브리프 (12시 전 회차, 평일 하루 한 번)
    if now.hour < 12 and today.weekday() < 5:
        t, t1 = today.isoformat(), next_bday(today).isoformat()
        cal = data['calendar']
        todays = [e for e in cal if e['d'] == t and e['k'] in ('수요예측', '청약', '납입', '상장')]
        tomorrow = [e for e in cal if e['d'] == t1 and e['k'] == '상장']
        lines = [f"<b>[IPO] {today.month}/{today.day} 아침</b>"]
        if todays:
            lines.append('\n<b>오늘</b>')
            for e in todays:
                x = byname.get(e['n']) or {}
                extra = f" ~{md(e['to'])}" if e.get('to') and e['to'] != e['d'] else ''
                mc = x.get('mc_fixed') or (x.get('mc_band') or [None, None])[1]
                lines.append(f"• {E(e['k'])} {E(e['n'])}{extra}" + (f" · 시총 {eok(mc)}" if mc else ''))
        if tomorrow:
            lines.append(f'\n<b>내일({md(t1)}) 상장</b>')
            for e in tomorrow:
                x = listed.get(e['n']) or pipe.get(e['n'])
                lines.append(listed_card(x) if x else f"• {E(e['n'])} · 공모 {e.get('price') or 0:,.0f}원")
        if len(lines) > 1:
            lines.append(f'\n<a href="{SITE}">범스 IPO</a>')
            out.append((f'brief|{t}', '\n'.join(lines)))

    # 1-1) 보호예수·확약 해제 D-7·D-1 (평일 그날 첫 회차)
    if today.weekday() < 5:
        big = [u for u in data.get('unlocks') or [] if (u.get('val') or 0) >= 5 or (u.get('pct') or 0) >= 0.01]
        d1, d7 = next_bday(today).isoformat(), (today + timedelta(days=7)).isoformat()
        e1 = [u for u in big if u['d'] == d1]
        e7 = [u for u in big if u['d'] == d7]
        if e1:
            out.append((f'unlock|d1|{d1}', unlock_card(e1, data, f"<b>[IPO] 보호예수 해제 D-1</b> — 다음 영업일({md(d1)}) 풀림 {len({u['c'] for u in e1})}종목")))
        if e7:
            out.append((f'unlock|d7|{d7}', unlock_card(e7, data, f"<b>[IPO] 보호예수 해제 D-7</b> — 일주일 뒤({md(d7)}) 풀림 {len({u['c'] for u in e7})}종목")))

    # 1-2) 장 마감 등락률 (평일 15:40 뒤 첫 회차)
    if today.weekday() < 5 and now.hour * 60 + now.minute >= 15 * 60 + 40 and setting('IPO_TG_DAILY') != '0':
        card = close_card(data, today)
        if card:
            out.append((f'close|{today.isoformat()}', card))

    # 2) 새로 본 것 (seen) — 'base' 는 처음 모은 날의 것이라 뺀다
    since = (today - timedelta(days=3)).isoformat()
    for r in con.execute("SELECT * FROM seen WHERE first_seen<>'base' AND first_seen>=? ORDER BY first_seen", (since,)):
        info = json.loads(r['info'] or '{}')
        n = info.get('name', '')
        x = byname.get(n) or {'n': n}
        key = f"seen|{r['kind']}|{r['key']}"
        if r['kind'] == 'filing':
            st = info.get('stage')
            if st == '신고서':
                out.append((key, pipe_card(x, '증권신고서 제출')))
            elif st == '확정':
                out.append((key, pipe_card(x, '발행조건 확정 — 수요예측 결과')))
            elif st == '철회':
                out.append((key, f"<b>[IPO] 신고서 철회</b> {E(n)}\n{E(info.get('title') or '')}"))
        elif r['kind'] == 'price':
            out.append((key, pipe_card(x, f"공모가 확정 {int(info['price']):,}원")))
        elif r['kind'] == 'review':
            stt = info.get('status') or ''
            if any(w in stt for w in ('승인', '미승인', '철회')):
                out.append((key, f"<b>[IPO] 예심 {E(stt)}</b> {E(n)}" + (f"\n<i>{E(x.get('uw') or '')}</i>" if x.get('uw') else '')))

    # 3) 지수 특례 문턱 (상장 15거래일 안)
    for x in data['listed']:
        r = x.get('race')
        if not r or r.get('done'):
            continue
        if r.get('ok'):
            st = 'ok'
        elif r.get('rank') and r.get('cut') and r['rank'] <= r['cut'] * 1.3:
            st = 'near'
        else:
            continue
        head = '지수 특례 조건 충족' if st == 'ok' else '지수 특례 문턱 근접'
        out.append((f"race|{x['c']}|{st}", f"<b>[IPO] {head}</b> {E(x['n'])} → {E(r.get('index') or '')}\n"
                    f"{r['n_days']}/15거래일 · 일평균 시총 {eok(r.get('avg'))} · 순위 <b>{r['rank']}위</b> / 문턱 {r['cut']}위({eok(r.get('cut_mc'))})\n"
                    f"유동시총 {eok(r.get('ff'))} / 필요 {eok(r.get('ff_need'))} · 편입 예상일 {md(r.get('effective'))}"
                    + (f" · 예상 유입 <b>{eok(r.get('inflow') or r.get('inflow_if'))}</b>" if r.get('inflow') or r.get('inflow_if') else '')))
    return out


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == 'setup':
        return setup()
    dry = '--dry' in sys.argv
    tok, chat, on = target()
    if '--test' in sys.argv:
        if not on:
            print(f'알림 꺼짐: {why_off()}')
            return 1
        send(f'<b>[IPO] 시험</b> 범스 IPO 알림이 이 방으로 옵니다 ({datetime.now():%m/%d %H:%M})', tok, chat)
        print('시험 한 통 보냄')
        return 0
    con = db.connect()
    con.execute(SCHEMA)
    data = json.loads(DATA.read_text(encoding='utf-8'))
    evs = events(con, data, datetime.now())
    first = not con.execute('SELECT 1 FROM alert_sent LIMIT 1').fetchone()
    new = [(k, t) for k, t in evs if not con.execute('SELECT 1 FROM alert_sent WHERE key=?', (k,)).fetchone()]
    if dry:
        for k, t in new:
            print(f'--- {k}\n{t}\n')
        print(f'(보내지 않음) 알림 {len(new)}건 · 켜짐 {on}')
        return 0
    if first:            # 처음: 지금 있는 것은 보낸 것으로만
        con.executemany('INSERT OR IGNORE INTO alert_sent VALUES (?,?,?)', [(k, 'base', t) for k, t in new] + [('init', datetime.now().isoformat(timespec='seconds'), '')])
        con.commit()
        print(f'처음 실행 — 지금 있는 알림 {len(new)}건은 보내지 않고 적어만 둠')
        return 0
    if not on:
        print(f'알림 꺼짐({why_off()}) — 보낼 것 {len(new)}건은 다음에')
        return 0
    sent = 0
    for k, t in new:
        try:
            send(t, tok, chat)
        except Exception as e:  # noqa: BLE001
            print(f'  {k} 실패: {dart_ipo.mask(e)}')          # 연결 실패 글에는 봇 토큰이 든 주소가 통째로 들어간다
            continue
        con.execute('INSERT OR REPLACE INTO alert_sent VALUES (?,?,?)', (k, datetime.now().isoformat(timespec='seconds'), t))
        con.commit()
        sent += 1
    print(f'알림 {sent}/{len(new)}건 보냄')
    return 0


if __name__ == '__main__':
    sys.exit(main())
