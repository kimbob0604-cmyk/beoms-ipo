"""DART: 증권신고서(지분증권, C001) 목록, 지분증권 주요정보(estkRs), 원문(document.xml)

- 회사를 안 주고 목록을 받으면 기간이 3개월로 제한된다 → 89일씩 나눠 받는다(windows).
- 상장하면 corp_cls 가 E(기타) → K, Y 로 바뀐다. 그래서 비상장 거르기가 아니라 회사 이름과 종목코드로 KIND 목록과 잇는다(dart_sync.match_corp).
- 원문은 .cache/dart/<접수번호>.xml.gz 에 압축해 한 번만 받는다(정정되면 새 접수번호, 2026-12-01 113MB → 14MB).

공시검색 요청 값(2026-12-13 실제 응답으로 확인)
- 목록은 pblntf_detail_ty=C001(지분증권 증권신고서)만 보낸다. pblntf_ty=C 를 같이 보내면 상세 유형이 무시되고 발행공시 전체가 온다
  (2026-12-04~12-13: C001 만 24건, C + C001 은 C 만 보낸 것과 같은 757건. 파생결합증권, 일괄신고서류가 섞인다). 그래서 둘을 함께 보내지 않는다.
  C001 에는 그 신고서의 [기재정정], [발행조건확정], 투자설명서, 증권발행실적보고서, 철회신고서가 같이 온다(다비오 10건, 하나에어로 8건).
- last_reprt_at=N. Y 로 하면 마지막 판본만 남아 앞선 정정이 사라진다(다비오 10건 → 2건). 정정 이력과 판본 비교에 전부 필요하다.
- 회사(corp_code)를 안 주면 조회 기간은 3개월까지(넘기면 상태 100) → 89일씩 나눈다. page_count 는 최대 100, total_page 까지 넘긴다.
- 한 구간을 다 받은 뒤 접수번호 수 = total_count 인지 대조한다. 안 맞으면(넘기는 사이 새 공시) 그 구간을 한 번 더 받고, 그래도 안 맞으면
  list_mismatch 에 세고 로그에 남긴다(다음 회차가 7일 겹쳐 받으므로 빠진 줄은 그때 들어온다).
- 진행 중인 회사는 list_company() 로 한 번 더 본다: C001 을 풀고 corp_code + pblntf_ty=C. 목록 구간 사이로 빠진 후속 공시를 잇는다
  (회사의 채무증권, 합병 신고서도 같이 오므로 dart_sync.followups 가 지분증권 공모에 이어지는 것만 남긴다).

호출 규칙
- 인증키는 환경 변수 DART_API_KEY (dash.env 가 .env 와 범스보드 설정에서 읽는다). 값은 로그, 예외 글, 저장 파일 어디에도 남기지 않는다(mask).
- 호출 사이 최소 간격 MIN_GAP 초, 한 번 실행에 RUN_CAP 번까지(넘으면 DartQuota).
- 상태별 처리
    000 정상          013 자료 없음 → 빈 결과           014 파일 없음 → DartNoFile(그 원문만 건너뛴다)
    010 011 012 901   키, IP, 계정 → DartAuth: 다시 부르지 않고 그 회차를 바로 멈춘다
    020               요청 제한 → DartQuota: 받은 데까지 저장하고(구간, 회사 단위) 멈춘다
    100 101 021       요청 값 오류 → DartParam: 다시 불러도 같다. 재시도하지 않는다
    800               점검 → DartMaintenance: 짧게 다시 부르지 않는다. 회차를 멈추고 다음 회차로 미룬다
    900               알 수 없는 오류 → RETRIES 번까지만 다시, 그래도 안 되면 DartError(status 900): 그 항목을 격리한다(dart_sync.quarantine)
- 연결 실패, 시간 초과, HTTP 429/5xx, 깨진 응답 → 2, 4, 8초(+ 조금) 뒤 최대 RETRIES 번.
- 키가 없으면 DART_FIXTURE_DIR 폴더의 저장된 응답으로 같은 길을 돈다(tests/fixtures/dart_api 참고). 둘 다 없으면 수집을 건너뛴다.
"""

import gzip
import io
import json
import os
import random
import re
import time
import zipfile
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, List, Optional

import requests

API = 'https://opendart.fss.or.kr/api'
CACHE = Path(__file__).resolve().parent / '.cache' / 'dart'
KEY_ENV = 'DART_API_KEY'
FIXTURE_ENV = 'DART_FIXTURE_DIR'

MIN_GAP = 0.2            # 호출 사이 최소 간격(초)
RETRIES = 4              # 한 호출을 다시 해 보는 횟수(처음 포함)
RUN_CAP = 3000           # 한 번 실행에 부를 수 있는 횟수(하루 한도 보호)
PAGE_COUNT = 100         # list.json 한 쪽 건수(최대 100)
MAX_PAGES = 300          # 쪽 번호 안전 상한

STATUS_AUTH = {'010': '등록되지 않은 키', '011': '사용할 수 없는 키', '012': '접근할 수 없는 IP', '901': '계정 개인정보 보유기간 만료'}
STATUS_RETRY = {'900': '정의되지 않은 오류'}
STATUS_PARAM = {'100': '부적절한 필드 값', '101': '부적절한 접근', '021': '조회 회사 수 초과(최대 100)'}
STATUS_ETC = {'013': '조회된 자료 없음', '014': '파일 없음', '020': '요청 제한 초과', '800': '시스템 점검'}


class DartError(RuntimeError):
    def __init__(self, msg: str, status: Optional[str] = None):
        super().__init__(mask(msg))
        self.status = status


class DartAuth(DartError):
    """키, IP, 계정 문제: 다시 불러도 안 된다"""


class DartQuota(DartError):
    """요청 제한 초과(020) 또는 한 번 실행 상한(RUN_CAP)"""


class DartMaintenance(DartError):
    """시스템 점검(800): 바로 다시 부르지 않고 다음 회차로 미룬다"""


class DartParam(DartError):
    """요청 값 오류(100, 101, 021): 다시 불러도 같다"""


class DartNoFile(DartError):
    """원문 파일 없음(014): 그 문서만 건너뛴다"""


def mask(s: str) -> str:
    """글 속의 DART 인증키와 텔레그램 봇 토큰을 가린다"""
    return re.sub(r'(crtfc_key=|/bot\d{6,}:)[^&\s)\'"/]+', r'\1***', str(s))


_state = {'last': 0.0, 'calls': 0, 'retries': 0, 'list_mismatch': 0, 'sleep': time.sleep}


def stats() -> Dict:
    return {'calls': _state['calls'], 'retries': _state['retries'], 'list_mismatch': _state['list_mismatch']}


def reset_stats():
    _state.update(last=0.0, calls=0, retries=0, list_mismatch=0)


def fixture_dir() -> Optional[Path]:
    p = os.environ.get(FIXTURE_ENV)
    return Path(p) if p else None


def _pace():
    if _state['calls'] >= RUN_CAP:
        raise DartQuota(f'한 번 실행 상한 {RUN_CAP}번을 넘음: 남은 것은 다음 회차에', '020')
    gap = MIN_GAP - (time.monotonic() - _state['last'])
    if gap > 0:
        _state['sleep'](gap)
    _state['last'] = time.monotonic()
    _state['calls'] += 1


def _backoff(i: int, retry_after=None):
    _state['retries'] += 1
    try:
        wait = float(retry_after) if retry_after else 2.0 ** (i + 1)
    except ValueError:
        wait = 2.0 ** (i + 1)
    _state['sleep'](min(wait, 60) + random.uniform(0, 0.5))


def _status_of_binary(content: bytes):
    """document.xml 이 zip 대신 돌려준 오류(XML 이나 JSON) → (상태, 글)"""
    t = content[:600].decode('utf-8', 'ignore')
    m = re.search(r'<status>\s*(\d{3})\s*</status>', t) or re.search(r'"status"\s*:\s*"(\d{3})"', t)
    g = re.search(r'<message>\s*(.*?)\s*</message>', t, re.S) or re.search(r'"message"\s*:\s*"(.*?)"', t)
    return (m.group(1) if m else None), (g.group(1) if g else t[:120])


def _request(s, path: str, params: Dict, timeout=(10, 40), binary: bool = False):
    """한 번의 API 호출(간격, 재시도, 상태 처리). JSON 은 dict, 원문은 bytes, 자료 없음(013)은 None"""
    fx = fixture_dir()
    if fx:
        return _fixture(fx, path, params, binary)
    key = params.get('crtfc_key')
    if not key:
        raise DartAuth(f'{KEY_ENV} 없음', '010')
    err = last_st = None
    for i in range(RETRIES):
        _pace()
        try:
            r = s.get(f'{API}/{path}', params=params, timeout=timeout)
        except (requests.ConnectionError, requests.Timeout) as e:
            err = f'{path}: {type(e).__name__}'
            if i < RETRIES - 1:
                _backoff(i)
            continue
        if r.status_code == 429 or r.status_code >= 500:
            err = f'{path}: HTTP {r.status_code}'
            if i < RETRIES - 1:
                _backoff(i, r.headers.get('Retry-After'))
            continue
        if r.status_code != 200:
            raise DartError(f'{path}: HTTP {r.status_code}')
        if binary:
            if r.content[:2] == b'PK':
                return r.content
            st, msg = _status_of_binary(r.content)
        else:
            try:
                j = r.json()
            except ValueError:
                err = f'{path}: JSON 아님'
                if i < RETRIES - 1:
                    _backoff(i)
                continue
            st, msg = j.get('status'), j.get('message')
            if st == '000':
                return j
        if st == '013':
            return None
        if st in STATUS_AUTH:
            raise DartAuth(f'{path}: {st} {STATUS_AUTH[st]}', st)
        if st == '020':
            raise DartQuota(f'{path}: 020 요청 제한 초과', st)
        if st == '800':
            raise DartMaintenance(f'{path}: 800 시스템 점검', st)
        if st in STATUS_PARAM:
            raise DartParam(f'{path}: {st} {STATUS_PARAM[st]} ({msg})', st)
        if st == '014':
            raise DartNoFile(f'{path}: 014 파일 없음', st)
        if st in STATUS_RETRY:
            err, last_st = f'{path}: {st} {STATUS_RETRY[st]}', st
            if i < RETRIES - 1:
                _backoff(i)
            continue
        raise DartError(f'{path}: {st} {msg}', st)
    raise DartError(f'{err} ({RETRIES}번 시도)', last_st)


def _fixture(fx: Path, path: str, params: Dict, binary: bool):
    """저장된 응답으로 같은 길을 돈다(키가 없을 때, 테스트).
      list.json            {'list': [...]} 전체 → 기간으로 거르고 page_count 로 쪽을 나눠 준다(쪽 넘김까지 같은 코드로)
      estkRs_<고유번호>.json  API 응답 그대로
      <접수번호>.xml(.gz)   원문"""
    _state['calls'] += 1
    if path == 'list.json':
        rows = json.loads((fx / 'list.json').read_text(encoding='utf-8'))['list']
        rows = [r for r in rows if params['bgn_de'] <= r['rcept_dt'] <= params['end_de']
                and (not params.get('corp_code') or r['corp_code'] == params['corp_code'])]
        rows.sort(key=lambda r: r['rcept_no'], reverse=True)
        n, pc = int(params.get('page_no', 1)), int(params.get('page_count', PAGE_COUNT))
        if not rows:
            return None
        return {'status': '000', 'page_no': n, 'page_count': pc, 'total_count': len(rows), 'total_page': -(-len(rows) // pc),
                'list': rows[(n - 1) * pc:n * pc]}
    if path == 'estkRs.json':
        p = fx / f"estkRs_{params['corp_code']}.json"
        j = json.loads(p.read_text(encoding='utf-8')) if p.exists() else {'status': '013'}
        return j if j.get('status') == '000' else None
    if path == 'document.xml':
        for p in (fx / f"{params['rcept_no']}.xml.gz", fx / f"{params['rcept_no']}.xml"):
            if p.exists():
                raw = gzip.decompress(p.read_bytes()) if p.suffix == '.gz' else p.read_bytes()
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
                    z.writestr(f"{params['rcept_no']}.xml", raw)
                return buf.getvalue()
        raise DartNoFile(f"document.xml: 014 파일 없음 ({params['rcept_no']})", '014')
    raise DartError(f'픽스처에 없는 호출: {path}')


def windows(frm: date, to: date, days: int = 89):
    a = frm
    while a <= to:
        b = min(a + timedelta(days=days), to)
        yield a, b
        a = b + timedelta(days=1)


def _list_window(s, key: str, a: date, b: date, corp_code: Optional[str], detail: Optional[str]) -> tuple:
    """한 구간을 끝 쪽까지. (접수번호 → 줄, 응답이 말한 total_count)"""
    by: Dict[str, Dict] = {}
    total = 0
    page = 1
    while page <= MAX_PAGES:
        q = dict(crtfc_key=key, bgn_de=a.strftime('%Y%m%d'), end_de=b.strftime('%Y%m%d'), last_reprt_at='N', page_no=page, page_count=PAGE_COUNT)
        if detail:
            q['pblntf_detail_ty'] = detail       # 상세 유형을 줄 때는 pblntf_ty 를 보내지 않는다(같이 보내면 상세 유형이 무시된다)
        else:
            q['pblntf_ty'] = 'C'
        if corp_code:
            q['corp_code'] = corp_code
        r = _request(s, 'list.json', q)
        if not r:                    # 013 조회된 자료 없음
            break
        for x in r.get('list') or []:
            by[x['rcept_no']] = x
        total = int(r.get('total_count') or 0)
        if page >= int(r.get('total_page') or 1):
            break
        page += 1
    return by, total


def list_filings(s, key: str, frm: date, to: date, corp_code: Optional[str] = None, detail: Optional[str] = 'C001', log=print,
                 on_window=None) -> List[Dict]:
    """발행공시 목록(detail 을 주면 그 상세 유형만, 안 주면 발행공시 C 전체). 접수번호로 한 번씩만(쪽을 넘기는 사이 새 공시가 끼어들면 같은 줄이 두 쪽에 걸친다).
    회사를 안 주면 89일 구간으로 나눈다. on_window(줄들, 시작일, 끝일) 을 주면 구간을 받을 때마다 부른다(받은 데까지 저장)"""
    out: Dict[str, Dict] = {}
    spans = [(frm, to)] if corp_code else list(windows(frm, to))
    for a, b in spans:
        by, total = _list_window(s, key, a, b, corp_code, detail)
        if total and len(by) != total:                       # 넘기는 사이 목록이 바뀌었다 → 한 번 더
            by2, total2 = _list_window(s, key, a, b, corp_code, detail)
            by = {**by, **by2}
            if len(by) != total2:
                _state['list_mismatch'] += 1
                log(f'  DART 목록 {a}~{b}: 받은 {len(by)}건, total_count {total2}건 (다음 회차에 겹쳐 받는다)')
        out.update(by)
        if on_window:
            on_window(sorted(by.values(), key=lambda x: x['rcept_no']), a, b)
        if not corp_code:
            log(f'  DART C001 {a}~{b}: 누적 {len(out)}')
    return sorted(out.values(), key=lambda x: x['rcept_no'])


def list_c001(s, key: str, frm: date, to: date, log=print, on_window=None) -> List[Dict]:
    """지분증권 증권신고서 계열 공시 목록(회사 미지정, 기간 분할)"""
    return list_filings(s, key, frm, to, None, 'C001', log, on_window)


def list_company(s, key: str, corp_code: str, frm: date, to: date) -> List[Dict]:
    """한 회사의 발행공시 전부(C001 필터 없이). 후속 공시(발행조건확정, 투자설명서, 증권발행실적보고서, 철회신고서)를 잇는 데 쓴다"""
    return list_filings(s, key, frm, to, corp_code, None, log=lambda *a: None)


def estk(s, key: str, corp_code: str, frm: date, to: date) -> List[Dict]:
    """지분증권 주요정보: 접수번호별 {일반사항, 증권의종류, 인수인정보, 자금의사용목적, 매출인에관한사항, 일반청약자환매청구권}.
    [발행조건확정] 은 여기에 안 나온다(실측: 다비오 증권수량 1,000,000 으로 남음, 확정 850,000) → 확정 값은 원문에서 읽는다"""
    r = _request(s, 'estkRs.json', dict(crtfc_key=key, corp_code=corp_code, bgn_de=frm.strftime('%Y%m%d'), end_de=to.strftime('%Y%m%d')))
    if not r:
        return []
    by = {}
    for g in r.get('group', []):
        for x in g.get('list', []):
            by.setdefault(x['rcept_no'], {}).setdefault(g['title'], []).append(x)
    return [{'rcept_no': k, **v} for k, v in sorted(by.items())]


def document(s, key: str, rcept_no: str) -> Optional[str]:
    """원문 XML(가장 큰 파일). .cache/dart/<접수번호>.xml.gz 에 압축해 한 번만 받는다(옛 .xml 도 읽는다).
    픽스처 모드에서는 캐시에 쓰지 않는다"""
    gz, plain = CACHE / f'{rcept_no}.xml.gz', CACHE / f'{rcept_no}.xml'
    fx = fixture_dir()
    if not fx:
        if gz.exists():
            return gzip.decompress(gz.read_bytes()).decode('utf-8', errors='ignore')
        if plain.exists():
            return plain.read_text(encoding='utf-8', errors='ignore')
    raw = _request(s, 'document.xml', dict(crtfc_key=key, rcept_no=rcept_no), timeout=(10, 120), binary=True)
    if raw is None:
        raise DartError(f'document.xml {rcept_no}: 013 자료 없음', '013')
    try:
        z = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile:
        raise DartError(f'document.xml {rcept_no}: zip 아님')
    main = max(z.namelist(), key=lambda n: z.getinfo(n).file_size)
    text = z.read(main).decode('utf-8', errors='ignore')
    if not fx:
        CACHE.mkdir(parents=True, exist_ok=True)
        tmp = gz.with_suffix('.tmp')
        tmp.write_bytes(gzip.compress(text.encode('utf-8'), 6))
        tmp.replace(gz)                      # 받다가 끊겨도 반쪽 파일이 캐시로 남지 않게
    return text


def stage_of(report_nm: str) -> str:
    """공시 제목 → 단계"""
    t = report_nm.replace(' ', '')
    if '철회' in t:
        return '철회'
    if '실적보고' in t:
        return '발행실적'
    if '발행조건확정' in t:
        return '확정'
    if '투자설명서' in t:
        return '투자설명서'
    if '정정' in t or '첨부' in t:
        return '정정'
    return '신고서'


def dumps(x) -> str:
    return json.dumps(x, ensure_ascii=False)
