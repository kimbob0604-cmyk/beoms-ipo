#!/usr/bin/env python3
"""신고서에서 읽은 값의 자체 대조(2026-12-13). 숫자를 고치지는 않고, 원문 안에서 서로 맞아야 하는 것들이 맞는지만 센다.

  python3 audit.py            # 요약
  python3 audit.py --list     # 안 맞는 회사 이름까지
  python3 audit.py --strict   # 고정 확인값(아래 KNOWN)이 하나라도 어긋나면 1 로 끝난다

보는 것
  확약(신청)   수요예측 표를 읽었는데 비율을 못 냈거나(미확인) 기간별 + 미확약 = 합계 가 안 맞는 곳
  확약(배정)   실적보고서 기간별 + 미확약 = 계 가 안 맞는 곳
  유통 물량    주주별 표, 유통 사다리 표, 문장의 상장일 유통 비율이 1%p 넘게 다른 곳
  주주 합계    읽은 주주 줄(공모주주 포함)의 공모 후 보유 합 = 표의 '합계' 줄이 아닌 곳
  상장 주식수  못 읽은 곳, 세 출처 중 하나만 있는 곳
  시가총액    공모가 × 상장 예정 주식수 를 KIND 공모가 × KIND 상장 주식수와 견줘 2% 넘게 다른 곳(상장한 회사만)
KNOWN 은 원문을 사람이 대조해 확인한 값이다. 파서를 고칠 때 이 값이 바뀌면 안 된다.
"""

import json
import sys

import db

# (회사, 항목) → 확인한 값. 근거 문서는 tests/test_fixes.py 머리글과 README '2026-12-13 오류 다섯 건' 참고
KNOWN = {
    ('하나에어로', 'commit'): 0.0416, ('하나에어로', 'lock_commit'): 0.7269, ('하나에어로', 'lock_15일'): 1694200,
    ('인터엑스', 'commit'): 0.0008, ('인터엑스', 'list_sh'): 14004955, ('인터엑스', 'holder_sum'): 14004955,
    ('다비오', 'commit'): 0.0001, ('다비오', 'float'): 0.3777, ('다비오', 'list_sh'): 8401071, ('다비오', 'holder_sum'): 8401071,
    ('엠비디', 'commit'): 0.0, ('엠비디', 'lock_commit'): 0.0, ('엠비디', 'holder_sum'): 14342238, ('엠비디', 'list_sh'): 14342238,
}


def rows(con):
    names = {}
    for r in con.execute("SELECT data FROM kind_detail WHERE kind='corp'"):
        d = json.loads(r['data'])
        names[d['corp_code']] = d
    for r in con.execute("SELECT key, data FROM kind_detail WHERE kind='filing'"):
        yield names.get(r['key'], {}), json.loads(r['data'])


def values(d) -> dict:
    book, res, hd = d.get('book') or {}, d.get('result') or {}, d.get('holders') or {}
    return {'commit': book.get('commit'), 'lock_commit': res.get('lock_commit'), 'lock_15일': (res.get('lock') or {}).get('15일확약'),
            'float': d.get('float'), 'list_sh': (d.get('list_sh') or {}).get('sh'), 'holder_sum': hd.get('sum_post')}


def main() -> int:
    con = db.connect()
    bad = {k: [] for k in ('확약(신청) 미확인', '확약(신청) 줄 합 안 맞음', '확약(배정) 줄 합 안 맞음', '유통 물량 출처끼리 다름',
                           '주주 합계 안 맞음', '주주 합계 줄 없음', '상장 주식수 못 읽음', '상장 주식수 출처 하나뿐', '시가총액 KIND 와 2% 넘게 다름')}
    n = 0
    known_bad = []
    listing = {r['name']: dict(r) for r in con.execute('SELECT * FROM kind_listing')}
    for corp, d in rows(con):
        n += 1
        name = corp.get('name') or d.get('rcept_no')
        book, res, hd, fi, ls = d.get('book') or {}, d.get('result') or {}, d.get('holders') or {}, d.get('float_info') or {}, d.get('list_sh') or {}
        if book and book.get('commit') is None:
            bad['확약(신청) 미확인'].append(name)
        if book.get('commit_ok') is False:
            bad['확약(신청) 줄 합 안 맞음'].append(name)
        if res.get('lock') and res.get('lock_ok') is False:
            bad['확약(배정) 줄 합 안 맞음'].append(name)
        if fi.get('conflict'):
            bad['유통 물량 출처끼리 다름'].append(f"{name} {fi.get('cands')}")
        if hd and hd.get('sum_ok') is False:
            bad['주주 합계 안 맞음'].append(f"{name} 읽은 합 {hd.get('sum_post'):,.0f} / 표 합계 {(hd.get('total') or {}).get('post'):,.0f}")
        if hd and hd.get('sum_ok') is None:
            bad['주주 합계 줄 없음'].append(name)
        if not ls.get('sh'):
            bad['상장 주식수 못 읽음'].append(name)
        elif len(ls.get('cands') or {}) < 2:
            bad['상장 주식수 출처 하나뿐'].append(name)
        kl = listing.get(corp.get('name'))
        if kl and kl.get('shares') and ls.get('sh') and abs(ls['sh'] / kl['shares'] - 1) > 0.02:
            bad['시가총액 KIND 와 2% 넘게 다름'].append(f"{name} 신고서 {ls['sh']:,.0f}주 / KIND {kl['shares']:,.0f}주")
        v = values(d)
        for (who, item), want in KNOWN.items():
            if who == corp.get('name') and (v.get(item) is None or abs(v[item] - want) > 1e-4 * max(1, abs(want))):
                known_bad.append(f'{who} {item}: {v.get(item)} (확인한 값 {want})')
    print(f'신고서를 읽은 회사 {n}곳')
    for k, v in bad.items():
        print(f'  {k}: {len(v)}곳')
        if '--list' in sys.argv:
            for x in v:
                print(f'      {x}')
    print(f'고정 확인값 {len(KNOWN)}개 중 어긋남 {len(known_bad)}개')
    for x in known_bad:
        print(f'  ! {x}')
    return 1 if known_bad and '--strict' in sys.argv else 0


if __name__ == '__main__':
    sys.exit(main())
