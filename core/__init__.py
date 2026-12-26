# -*- coding: utf-8 -*-
"""转换内核：尺寸派生、版本迁移、基岩换算。不 import ui，可单独 CLI 跑。"""

import sys as _sys
from pathlib import Path as _Path

_ROOT = str(_Path(__file__).resolve().parent.parent)
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)


