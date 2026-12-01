"""한국거래소 KIND 상장 공시 화면 — 상장예비심사·공모기업 현황·신규상장·상장기업 상세 (0단계 실측: docs/research/ipo-filing-parse.md)

- 화면마다 메인(GET)을 먼저 열어 쿠키를 받고, 목록은 같은 주소에 method=…Sub 로 POST(XHR 머리글)한다.
- KIND 는 짧은 간격으로 연달아 부르면 '잠시 후 다시 이용해 주세요' 를 돌려준다 → 호출 사이 GAP 초를 두고,
  막히면 60초·120초 쉬고 다시 부른다. 하루 몇 번만 돌리므로 느려도 된다.
- 공모기업 현황 상세(pubofrprogcomdetail.do)는 유효한 번호에서 서버가 빈 껍데기(2.5KB)만 돌려줘 쓰지 않는다(2026-12-01).
  예정 종목의 밴드·주식수는 DART 신고서에서 읽는다(filing.py).
"""

import html as _html
import re
import time
from typing import Dict, List, Optional

import requests

BASE = 'https://kind.krx.co.kr'
UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
GAP = 4.0
BLOCK = '잠시 후 다시 이용'

MAIN = {
    'review': '/listinvstg/listinvstgcom.do?method=searchListInvstgCorpMain',
    'offer': '/listinvstg/pubofrprogcom.do?method=searchPubofrProgComMain',
    'listing': '/listinvstg/listingcompany.do?method=searchListingTypeMain',
}


class KindBlocked(Exception):
    pass


def clean(s: str) -> str:
    return re.sub(r'\s+', ' ', _html.unescape(re.sub(r'<[^>]+>', ' ', s or ''))).strip()


def rows_of(page: str) -> List[List[str]]:
    """표의 <tr> 마다 <td>·<th> 글자 (스크립트 제외)"""
    page = re.sub(r'<script.*?</script>', '', page, flags=re.S)
    out = []
    for tr in re.findall(r'<tr[^>]*>(.*?)</tr>', page, re.S):
        cells = [clean(c) for c in re.findall(r'<t[hd][^>]*>(.*?)</t[hd]>', tr, re.S)]
        if any(cells):
            out.append(cells)
    return out


def body_rows(page: str) -> List[tuple]:
    """목록 화면의 본문 줄: (칸 목록, <tr> 속성 + 줄 원문) — 상세 번호(fnDetailView 인자)는 <tr onclick=…> 에 있다"""
    page = re.sub(r'<script.*?</script>', '', page, flags=re.S)
    out = []
    for attrs, tr in re.findall(r'<tr([^>]*)>(.*?)</tr>', page, re.S):
        cells = [clean(c) for c in re.findall(r'<td[^>]*>(.*?)</td>', tr, re.S)]
        if cells and len(cells) > 3:
            out.append((cells, attrs + tr))
    return out


def num(s) -> Optional[float]:
    if s is None:
        return None
    m = re.search(r'-?[\d,]+(?:\.\d+)?', str(s))
    if not m or str(s).strip() in ('-', ''):
        return None
    return float(m.group(0).replace(',', ''))


def day(s: str) -> Optional[str]:
    m = re.search(r'(\d{4})-(\d{2})-(\d{2})', s or '')
    return m.group(0) if m else None


def span(s: str) -> tuple:
    """'2026-11-26 ~ 2026-12-02' → ('2026-11-26', '2026-12-02')"""
    d = re.findall(r'\d{4}-\d{2}-\d{2}', s or '')
    return (d[0], d[-1]) if d else (None, None)


def norm_name(s: str) -> str:
    """회사 이름 비교용: (주)·주식회사·공백·점 빼기"""
    s = re.sub(r'\(주\)|㈜|주식회사|\s|\.', '', s or '')
    return s.upper()


def is_spac(name: str) -> bool:
    return bool(re.search(r'스팩|기업인수목적', name or ''))


# ---------- 목록 파서 ----------
def parse_review(page: str) -> List[Dict]:
    """상장예비심사: 회사 · 상장유형 · 청구일 · 결과일 · 상태 · 주관사"""
    out = []
    for c, _ in body_rows(page):
        if len(c) < 6 or not day(c[2]):
            continue
        out.append({'name': c[0], 'list_type': c[1], 'req_date': day(c[2]), 'result_date': day(c[3]),
                    'status': c[4], 'underwriter': c[5]})
    return out


def parse_offer(page: str) -> List[Dict]:
    """공모기업 현황: 회사 · 신고서 제출일 · 수요예측 · 청약 · 납입일 · 확정공모가 · 공모금액(백만원) · 상장예정일 · 주관사"""
    out = []
    for c, raw in body_rows(page):
        if len(c) < 9 or not day(c[1]):
            continue
        bb, sub = span(c[2]), span(c[3])
        m = re.search(r"fnDetailView\('(\d+)'\)", raw)
        out.append({'name': c[0], 'filed': day(c[1]), 'bb_from': bb[0], 'bb_to': bb[1], 'sub_from': sub[0], 'sub_to': sub[1],
                    'pay_date': day(c[4]), 'price': num(c[5]), 'amount_m': num(c[6]), 'list_date': day(c[7]),
                    'underwriter': c[8], 'bz_no': m.group(1) if m else None})
    return out


def parse_listing(page: str) -> List[Dict]:
    """신규상장: 회사 · 상장일 · 유형 · 증권구분 · 업종 · 국적 · 주관사 · 액면가 · 공모가 · 공모금액(천원) · 주요제품 · 최초상장주식수"""
    out = []
    for c, raw in body_rows(page):
        if len(c) < 12 or not day(c[1]):
            continue
        m = re.search(r"fnDetailView\('([^']*)'\s*,\s*'([^']*)'\)", raw)
        out.append({'name': c[0], 'list_date': day(c[1]), 'list_type': c[2], 'sec_type': c[3], 'industry': c[4], 'country': c[5],
                    'underwriter': c[6], 'par': num(c[7]), 'price': num(c[8]), 'amount_k': num(c[9]), 'product': c[10],
                    'shares': num(c[11]), 'isur_cd': m.group(1) if m else None, 'bz_no': m.group(2) if m else None})
    return out


def parse_detail(page: str) -> Dict:
    """상장기업 상세(회사개요·공모 탭): 라벨-값 쌍 + 표 3개(발행주식수·공모금액·그룹별배정)"""
    d, mode = {}, None
    for r in rows_of(page):
        h = r[0]
        if h == '발행주식수':
            mode = 'shares'
            continue
        if h == '공모금액' and len(r) > 1 and r[1] == '구분':
            mode = 'amount'
            continue
        if h == '그룹별배정':
            mode = 'alloc'
            continue
        if mode == 'shares' and len(r) == 2 and num(r[0]) is not None:
            d['shares_before'], d['shares_after'] = num(r[0]), num(r[1])
            mode = None
            continue
        if mode == 'amount' and h in ('모집', '매출', '합계'):
            d[f'amount_{h}'] = {'shares': num(r[1]), 'amount_m': num(r[2]) if len(r) > 2 else None}
            continue
        if mode == 'alloc' and h in ('우리사주조합', '기관투자자', '일반투자자', '기타', '합계'):
            d.setdefault('alloc', {})[h] = {'shares': num(r[1]), 'amount_m': num(r[2]) if len(r) > 2 else None,
                                           'pct': num(r[3]) if len(r) > 3 else None}
            continue
        mode = None if h not in ('모집', '매출', '합계', '우리사주조합', '기관투자자', '일반투자자', '기타') else mode
        for i in range(0, len(r) - 1, 2):            # [라벨, 값, 라벨, 값]
            if r[i] and r[i] not in d:
                d[r[i]] = r[i + 1]
    return d


# ---------- 호출 ----------
class Kind:
    def __init__(self, gap: float = GAP, log=print):
        self.s = requests.Session()
        self.s.headers['User-Agent'] = UA
        self.gap, self.log, self.t, self.warm = gap, log, 0.0, set()
        self.calls = 0

    def _wait(self):
        d = self.gap - (time.time() - self.t)
        if d > 0:
            time.sleep(d)
        self.t = time.time()

    def _warm(self, screen: str, force: bool = False):
        if screen in self.warm and not force:
            return
        self._wait()
        self.s.get(BASE + MAIN[screen], timeout=30)
        self.warm.add(screen)

    def _call(self, screen: str, method: str, path: str, data: Dict = None, ok_min: int = 3000) -> str:
        """막히면 60초·120초 쉬고 다시. 세 번째도 막히면 KindBlocked"""
        for attempt in range(3):
            self._warm(screen, force=attempt > 0)
            self._wait()
            self.calls += 1
            if method == 'POST':
                r = self.s.post(BASE + path, data=data, timeout=40,
                                headers={'Referer': BASE + MAIN.get(screen, ''), 'X-Requested-With': 'XMLHttpRequest'})
            else:
                r = self.s.get(BASE + path, params=data, timeout=40, headers={'Referer': BASE + MAIN.get(screen, '')})
            r.encoding = 'utf-8'
            t = r.text
            if r.status_code == 200 and BLOCK not in t and len(t) >= ok_min:
                return t
            wait = 60 * (attempt + 1)
            self.log(f'  KIND {screen} 막힘/빈 응답({r.status_code}, {len(t)}B) → {wait}초 쉬고 다시')
            time.sleep(wait)
        raise KindBlocked(f'{screen} {path}')

    def _pages(self, screen, path, base_data, parse, size=100, max_pages=10) -> List[Dict]:
        out = []
        for page in range(1, max_pages + 1):
            t = self._call(screen, 'POST', path, {**base_data, 'pageIndex': str(page), 'currentPageSize': str(size)}, ok_min=1000)
            rows = parse(t)
            out += rows
            if len(rows) < size:
                break
        return out

    def review(self, frm: str, to: str) -> List[Dict]:
        return self._pages('review', '/listinvstg/listinvstgcom.do',
                           {'method': 'searchListInvstgCorpSub', 'forward': 'listinvstgcom_sub', 'orderMode': '1', 'orderStat': 'D',
                            'marketType': '', 'searchMode': '', 'fromDate': frm, 'toDate': to}, parse_review)

    def offer(self, frm: str, to: str) -> List[Dict]:
        return self._pages('offer', '/listinvstg/pubofrprogcom.do',
                           {'method': 'searchPubofrProgComSub', 'forward': 'pubofrprogcom_sub', 'orderMode': '1', 'orderStat': 'D',
                            'marketType': '', 'fromDate': frm, 'toDate': to}, parse_offer)

    def listing(self, frm: str, to: str) -> List[Dict]:
        return self._pages('listing', '/listinvstg/listingcompany.do',
                           {'method': 'searchListingTypeSub', 'forward': 'listingtype_sub', 'orderMode': '1', 'orderStat': 'D',
                            'marketType': '', 'fromDate': frm, 'toDate': to, 'searchCorpName': '', 'country': '', 'industry': '',
                            'listTypeArrStr': '01|02|03|04|05|', 'choicTypeArrStr': '01|02|03|04|05|06|',
                            'secuGrpArrStr': '0|ST|FS|MF|SC|RT|IF|DR|'}, parse_listing, size=300)

    def listed_detail(self, isur_cd: str, bz_no: str) -> Dict:
        """상장기업 상세의 회사개요 + 공모 탭"""
        out = {}
        for method in ('searchListComOvrvwDetail', 'searchListComPubofrDetail'):
            t = self._call('listing', 'POST', '/listinvstg/listcomdetail.do',
                           {'method': method, 'menuIndex': '0', 'isurCd': isur_cd, 'bzProcsNo': bz_no, 'scrnGb': 'new'}, ok_min=1500)
            out.update(parse_detail(t))
        return out
