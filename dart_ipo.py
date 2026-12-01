"""DART — 증권신고서(지분증권, C001) 목록 · 지분증권 주요정보(estkRs) · 원문(document.xml)

- 회사를 안 주고 목록을 받으면 기간이 3개월로 제한된다 → 3개월씩 나눠 받는다.
- 상장하면 corp_cls 가 E(기타) → K·Y 로 바뀐다. 그래서 비상장 거르기가 아니라 회사 이름으로 KIND 목록과 잇는다.
- 원문은 .cache/dart/<접수번호>.xml.gz 에 압축해 한 번만 받는다(정정되면 새 접수번호, 2026-12-01 113MB → 14MB).
"""

import gzip
import io
import json
import time
import zipfile
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, List, Optional

import requests

API = 'https://opendart.fss.or.kr/api'
CACHE = Path(__file__).resolve().parent / '.cache' / 'dart'


def windows(frm: date, to: date, days: int = 89):
    a = frm
    while a <= to:
        b = min(a + timedelta(days=days), to)
        yield a, b
        a = b + timedelta(days=1)


def list_c001(s: requests.Session, key: str, frm: date, to: date, log=print) -> List[Dict]:
    out = []
    for a, b in windows(frm, to):
        page = 1
        while True:
            r = s.get(f'{API}/list.json', params=dict(crtfc_key=key, bgn_de=a.strftime('%Y%m%d'), end_de=b.strftime('%Y%m%d'),
                                                      pblntf_detail_ty='C001', page_no=page, page_count=100), timeout=(10, 40)).json()
            st = r.get('status')
            if st == '013':          # 조회된 데이터 없음
                break
            if st != '000':
                raise RuntimeError(f'DART list {a}~{b}: {st} {r.get("message")}')
            out += r['list']
            if page >= int(r['total_page']):
                break
            page += 1
            time.sleep(0.15)
        log(f'  DART C001 {a}~{b}: 누적 {len(out)}')
    return out


def estk(s: requests.Session, key: str, corp_code: str, frm: date, to: date) -> List[Dict]:
    """지분증권 주요정보: 접수번호별 {일반사항, 증권의종류, 인수인정보, 자금의사용목적, 매출인에관한사항, 일반청약자환매청구권}"""
    r = s.get(f'{API}/estkRs.json', params=dict(crtfc_key=key, corp_code=corp_code, bgn_de=frm.strftime('%Y%m%d'),
                                                 end_de=to.strftime('%Y%m%d')), timeout=(10, 40)).json()
    if r.get('status') == '013':
        return []
    if r.get('status') != '000':
        raise RuntimeError(f'DART estkRs {corp_code}: {r.get("status")} {r.get("message")}')
    by = {}
    for g in r.get('group', []):
        for x in g.get('list', []):
            by.setdefault(x['rcept_no'], {}).setdefault(g['title'], []).append(x)
    return [{'rcept_no': k, **v} for k, v in sorted(by.items())]


def document(s: requests.Session, key: str, rcept_no: str) -> Optional[str]:
    """원문 XML(가장 큰 파일). .cache/dart/<접수번호>.xml.gz 에 압축해 한 번만 받는다(옛 .xml 도 읽는다)"""
    CACHE.mkdir(parents=True, exist_ok=True)
    gz, plain = CACHE / f'{rcept_no}.xml.gz', CACHE / f'{rcept_no}.xml'
    if gz.exists():
        return gzip.decompress(gz.read_bytes()).decode('utf-8', errors='ignore')
    if plain.exists():
        return plain.read_text(encoding='utf-8', errors='ignore')
    r = s.get(f'{API}/document.xml', params=dict(crtfc_key=key, rcept_no=rcept_no), timeout=(10, 120))
    try:
        z = zipfile.ZipFile(io.BytesIO(r.content))
    except zipfile.BadZipFile:
        msg = r.content[:200].decode('utf-8', 'ignore')
        raise RuntimeError(f'DART document {rcept_no}: zip 아님 — {msg}')
    main = max(z.namelist(), key=lambda n: z.getinfo(n).file_size)
    text = z.read(main).decode('utf-8', errors='ignore')
    gz.write_bytes(gzip.compress(text.encode('utf-8'), 6))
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
