# -*- coding: utf-8 -*-
"""本机账号档案：只存 token 与昵称，不存密码。

文件在工具目录下 `account.json`，删掉就等于退出登录。
不加密 token 是权衡后的选择：这机器上任何能读这个文件的程序都能读
WebEngine / 浏览器 cookie，加密反而给出"安全"的错觉；真敏感的操作
（改密码、投稿）仍然要在网站上重新确认。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
if __package__ in (None, ""):  # 直接以脚本方式跑（python core/xxx.py）时先把根补进 sys.path
    import sys as _sys0
    from pathlib import Path as _p0
    _sys0.path.insert(0, str(_p0(__file__).resolve().parent.parent))

from paths import ROOT  # noqa: E402  包化后统一用根锚点

PATH = ROOT / "account.json"
EMPTY = {"token": "", "user": {}, "base": "", "saved_at": 0}


def load() -> dict:
    if not PATH.is_file():
        return dict(EMPTY)
    try:
        data = json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return dict(EMPTY)
    if not isinstance(data, dict):
        return dict(EMPTY)
    out = dict(EMPTY)
    out.update({k: data.get(k, EMPTY[k]) for k in EMPTY})
    if not isinstance(out.get("user"), dict):
        out["user"] = {}
    return out


def save(token: str, user: dict, base: str) -> dict:
    data = {"token": str(token or ""), "user": user or {},
            "base": str(base or ""), "saved_at": int(time.time())}
    try:
        PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                        encoding="utf-8")
        try:
            os.chmod(PATH, 0o600)
        except OSError:
            pass
    except OSError:
        pass
    return data


def clear() -> None:
    try:
        PATH.unlink()
    except OSError:
        pass


def signed_in(data: dict | None = None) -> bool:
    data = data if data is not None else load()
    return bool(data.get("token"))
