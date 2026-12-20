"""모든 OS에서 쓰는 실행 진입점:  python run_gpuq.py <명령> --as <로그인 이름> ...
(Linux/macOS에서는 ./gpuq 도 같은 동작)"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
from gpuq.cli import main  # noqa: E402

sys.exit(main())
