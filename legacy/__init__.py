# -*- coding: utf-8 -*-
"""已下线模块（无缝修补）。不接入界面，代码保留供恢复。"""

import sys as _sys
from pathlib import Path as _Path

_ROOT = str(_Path(__file__).resolve().parent.parent)
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)


