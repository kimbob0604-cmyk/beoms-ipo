#!/usr/bin/env python3
"""매일 갱신: collect.py(KIND·DART) → build.py → build_extra.py → alert.py(@beomjun_ipo_bot) → publish.py(암호 배포). launchd com.kimbob.beomsipo.daily 가 부른다.

  python3 run_daily.py           # 전부
  python3 run_daily.py --build   # 수집 없이 빌드·배포만 (시세만 바뀌었을 때)
  python3 run_daily.py --no-publish
  python3 run_daily.py --no-alert
"""
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PY = sys.executable


def run(*args) -> int:
    t = datetime.now()
    print(f'\n== {t:%Y-%m-%d %H:%M:%S} {" ".join(args)}', flush=True)
    r = subprocess.run([PY, *args], cwd=ROOT)
    print(f'== 끝 {r.returncode} ({(datetime.now() - t).seconds}초)', flush=True)
    return r.returncode


def wait_net(sec: int = 120) -> bool:
    """맥이 잠에서 깨자마자 launchd 가 부르면 DNS 가 아직 안 올라와 수집이 통째로 실패했다(2026-12-01 12:40·18:30) — 최대 2분 기다린다"""
    import socket
    import time
    for i in range(sec // 5):
        try:
            socket.gethostbyname('opendart.fss.or.kr')
            if i:
                print(f'네트워크 올라옴 ({i * 5}초 기다림)', flush=True)
            return True
        except OSError:
            time.sleep(5)
    print('네트워크가 안 올라옴 — 받아 둔 것으로 빌드만', flush=True)
    return False


def main() -> int:
    bad = 0
    net = wait_net() if '--build' not in sys.argv else True
    if '--build' not in sys.argv and net:
        bad |= run('collect.py') != 0          # 수집이 일부 실패해도 빌드는 한다(받아 둔 것으로)
    rc = run('build.py')
    if rc not in (0, 3):                        # 3 = 일부 칸만 비움. 배포까지 하고 끝은 실패로 남긴다
        return 1
    bad |= rc == 3
    run('build_extra.py')                       # S7 보강 칸(테마·락업 뒤 편입·외국인 매집·클라이맥스) → extra.json. 실패해도 나머지는 계속
    if '--no-alert' not in sys.argv:
        run('alert.py')                         # 토큰이 없으면 아무것도 안 보낸다. 실패해도 배포는 한다
    if '--no-publish' not in sys.argv:
        bad |= run('publish.py') != 0
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
