# -*- coding: utf-8 -*-
"""Minecraft 正版身份查询（免登录，只查公开资料）。

用途只有一个：作者在软件里填自己的正版玩家名，软件把他的皮肤头像和 UUID
显示出来，方便核对自己用的是哪个号、顺手复制 UUID 给材质包用。

**不登录、不碰密码、不证明所有权**：任何人填 "Notch" 都能看到 Notch 的头像。
真要证明"这号是我的"，得走微软 OAuth 设备码，那是另一套（见 README）。

端点（2026-12 实测可用，全部公开、免认证）：
  1. https://api.minecraftservices.com/minecraft/profile/lookup/name/<name>
       → {"id": "<32位无横线uuid>", "name": "<当前名>"}；查不到返回 404 / 空体
  2. https://sessionserver.mojang.com/session/minecraft/profile/<uuid>
       → properties[].value 是 base64，解出 textures.SKIN.url / CAPE.url
  3. https://textures.minecraft.net/texture/<hash>
       → skin PNG（64x64 或 64x32，个别 HD 皮肤按 64 的整数倍放大）

档案存工具目录 `mc_identity.json`，头像裁好存 `mc_head.png`，删掉即"清除"。
"""

from __future__ import annotations

import base64
import json
import os
import socket
import time
import urllib.error
import urllib.request
from pathlib import Path

# 中文名玩家也能查，但 URL 里必须转义；这里统一交给 urllib.parse.quote
import urllib.parse
if __package__ in (None, ""):  # 直接以脚本方式跑（python core/xxx.py）时先把根补进 sys.path
    import sys as _sys0
    from pathlib import Path as _p0
    _sys0.path.insert(0, str(_p0(__file__).resolve().parent.parent))

from paths import ROOT  # noqa: E402  包化后统一用根锚点

UA = "MatogeDerive/1.2 (+https://texnavi.com)"
TIMEOUT = 10

LOOKUP_URL = ("https://api.minecraftservices.com/minecraft/profile/lookup/name/")
PROFILE_URL = "https://sessionserver.mojang.com/session/minecraft/profile/"

HERE = ROOT
PATH = HERE / "mc_identity.json"
HEAD_PNG = HERE / "mc_head.png"
EMPTY = {"name": "", "uuid": "", "uuid_dashed": "", "skin_url": "",
         "cape_url": "", "slim": False, "saved_at": 0}


class McError(Exception):
    """四类失败，界面据此说人话。

    offline   连不上 Mojang（断网 / DNS / 证书）
    notfound  没有这个玩家名（改名了、打错了、或者号不存在）
    unavailable  接口回了但结构不对 / 被墙 / 维护中
    error     其它（5xx、皮肤图下不动）
    """

    def __init__(self, kind: str, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.kind = kind
        self.status = status

    def friendly(self) -> str:
        return {
            "offline": "连不上 Mojang（检查网络或代理）",
            "notfound": "没有这个玩家名——检查拼写，或者对方改过名",
            "unavailable": "Mojang 接口暂时不可用，稍后再试",
            "error": "查询失败（Mojang 返回异常）",
        }.get(self.kind, str(self))


def _get(url: str, binary: bool = False):
    req = urllib.request.Request(url, headers={"User-Agent": UA,
                                               "Accept": "*/*"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            body = resp.read()
            code = resp.status
    except urllib.error.HTTPError as exc:
        if exc.code in (404, 400):
            raise McError("notfound", f"HTTP {exc.code}", exc.code) from None
        raise McError("unavailable", f"HTTP {exc.code}", exc.code) from None
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as exc:
        raise McError("offline", str(exc)) from exc
    if code == 204:  # 查不到玩家时旧接口会回 204 空体
        raise McError("notfound", "空结果", code)
    return body if binary else body.decode("utf-8", "replace")


def _dash(uuid32: str) -> str:
    u = (uuid32 or "").replace("-", "")
    if len(u) != 32:
        return uuid32 or ""
    return f"{u[0:8]}-{u[8:12]}-{u[12:16]}-{u[16:20]}-{u[20:32]}"


def lookup(name: str) -> dict:
    """名字 → {name, uuid, uuid_dashed, skin_url, cape_url, slim}"""
    name = (name or "").strip()
    if not name:
        raise McError("notfound", "玩家名是空的")
    if len(name) > 16:
        raise McError("notfound", "玩家名最长 16 个字符")
    body = _get(LOOKUP_URL + urllib.parse.quote(name))
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        raise McError("unavailable", "返回的不是 JSON") from None
    if not isinstance(data, dict) or not data.get("id"):
        raise McError("notfound", "查不到这个玩家名")

    uuid32 = str(data.get("id") or "")
    out = dict(EMPTY)
    out.update({"name": str(data.get("name") or name),
                "uuid": uuid32,
                "uuid_dashed": _dash(uuid32)})

    # 皮肤 / 披风：这一步失败不影响"查到人"这个结果，只是没头像
    try:
        prof = json.loads(_get(PROFILE_URL + uuid32))
        for prop in prof.get("properties") or []:
            if prop.get("name") != "textures":
                continue
            raw = base64.b64decode(str(prop.get("value") or "")).decode(
                "utf-8", "replace")
            tex = json.loads(raw)
            textures = tex.get("textures") or {}
            skin = textures.get("SKIN") or {}
            cape = textures.get("CAPE") or {}
            out["skin_url"] = str(skin.get("url") or "").replace(
                "http://", "https://")
            out["cape_url"] = str(cape.get("url") or "").replace(
                "http://", "https://")
            out["slim"] = str(skin.get("metadata", {}).get("model") or "") == "slim"
    except (McError, json.JSONDecodeError, ValueError):
        pass
    return out


def head_png(skin_url: str) -> bytes:
    """下载皮肤并裁出头部正面（含帽子层），返回 PNG 字节。"""
    if not skin_url:
        raise McError("notfound", "这个号没有自定义皮肤")
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage, QPainter

    data = _get(skin_url, binary=True)
    img = QImage.fromData(data, "PNG")
    if img.isNull():
        raise McError("error", "皮肤图解不开")

    # 官方皮肤 64x64 / 64x32，HD 皮肤按 64 的整数倍放大；统一换回 64 网格
    scale = max(1, img.width() // 64)
    side = 8 * scale

    def cut(x: int, y: int) -> QImage:
        return img.copy(x * scale, y * scale, side, side)

    head = QImage(side, side, QImage.Format_ARGB32)
    head.fill(0)
    painter = QPainter(head)
    painter.drawImage(0, 0, cut(8, 8))          # 头正面
    # 帽子/发型层只有 64x64 起的现代皮肤才有真实内容；旧 64x32 皮肤那片是
    # 不透明纯黑填充，叠上去会把整张脸盖成黑块（Notch 就是这种），所以按高度判。
    if img.height() >= 64 * scale:
        painter.drawImage(0, 0, cut(40, 8))
    painter.end()

    # 像素风：整数倍放大 + 最近邻，别糊成一片
    big = head.scaled(128, 128, Qt.IgnoreAspectRatio, Qt.FastTransformation)
    buf = big.save(str(HEAD_PNG), "PNG")
    if not buf:
        raise McError("error", "头像存不下来（目录不可写？）")
    return HEAD_PNG.read_bytes()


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
    return out


def save(info: dict) -> dict:
    data = dict(EMPTY)
    data.update({k: (info or {}).get(k, EMPTY[k]) for k in EMPTY})
    data["saved_at"] = int(time.time())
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
    for path in (PATH, HEAD_PNG):
        try:
            path.unlink()
        except OSError:
            pass


def has_identity(data: dict | None = None) -> bool:
    data = data if data is not None else load()
    return bool(data.get("uuid"))


if __name__ == "__main__":  # 命令行自查
    import sys

    who = sys.argv[1] if len(sys.argv) > 1 else "Notch"
    got = lookup(who)
    print(json.dumps(got, ensure_ascii=False, indent=2))
    if got.get("skin_url"):
        head_png(got["skin_url"])
        print("头像已存:", HEAD_PNG)
