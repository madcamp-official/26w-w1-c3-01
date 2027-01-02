"""Start the server: python -m campdocs"""
import signal
import sys

from . import config
from .store import Store
from .worker import Worker
from .server import serve


def main():
    s = config.load()
    store = Store(s)
    store.recover_after_restart()
    store.cleanup_expired()
    worker = Worker(s, store)
    if s.worker:
        worker.start()
    httpd = serve(s, store)
    print(f"캠프 문서 생성기: http://{s.host}:{s.port}/  (입장 코드: {s.access_code})", flush=True)
    print(f"데이터 폴더: {s.data}  · 하루 제한 {s.daily_limit}회 · 보관 {s.retention_days:g}일 · AI 호출 상한 {s.ai_call_cap}회", flush=True)

    def stop(*_):
        worker.stop()
        httpd.shutdown()
    signal.signal(signal.SIGTERM, lambda *_: (worker.stop(), sys.exit(0)))
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        worker.stop()


if __name__ == "__main__":
    main()
