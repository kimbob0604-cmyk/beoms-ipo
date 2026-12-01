"""db/ipo.db — KIND·DART 에서 받은 원자료. 화면용 JSON 은 build.py 가 여기서 만든다.

표
- kind_review   상장예비심사 (회사·유형·청구일·결과일·상태·주관사)
- kind_offer    공모기업 현황 (신고서 제출일·수요예측·청약·납입·확정공모가·공모금액·상장예정일·주관사·상세 번호)
- kind_listing  신규상장 (상장일·유형·업종·주관사·공모가·공모금액·주요제품·최초상장주식수·종목코드)
- kind_detail   상세 화면 원자료(JSON) — 상장 종목은 회사개요·공모 탭, 공모 중 회사는 공모기업 상세
- dart_filing   증권신고서 계열 공시 목록(C001 지분증권)
- dart_estk     DART 지분증권 주요정보(estkRs) 접수번호별 JSON
- seen          처음 본 날 — '바뀐 것'(새 예심 청구·승인·철회, 새 공시, 상장)을 고르는 데 쓴다
"""

import sqlite3
from pathlib import Path

PATH = Path(__file__).resolve().parent / 'db' / 'ipo.db'

SCHEMA = """
CREATE TABLE IF NOT EXISTS kind_review (
    name TEXT NOT NULL, list_type TEXT, req_date TEXT NOT NULL, result_date TEXT, status TEXT, underwriter TEXT,
    updated_at TEXT, PRIMARY KEY (name, req_date));
CREATE TABLE IF NOT EXISTS kind_offer (
    name TEXT NOT NULL, filed TEXT NOT NULL, bb_from TEXT, bb_to TEXT, sub_from TEXT, sub_to TEXT, pay_date TEXT,
    price REAL, amount_m REAL, list_date TEXT, underwriter TEXT, bz_no TEXT, updated_at TEXT, PRIMARY KEY (name, filed));
CREATE TABLE IF NOT EXISTS kind_listing (
    name TEXT NOT NULL, list_date TEXT NOT NULL, list_type TEXT, sec_type TEXT, industry TEXT, country TEXT, underwriter TEXT,
    par REAL, price REAL, amount_k REAL, product TEXT, shares REAL, isur_cd TEXT, bz_no TEXT, updated_at TEXT,
    PRIMARY KEY (name, list_date));
CREATE TABLE IF NOT EXISTS kind_detail (
    kind TEXT NOT NULL, key TEXT NOT NULL, data TEXT, fetched_at TEXT, PRIMARY KEY (kind, key));
CREATE TABLE IF NOT EXISTS dart_filing (
    rcept_no TEXT PRIMARY KEY, rcept_dt TEXT, corp_code TEXT, corp_name TEXT, stock_code TEXT, corp_cls TEXT,
    report_nm TEXT, flr_nm TEXT);
CREATE INDEX IF NOT EXISTS dart_filing_corp ON dart_filing (corp_code, rcept_dt);
CREATE TABLE IF NOT EXISTS dart_estk (
    corp_code TEXT NOT NULL, rcept_no TEXT NOT NULL, data TEXT, fetched_at TEXT, PRIMARY KEY (corp_code, rcept_no));
CREATE TABLE IF NOT EXISTS seen (
    kind TEXT NOT NULL, key TEXT NOT NULL, first_seen TEXT NOT NULL, info TEXT, PRIMARY KEY (kind, key));
CREATE TABLE IF NOT EXISTS collect_log (
    at TEXT NOT NULL, step TEXT NOT NULL, ok INTEGER, n INTEGER, msg TEXT);
"""


def connect() -> sqlite3.Connection:
    PATH.parent.mkdir(exist_ok=True)
    con = sqlite3.connect(PATH, timeout=30)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con
