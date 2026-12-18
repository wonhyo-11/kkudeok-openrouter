"""기본 검사 실행기 — 키·과금 없이 임시 DB, 모의 응답(외부 경계만), 가짜 시계로 실행합니다.

    python tests/run_all_checks.py            # 백엔드 전체 검사
    python tests/run_all_checks.py --android  # + Android 단위 테스트(gradlew testDebugUnitTest)

실제 OpenRouter·공공데이터 연동 확인은 tests/live_check.py 로 따로, 명시적으로만 실행합니다.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
PY = BACKEND / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def main() -> int:
    env = {k: v for k, v in os.environ.items()
           if k not in ("KKUDEOK_OPENROUTER_API_KEY", "PUBLIC_DATA_API_KEY", "OPENROUTER_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
    env["PYTHONIOENCODING"] = "utf-8"
    py = str(PY if PY.exists() else sys.executable)
    print("== 백엔드 검사 (모의 외부 경계 · 임시 DB · 가짜 시계) ==", flush=True)
    r = subprocess.run([py, "-m", "pytest", str(BACKEND / "tests"), "-q", "-p", "no:warnings", "-rA"], cwd=BACKEND, env=env,
                       capture_output=True, text=True, encoding="utf-8")
    out = r.stdout + r.stderr
    tail = [ln for ln in out.splitlines() if re.search(r"(passed|failed|error)", ln)]
    print("\n".join(ln for ln in out.splitlines() if ln.startswith(("PASSED", "FAILED", "ERROR"))))
    print(tail[-1] if tail else out[-2000:])
    m = re.search(r"(\d+) passed", out)
    f = re.search(r"(\d+) failed", out)
    e = re.search(r"(\d+) error", out)
    summary = {"backend_passed": int(m.group(1)) if m else 0, "backend_failed": int(f.group(1)) if f else 0,
               "backend_errors": int(e.group(1)) if e else 0}
    rc = r.returncode
    if "--android" in sys.argv:
        print("\n== Android 단위 테스트 ==", flush=True)
        aenv = dict(env)
        aenv.setdefault("JAVA_HOME", r"C:\Program Files\Android\Android Studio\jbr")
        aenv.setdefault("ANDROID_HOME", str(Path.home() / "AppData/Local/Android/Sdk"))
        gw = ROOT / "android-app" / ("gradlew.bat" if os.name == "nt" else "gradlew")
        ar = subprocess.run([str(gw), "testDebugUnitTest", "--console=plain"], cwd=ROOT / "android-app", env=aenv, capture_output=True,
                            text=True, encoding="utf-8", errors="replace", shell=os.name == "nt")
        print("\n".join(ar.stdout.splitlines()[-15:]))
        summary["android_unit_tests"] = "passed" if ar.returncode == 0 else "failed"
        rc = rc or ar.returncode
    else:
        summary["android_unit_tests"] = "not run (use --android)"
    summary["live_integration"] = "not run (tests/live_check.py, explicit opt-in)"
    print("\n요약:", summary)
    return rc


if __name__ == "__main__":
    sys.exit(main())
