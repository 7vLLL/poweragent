"""支持 `python -m poweragent`。"""
import sys

from .cli import main

sys.exit(main())
