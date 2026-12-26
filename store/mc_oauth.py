# -*- coding: utf-8 -*-
"""微软账号登录（Minecraft 正版验证）：OAuth 设备码全链。

跟 `mc_identity.py` 的分工：
- mc_identity：只查公开档案，填名字就行，**不证明所有权**
- 本模块：真的用你的微软账号走一遍授权，**能证明这个号是你的**，还能拿到正版标记

链路四跳（全部官方端点，2026-12 实测 devicecode 端点可用）：
  ① login.microsoftonline.com/consumers/oauth2/v2.0/devicecode
       scope = "XboxLive.signin offline_access"
       → 6 位码 + https://microsoft.com/link（用户在浏览器输码）
  ② 同域 /token 轮询（grant_type=urn:ietf:params:oauth:grant-type:device_code）
       → MSA access_token + refresh_token
  ③ user.auth.xboxlive.com/user/authenticate   → XBL token + uhs
     xsts.auth.xboxlive.com/xsts/authorize      → XSTS token（这步会检查有没有 Xbox 档案）
  ④ api.minecraftservices.com/authentication/login_with_xbox → Minecraft access_token
     api.minecraftservices.com/minecraft/profile              → 玩家名 / UUID / 皮肤 / 正版标记

**必须先有一个自己的 Azure 应用 client_id**（个人 Microsoft 账户注册，免费）：
  1. https://portal.azure.com → 应用注册 → 新注册
  2. 账户类型选「仅个人 Microsoft 账户」
  3. 身份验证 → 允许公共客户端流 = 是
  4. 复制「应用程序(客户端) ID」

不复用 PCL2 那类别人的 client_id：那是别人的应用标识，冒用会被吊销，也会让授权页
显示成「PCL 请求访问你的账号」。
"""

from __future__ import annotations

import json
import os
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
if __package__ in (None, ""):  # 直接以脚本方式跑（python core/xxx.py）时先把根补进 sys.path
    import sys as _sys0
    from pathlib import Path as _p0
    _sys0.path.insert(0, str(_p0(__file__).resolve().parent.parent))

from paths import ROOT  # noqa: E402  包化后统一用根锚点

TIMEOUT = 15
UA = "MatogeDerive/1.2 (+https://texnavi.com)"

DEVICE_CODE_URL = ("https://login.microsoftonline.com/consumers/oauth2/v2.0/"
                   "devicecode")
TOKEN_URL = "https://login.microsoftonline.com/consumers/oauth2/v2.0/token"
SCOPE = "XboxLive.signin offline_access"

XBL_URL = "https://user.auth.xboxlive.com/user/authenticate"
XSTS_URL = "https://xsts.auth.xboxlive.com/xsts/authorize"
MC_LOGIN_URL = "https://api.minecraftservices.com/authentication/login_with_xbox"
MC_PROFILE_URL = "https://api.minecraftservices.com/minecraft/profile"

PATH = ROOT / "mc_account.json"
EMPTY = {"client_id": "", "refresh_token": "", "mc_access": "",
         "expires_at": 0, "profile": {}, "saved_at": 0}

# XSTS 的 XErr → 人话。这几个必须分开，否则用户只看到"登录失败"没法自救。
XERR_HINTS = {
    "2148916233": "这个微软账号还没建 Xbox 档案。先用它登录一次 xbox.com 创建，再回来登录。",
    "2148916235": "这个微软账号所在地区不支持 Xbox Live（换号或换区）。",
    "2148916236": "这个账号需要在 xbox.com 完成成人验证（韩国地区要求）。",
    "2148916237": "这个账号需要在 xbox.com 完成成人验证（韩国地区要求）。",
    "2148916238": "这是未成年账号，需要家长把它加入 Microsoft 家庭组后才能登录。",
}


class OAuthError(Exception):
    """kind 决定界面怎么说：

    noclient 没填 client_id（这是最常见的一个，要指路到注册页）
    offline  连不上微软
    pending  还在等用户确认（内部用，不抛给界面）
    denied   用户在网页点了拒绝
    expired  这串码过期了
    xbox     微软账号自身的问题（没 Xbox 档案/未成年/地区）——看 hint
    nopurchase 授权成功但这个号没有 Java 版
    error    其它
    """

    def __init__(self, kind: str, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.kind = kind
        self.hint = hint

    def friendly(self) -> str:
        base = {
            "noclient": "还没填 Azure 客户端 ID，微软登录没启用",
            "offline": "连不上微软（检查网络或代理）",
            "denied": "你在网页上点了拒绝",
            "expired": "这串码过期了，重新获取一次",
            "xbox": "这个微软账号不能用来玩 Minecraft",
            "nopurchase": "这个微软账号没有 Java 版正版",
            "error": "微软返回了异常结果",
        }.get(self.kind, str(self))
        return f"{base}——{self.hint}" if self.hint else base


# ---------------------------------------------------------------- HTTP 小工具
def _post(url: str, data: dict, headers: dict | None = None) -> tuple[int, dict, dict]:
    body = urllib.parse.urlencode(data).encode("utf-8")
    hdrs = {"Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json", "User-Agent": UA}
    hdrs.update(headers or {})
    req = urllib.request.Request(url, data=body, headers=hdrs, method="POST")
    return _send(req)


def _post_json(url: str, payload: dict, headers: dict | None = None) -> tuple[int, dict, dict]:
    body = json.dumps(payload).encode("utf-8")
    hdrs = {"Content-Type": "application/json", "Accept": "application/json",
            "User-Agent": UA}
    hdrs.update(headers or {})
    req = urllib.request.Request(url, data=body, headers=hdrs, method="POST")
    return _send(req)


def _get_json(url: str, token: str) -> tuple[int, dict, dict]:
    req = urllib.request.Request(
        url, headers={"Accept": "application/json", "User-Agent": UA,
                      "Authorization": f"Bearer {token}"}, method="GET")
    return _send(req)


def _send(req) -> tuple[int, dict, dict]:
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            raw = resp.read().decode("utf-8", "replace")
            code = resp.status
            headers = {k.lower(): v for k, v in resp.headers.items()}
    except urllib.error.HTTPError as exc:
        code = exc.code
        headers = {k.lower(): v for k, v in (exc.headers or {}).items()}
        try:
            raw = exc.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            raw = ""
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as exc:
        raise OAuthError("offline", str(exc)) from exc
    try:
        data = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        data = {"_raw": raw[:200]}
    if not isinstance(data, dict):
        data = {"_raw": str(data)[:200]}
    return code, data, headers


# ---------------------------------------------------------------- ① 申请设备码
def device_code(client_id: str) -> dict:
    client_id = (client_id or "").strip()
    if not client_id:
        raise OAuthError("noclient", "缺少 client_id")
    code, data, _h = _post(DEVICE_CODE_URL,
                           {"client_id": client_id, "scope": SCOPE})
    if code >= 400:
        desc = str(data.get("error_description") or data.get("error") or code)
        if "AADSTS700038" in desc or "invalid_client" in desc or \
                "unauthorized_client" in desc:
            raise OAuthError(
                "noclient", desc.split("\n")[0],
                "这个 client_id 微软不认。去 portal.azure.com 确认复制的是"
                "「应用程序(客户端) ID」，不是「对象 ID」或「租户 ID」。")
        raise OAuthError("error", desc.split("\n")[0])
    if not data.get("device_code") or not data.get("user_code"):
        raise OAuthError("error", "微软没返回设备码")
    data.setdefault("verification_uri",
                    data.get("verification_url") or "https://microsoft.com/link")
    data.setdefault("interval", 5)
    data.setdefault("expires_in", 900)
    return data


# ---------------------------------------------------------------- ② 轮询换 token
def poll_token(client_id: str, code: str) -> dict | None:
    """还没确认返回 None；确认了返回 {access_token, refresh_token, ...}。"""
    status, data, _h = _post(TOKEN_URL, {
        "client_id": client_id,
        "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
        "device_code": code,
    })
    err = str(data.get("error") or "")
    if status < 400 and data.get("access_token"):
        return data
    if err == "authorization_pending":
        return None
    if err == "slow_down":
        return None
    if err == "authorization_declined":
        raise OAuthError("denied", "授权被拒绝")
    if err in ("expired_token", "code_expired"):
        raise OAuthError("expired", "设备码过期")
    desc = str(data.get("error_description") or err or f"HTTP {status}")
    raise OAuthError("error", desc.split("\n")[0])


def refresh(client_id: str, refresh_token: str) -> dict:
    """用 refresh_token 换新的 MSA access_token。"""
    status, data, _h = _post(TOKEN_URL, {
        "client_id": client_id,
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "scope": SCOPE,
    })
    if status >= 400 or not data.get("access_token"):
        raise OAuthError("error", str(data.get("error_description") or status)[:200])
    return data


# ---------------------------------------------------------------- ③ Xbox Live
def xbl_authenticate(msa_token: str) -> dict:
    status, data, _h = _post_json(XBL_URL, {
        "Properties": {"AuthMethod": "RPS", "SiteName": "user.auth.xboxlive.com",
                       "RpsTicket": f"d={msa_token}"},
        "RelyingParty": "http://auth.xboxlive.com",
        "TokenType": "JWT",
    })
    if status >= 400:
        raise OAuthError("error", f"Xbox Live 认证失败（HTTP {status}）")
    try:
        token = data["Token"]
        uhs = data["DisplayClaims"]["xui"][0]["uhs"]
    except (KeyError, IndexError, TypeError):
        raise OAuthError("error", "Xbox Live 返回结构异常") from None
    return {"token": token, "uhs": uhs}


def xsts_authorize(xbl_token: str) -> dict:
    status, data, headers = _post_json(XSTS_URL, {
        "Properties": {"SandboxId": "RETAIL", "UserTokens": [xbl_token]},
        "RelyingParty": "rp://api.minecraftservices.com/",
        "TokenType": "JWT",
    })
    if status >= 400:
        # XSTS 的失败原因在 XErr 头里，不读它就只剩一句"失败了"
        xerr = str(headers.get("xerr") or data.get("XErr") or "")
        hint = XERR_HINTS.get(xerr, "")
        if hint:
            raise OAuthError("xbox", f"XSTS 拒绝（XErr {xerr}）", hint)
        raise OAuthError("error", f"XSTS 授权失败（HTTP {status}）")
    try:
        return {"token": data["Token"],
                "uhs": data["DisplayClaims"]["xui"][0]["uhs"]}
    except (KeyError, IndexError, TypeError):
        raise OAuthError("error", "XSTS 返回结构异常") from None


# ---------------------------------------------------------------- ④ Minecraft
def mc_login(xsts_token: str, uhs: str) -> str:
    status, data, _h = _post_json(MC_LOGIN_URL, {
        "identityToken": f"XBL3.0 x={uhs};{xsts_token}"})
    if status >= 400 or not data.get("access_token"):
        raise OAuthError("error", f"Minecraft 登录失败（HTTP {status}）")
    return str(data["access_token"])


def mc_profile(mc_token: str) -> dict:
    status, data, _h = _get_json(MC_PROFILE_URL, mc_token)
    if status == 404:
        raise OAuthError("nopurchase", "找不到 Minecraft 档案",
                         "这个微软账号没买过 Java 版，或者还没创建玩家名。")
    if status >= 400 or not data.get("id"):
        raise OAuthError("error", f"取档案失败（HTTP {status}）")
    skins = data.get("skins") or []
    capes = data.get("capes") or []
    return {
        "name": str(data.get("name") or ""),
        "uuid": str(data.get("id") or ""),
        "uuid_dashed": _dash(str(data.get("id") or "")),
        "skin_url": str((skins[0] or {}).get("url") or "") if skins else "",
        "slim": str((skins[0] or {}).get("variant") or "") == "SLIM" if skins else False,
        "cape_url": str((capes[0] or {}).get("url") or "") if capes else "",
    }


def _dash(uuid32: str) -> str:
    u = (uuid32 or "").replace("-", "")
    if len(u) != 32:
        return uuid32 or ""
    return f"{u[0:8]}-{u[8:12]}-{u[12:16]}-{u[16:20]}-{u[20:32]}"


# ---------------------------------------------------------------- 一条龙
def finish_login(client_id: str, msa_token: str, refresh_token: str = "") -> dict:
    """已有 MSA token 时，把 ③④ 跑完，返回 {mc_access, profile, refresh_token}。"""
    xbl = xbl_authenticate(msa_token)
    xsts = xsts_authorize(xbl["token"])
    mc_access = mc_login(xsts["token"], xsts["uhs"])
    profile = mc_profile(mc_access)
    return {"mc_access": mc_access, "profile": profile,
            "refresh_token": refresh_token}


# ---------------------------------------------------------------- 本机档案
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
    if not isinstance(out.get("profile"), dict):
        out["profile"] = {}
    return out


def save(client_id: str, mc_access: str, profile: dict,
         refresh_token: str = "") -> dict:
    data = dict(EMPTY)
    data.update({"client_id": str(client_id or ""),
                 "mc_access": str(mc_access or ""),
                 "refresh_token": str(refresh_token or ""),
                 "profile": profile or {},
                 "expires_at": int(time.time()) + 20 * 3600,  # MC token 约 24h
                 "saved_at": int(time.time())})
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
    return bool((data.get("profile") or {}).get("uuid"))


if __name__ == "__main__":  # 自查：只验端点与 client_id 是否被认可
    import sys

    cid = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        info = device_code(cid)
        print("设备码端点 OK：", info.get("user_code"),
              "→", info.get("verification_uri"))
    except OAuthError as exc:
        print(f"[{exc.kind}] {exc.friendly()}")
