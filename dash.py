"""범스보드(~/Beom's Dashboard)와 잇는 곳 — 이 사이트가 범스보드에서 빌려 쓰는 것은 모두 여기를 거친다.

범스보드에서 읽기만 하는 것
- 모듈: config(.env 키 — DART_API_KEY·KRX_API_KEY 등)
- DB: dashboard.db(price_daily 일별 종가·시총, quote_live 장중 시세, stock_meta 업종), history.db(hp — 2010년부터 일별 시세·시총)
- 화면: 공용 스크립트·스타일(util.js·plot.js·dartfmt.js·fund.js·stock.js·app.css)과 종목 패널 데이터는 serve.py 가 범스보드 public/ 에서 그대로 내준다

범스보드 폴더를 옮겼으면 환경변수 BEOMS_DASHBOARD 로 알려 준다.
"""

import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DASH = Path(os.environ.get('BEOMS_DASHBOARD') or Path.home() / "Beom's Dashboard")
DASH_DB = DASH / 'db'
DASH_PUBLIC = DASH / 'public'

# 이 폴더가 먼저, 범스보드는 뒤에 — 이름이 겹치면 이 폴더 것이 이긴다(겹치는 이름을 만들지 말 것)
if str(DASH) not in sys.path:
    sys.path.append(str(DASH))


def read_db(name: str) -> sqlite3.Connection:
    """범스보드 DB 를 읽기 전용으로 연다 (쓰기 불가 — 범스보드 수집과 부딪히지 않게)"""
    con = sqlite3.connect(f'file:{DASH_DB / name}?mode=ro', uri=True, timeout=30)
    con.row_factory = sqlite3.Row
    return con


def env(name: str, default: str = '') -> str:
    """이 폴더 .env → 범스보드 config(.env) 순서로 값 하나를 읽는다"""
    f = ROOT / '.env'
    if f.exists():
        for line in f.read_text(encoding='utf-8').splitlines():
            k, _, v = line.strip().partition('=')
            if k.strip() == name and not k.startswith('#'):
                return v.strip().strip('"\'')
    import config  # noqa: F401  (범스보드 .env → 환경변수)
    return os.environ.get(name, default)
