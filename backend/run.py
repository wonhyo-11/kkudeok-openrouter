"""Start the single-process backend (evidence lives in this process's memory only)."""
import logging
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
for noisy in ("httpx", "httpcore"):
    logging.getLogger(noisy).setLevel(logging.WARNING)

import uvicorn  # noqa: E402

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    s = Settings.from_env()
    host = os.environ.get("KKUDEOK_HOST") or "127.0.0.1"
    port = int(os.environ.get("KKUDEOK_PORT") or 8000)
    app = create_app(s)
    cred = s.data_dir / "demo-credentials.txt"
    print(f"끄덕 백엔드: http://{host}:{port}/center  (모드: {'로컬 시연' if s.demo_mode else '실제 연동'})")
    print(f"AI 키: {'설정됨' if s.openrouter_key else '없음'} · 공공데이터 키: {'설정됨' if s.public_data_key else '없음'}")
    print(f"메모 모델: {s.memo_model} · 추천 모델: {s.recommend_model}")
    if cred.exists():
        print(f"시연 계정 파일: {cred}")
    # workers=1: evidence is kept only in this process's memory. access_log off: only path+status are logged by the app.
    uvicorn.run(app, host=host, port=port, workers=1, access_log=False, log_level="info")
