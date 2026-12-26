# -*- coding: utf-8 -*-
"""界面层：页面、对话框、主题。只描述长什么样和点了做什么。"""

import sys as _sys
from pathlib import Path as _Path

_ROOT = str(_Path(__file__).resolve().parent.parent)
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)


