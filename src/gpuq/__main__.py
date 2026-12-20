import os
import sys

from .cli import main

try:
    sys.exit(main())
except BrokenPipeError:          # ./gpuq ... | head 처럼 출력이 중간에 끊긴 경우
    os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    sys.exit(0)
