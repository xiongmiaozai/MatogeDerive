# -*- coding: utf-8 -*-
"""账号服务的 HTTP 客户端：只用标准库，不引第三方依赖。

契约见 `docs/account-api.md`。站点还没实现这些接口时，这里统一抛
`ApiError("unavailable")`，软件保持游客态——本地功能一个都不受牵连。

四类失败必须分清，否则界面只能笼统说"失败了"，用户没法判断该找谁：
- offline       ：连不上（断网 / DNS / 证书）
- unavailable   ：连上了但没有这个接口（404、或者回了一坨 HTML）
- unauthorized  ：凭据无效或过期（401/403）
- error         ：其它（5xx、返回体不是预期结构）
"""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_BASE = "https://texnavi.com"
TIMEOUT = 8
UA = ("MatogeDerive/1.2 (+https://texnavi.com) "
      "Python-urllib")


class ApiError(Exception):
    def __init__(self, kind: str, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.kind = kind
        self.status = status

    def friendly(self) -> str:
        return {
            "offline": "连不上站点账号服务（检查网络）",
            "unavailable": "站点还没开通账号接口",
            "unauthorized": "登录已失效，请重新登录",
            "error": "站点返回了异常结果",
        }.get(self.kind, str(self))


def normalize_base(base: str) -> str:
    base = (base or DEFAULT_BASE).strip().rstrip("/")
    if not base.startswith(("http://", "https://")):
        base = "https://" + base
    return base


def _request(method: str, base: str, path: str, payload: dict | None = None,
             token: str = "") -> dict:
    url = normalize_base(base) + path
    data = None
    headers = {"Accept": "application/json", "User-Agent": UA}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            body = resp.read().decode("utf-8", "replace")
            code = resp.status
    except urllib.error.HTTPError as exc:
        code = exc.code
        try:
            body = exc.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            body = ""
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as exc:
        raise ApiError("offline", str(exc)) from exc

    if code in (401, 403):
        raise ApiError("unauthorized", "未授权", code)
    if code in (404, 405, 501):
        raise ApiError("unavailable", f"HTTP {code}", code)
    try:
        data_obj = json.loads(body) if body.strip() else {}
    except json.JSONDecodeError:
        # 站点把 /api/* 也交给了前端路由，返回的是 HTML 页面
        raise ApiError("unavailable", "返回的不是 JSON", code) from None
    if not isinstance(data_obj, dict):
        raise ApiError("error", "返回体不是对象", code)
    if code >= 400:
        raise ApiError("error", str(data_obj.get("message") or f"HTTP {code}"), code)
    return data_obj


# ---------------------------------------------------------------- 接口
def device_code(base: str) -> dict:
    """申请一个设备授权码：软件显示 6 位码，用户在网站上确认后才算登录。

    返回 {device_code, user_code, verify_url, interval, expires_in}
    """
    out = _request("POST", base, "/api/auth/device/code", {})
    for key in ("device_code", "user_code"):
        if not out.get(key):
            raise ApiError("error", f"缺字段 {key}")
    out.setdefault("verify_url", normalize_base(base) + "/device")
    out.setdefault("interval", 3)
    out.setdefault("expires_in", 300)
    return out


def device_token(base: str, code: str) -> dict | None:
    """轮询授权结果。还在等 → None；通过 → {access_token, user}。"""
    out = _request("POST", base, "/api/auth/device/token", {"device_code": code})
    if out.get("pending"):
        return None
    if not out.get("access_token"):
        raise ApiError("error", "没有拿到 access_token")
    out.setdefault("user", {})
    return out


def login_password(base: str, email: str, password: str) -> dict:
    out = _request("POST", base, "/api/auth/login",
                   {"email": email, "password": password})
    if not out.get("access_token"):
        raise ApiError("error", "没有拿到 access_token")
    out.setdefault("user", {})
    return out


def me(base: str, token: str) -> dict:
    out = _request("GET", base, "/api/auth/me", token=token)
    return out.get("user") or {}


def logout(base: str, token: str) -> None:
    try:
        _request("POST", base, "/api/auth/logout", {}, token=token)
    except ApiError as exc:
        # 站点没实现 logout 也别拦着用户退出：本地档案照样清
        if exc.kind not in ("unavailable", "offline"):
            raise
