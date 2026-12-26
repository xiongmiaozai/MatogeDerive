"""扫描本机游戏位置，识别每个 MC 版本的 jar 与资源包格式号。

为什么必须读 jar：Mojang 的 asset index 只有少量全景图（贴图仅 7 张），没有
models/blockstates，`pack_version` 也只在 jar 内 `version.json` 里，manifest
上查不到。所以版本识别一律打开 jar 读 `version.json`，读完即关——不复制、
不缓存、不留在包里。

一个游戏位置（.minecraft）的结构：
    versions/<目录名>/<任意名>.jar   ← 真正的版本 jar（可能多个，取带 version.json 的）
                                /<版本>.json  ← launcher 侧的继承描述，不含 pack_version

目录名与内容不符是真实存在的坑（本机 `%AppData%\\.minecraft\\versions\\Packtrix`
其实是 1.20.1），所以每个版本都带 `mismatch` 标记，界面要显示出来。
"""
from __future__ import annotations

import json
import os
import threading
import time
import zipfile
from pathlib import Path


def candidate_roots() -> list[Path]:
    """常见游戏位置，按"很可能有东西"排序。不存在的会被过滤掉。"""
    raw = [
        r"D:\mc\PCL\.minecraft",
        os.path.expandvars(r"%APPDATA%\.minecraft"),
        os.path.expandvars(r"%USERPROFILE%\.minecraft"),
        os.path.expandvars(r"%USERPROFILE%\curseforge\minecraft"),
        os.path.expandvars(r"%USERPROFILE%\Documents\curseforge\minecraft"),
        os.path.expandvars(r"%APPDATA%\PrismLauncher\instances"),
    ]
    out: list[Path] = []
    seen: set[str] = set()
    for item in raw:
        if not item or "%" in item:
            continue
        p = Path(item)
        try:
            if p.is_dir():
                key = str(p.resolve()).lower()
                if key not in seen:
                    seen.add(key)
                    out.append(p)
        except OSError:
            continue
    return out


def read_version_json(jar: Path) -> dict | None:
    """从 jar 里读 version.json；不是 MC jar 就返回 None。"""
    try:
        with zipfile.ZipFile(jar) as z:
            if "version.json" not in z.namelist():
                return None
            return json.loads(z.read("version.json").decode("utf-8", "replace"))
    except Exception:
        return None


def pack_resource(pack_version) -> int | None:
    """取资源包格式号。新旧两套键名都要认：

    1.20.1 及更早：{"resource": 15, "data": 12}
    26.x：          {"resource_major": 88, "resource_minor": 0, ...}
    """
    if not isinstance(pack_version, dict):
        return None
    for key in ("resource_major", "resource"):
        value = pack_version.get(key)
        if isinstance(value, int):
            return value
    return None


def version_key(version: str) -> tuple:
    """把 '26.2' / '1.20.1' / '1.21.11' 变成可排序的元组；认不出的排最前。"""
    if not version:
        return (-1,)
    parts: list[int] = []
    for chunk in str(version).replace("-", ".").split("."):
        if chunk.isdigit():
            parts.append(int(chunk))
        else:
            break
    return tuple(parts) if parts else (-1,)


def _version_dirs(root: Path) -> list[Path]:
    """把用户选的位置解释成一批版本目录。支持三种输入：

    - 单个 jar          → 用它的父目录
    - 一个 .minecraft   → 取下面的 versions/
    - 一个 versions 目录 → 直接用它
    """
    if root.is_file() and root.suffix.lower() == ".jar":
        return [root.parent]
    versions = root / "versions"
    base = versions if versions.is_dir() else root
    try:
        return sorted((p for p in base.iterdir() if p.is_dir()), key=lambda p: p.name.lower())
    except OSError:
        return []


def scan_versions(root: Path) -> list[dict]:
    """扫一个游戏位置，返回每个版本的识别结果（按版本号新→旧）。"""
    found: list[dict] = []
    for vdir in _version_dirs(Path(root)):
        jars = sorted(vdir.glob("*.jar"), key=lambda p: p.stat().st_size, reverse=True)
        if not jars:
            found.append(
                {
                    "dir": str(vdir),
                    "jar": "",
                    "version_id": "",
                    "pack_resource": None,
                    "folder": vdir.name,
                    "mismatch": False,
                    "size_mb": 0.0,
                    "error": "没有 jar（可能只是资源目录）",
                }
            )
            continue
        picked = None
        meta = None
        for jar in jars:
            meta = read_version_json(jar)
            if meta:
                picked = jar
                break
        if picked is None:
            picked = jars[0]
        version_id = str((meta or {}).get("id") or (meta or {}).get("name") or "")
        folder = vdir.name
        # "1.20.1-Fabric 0.19.5" 这种以版本号开头的目录名不算不符
        mismatch = bool(version_id) and not (
            folder == version_id or folder.startswith(version_id + "-") or folder.startswith(version_id + " ")
        )
        found.append(
            {
                "dir": str(vdir),
                "jar": str(picked),
                "version_id": version_id,
                "pack_resource": pack_resource((meta or {}).get("pack_version")),
                "folder": folder,
                "mismatch": mismatch,
                "size_mb": round(picked.stat().st_size / 1048576, 1) if picked.exists() else 0.0,
                "error": "" if meta else "jar 里没有 version.json（可能不是原版/合并 jar）",
            }
        )
    found.sort(key=lambda item: version_key(item["version_id"] or item["folder"]), reverse=True)
    return found


def scan_many(roots: list[Path]) -> list[dict]:
    """扫多个位置并去重（同一 jar 只留一条）。"""
    seen: set[str] = set()
    out: list[dict] = []
    for root in roots:
        for item in scan_versions(root):
            key = item["jar"] or item["dir"]
            if key.lower() in seen:
                continue
            seen.add(key.lower())
            out.append(item)
    return out


_SCAN_CACHE: dict = {"when": 0.0, "items": []}
_SCAN_LOCK = threading.Lock()


def cached_scan(max_age: float = 120.0, force: bool = False) -> list[dict]:
    """扫全部候选位置并缓存。

    界面里好几处都要「本机有哪些版本」（版本转化页、包适配判定），
    每次真扫一遍要走几千个文件，所以缓存两分钟；force=True 才重扫。
    """
    now = time.time()
    with _SCAN_LOCK:
        if not force and _SCAN_CACHE["items"] and now - _SCAN_CACHE["when"] < max_age:
            return list(_SCAN_CACHE["items"])
    items = scan_many(candidate_roots())
    with _SCAN_LOCK:
        _SCAN_CACHE["when"] = time.time()
        _SCAN_CACHE["items"] = items
    return list(items)


def invalidate_scan_cache() -> None:
    with _SCAN_LOCK:
        _SCAN_CACHE["when"] = 0.0
        _SCAN_CACHE["items"] = []


def label_of(item: dict) -> str:
    """下拉框里显示的一行文字。"""
    ver = item["version_id"] or "未知版本"
    bits = [ver]
    if item["pack_resource"] is not None:
        bits.append(f"格式 {item['pack_resource']}")
    bits.append(item["folder"])
    text = "  |  ".join(bits)
    if item["mismatch"]:
        text += "  ! 目录名与内容不符"
    if item["error"]:
        text += f"  ({item['error']})"
    return text


if __name__ == "__main__":  # 手动核对用：python version_catalog.py [游戏位置...]
    import sys

    roots = [Path(p) for p in sys.argv[1:]] or candidate_roots()
    for root in roots:
        print(f"\n== {root}")
        for row in scan_versions(root):
            print("  " + label_of(row))
            if row["jar"]:
                print(f"     jar: {row['jar']}")
