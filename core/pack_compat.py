# -*- coding: utf-8 -*-
"""识别一个资源包「能适配哪些 Minecraft 版本」。

口径全部来自包自己的 `pack.mcmeta`，不猜：

- 老口径：`pack.pack_format`（单值）+ `pack.supported_formats`
  （可以是整数、`{min_inclusive, max_inclusive}`、或混合列表）
- 26.x 新口径：`pack.min_format` / `pack.max_format`（成对出现，独立于上面）

判定某个游戏版本能不能加载这个包，用**那个版本 jar 里的真实格式号**
（`version_catalog.pack_resource` 从 jar 的 version.json 读到）去比，
而不是靠版本名——目录名和内容不符在这台机器上是真实存在的坑。

`_FORMAT_HINTS` 只是给人读的参考表（官方 Pack format 页的常见档），
拿不准的格式号一律只显示数字，不硬套版本名。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

# 资源包格式号 → 大致对应的 MC 版本（参考用，非权威；本机 jar 才是准的）
_FORMAT_HINTS: dict[int, str] = {
    1: "1.6.1–1.8.9",
    3: "1.9–1.10.2",
    4: "1.11–1.12.2",
    5: "1.13–1.14.4",
    6: "1.15–1.16.1",
    7: "1.16.2–1.16.5",
    8: "1.17–1.17.1",
    9: "1.18–1.18.2",
    12: "1.19–1.19.2",
    13: "1.19.3",
    15: "1.20–1.20.1",
    18: "1.20.2",
    22: "1.20.3–1.20.4",
    32: "1.20.5–1.20.6",
    34: "1.21–1.21.1",
    42: "1.21.2–1.21.3",
    46: "1.21.4",
}


def hint_of(fmt: int) -> str:
    return _FORMAT_HINTS.get(fmt, "")


def _as_ranges(supported) -> list[tuple[int, int]]:
    """把 supported_formats 的三种写法都拆成闭区间列表。"""
    out: list[tuple[int, int]] = []

    def add_one(value) -> None:
        if isinstance(value, int):
            out.append((value, value))
        elif isinstance(value, dict):
            lo, hi = value.get("min_inclusive"), value.get("max_inclusive")
            if isinstance(lo, int) and isinstance(hi, int):
                out.append((min(lo, hi), max(lo, hi)))
            elif isinstance(lo, int):
                out.append((lo, lo))
            elif isinstance(hi, int):
                out.append((hi, hi))
        elif isinstance(value, list):
            for item in value:
                add_one(item)

    add_one(supported)
    return out


def merge_ranges(ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """合并重叠/相邻区间，输出升序。"""
    if not ranges:
        return []
    items = sorted((min(a, b), max(a, b)) for a, b in ranges)
    out = [items[0]]
    for lo, hi in items[1:]:
        plo, phi = out[-1]
        if lo <= phi + 1:
            out[-1] = (plo, max(phi, hi))
        else:
            out.append((lo, hi))
    return out


def read_meta(pack_dir: Path | str) -> dict:
    """读 pack.mcmeta，返回 {ok, pack_format, min_fmt, max_fmt, ranges, description, error}。"""
    info = {
        "ok": False,
        "pack_format": None,
        "min_fmt": None,
        "max_fmt": None,
        "ranges": [],
        "description": "",
        "error": "",
    }
    path = Path(pack_dir)
    if not path.is_dir():
        info["error"] = "目录不存在"
        return info
    mc = path / "pack.mcmeta"
    if not mc.is_file():
        info["error"] = "没有 pack.mcmeta（可能不是资源包）"
        return info
    try:
        raw = json.loads(mc.read_text(encoding="utf-8-sig", errors="replace"))
    except Exception as exc:  # noqa: BLE001 — 坏 JSON 直接如实报出来
        info["error"] = f"pack.mcmeta 读不了：{exc}"
        return info

    pack = raw.get("pack") if isinstance(raw, dict) else None
    if not isinstance(pack, dict):
        info["error"] = "pack.mcmeta 里没有 pack 段"
        return info

    pf = pack.get("pack_format")
    if isinstance(pf, int):
        info["pack_format"] = pf
    lo = pack.get("min_format")
    hi = pack.get("max_format")
    if isinstance(lo, int):
        info["min_fmt"] = lo
    if isinstance(hi, int):
        info["max_fmt"] = hi

    ranges: list[tuple[int, int]] = []
    if info["pack_format"] is not None:
        ranges.append((info["pack_format"], info["pack_format"]))
    ranges.extend(_as_ranges(pack.get("supported_formats")))
    info["legacy_ranges"] = merge_ranges(list(ranges))
    modern = None
    if info["min_fmt"] is not None and info["max_fmt"] is not None:
        modern = (min(info["min_fmt"], info["max_fmt"]), max(info["min_fmt"], info["max_fmt"]))
    elif info["max_fmt"] is not None:
        modern = (info["max_fmt"], info["max_fmt"])
    elif info["min_fmt"] is not None:
        modern = (info["min_fmt"], info["min_fmt"])
    info["modern_range"] = modern
    if modern:
        ranges.append(modern)

    info["ranges"] = merge_ranges(ranges)
    desc = pack.get("description")
    if isinstance(desc, str):
        info["description"] = desc
    elif isinstance(desc, dict):
        info["description"] = str(desc.get("text") or "")
    info["ok"] = bool(info["ranges"])
    if not info["ok"]:
        info["error"] = "pack.mcmeta 里没有任何格式号"
    return info


def covers(meta: dict, fmt: int | None) -> bool:
    """格式号 fmt 是否落在包声明的区间里。"""
    if not isinstance(fmt, int):
        return False
    for lo, hi in meta.get("ranges") or []:
        if lo <= fmt <= hi:
            return True
    return False


def installed_matches(meta: dict, versions: list[dict] | None) -> tuple[list[dict], list[dict]]:
    """按本机已装版本的真实格式号分组，返回 (能加载, 不能加载)。"""
    if not meta.get("ok") or not versions:
        return [], []
    yes: list[dict] = []
    no: list[dict] = []
    for item in versions:
        fmt = item.get("pack_resource")
        if not isinstance(fmt, int):
            continue  # 认不出格式的版本（比如非原版 jar）不参与判定
        (yes if covers(meta, fmt) else no).append(item)
    return yes, no


def _range_text(lo: int, hi: int) -> str:
    if lo == hi:
        hint = hint_of(lo)
        return f"{lo}（{hint}）" if hint else str(lo)
    return f"{lo}–{hi}"


def format_text(meta: dict) -> str:
    """人类可读的格式区间描述。

    老口径（pack_format / supported_formats）与 26.x 新键（min/max_format）
    分开写，因为两套编号不是一回事，混成一条区间会让人误读。
    """
    parts = [_range_text(lo, hi) for lo, hi in (meta.get("legacy_ranges") or [])]
    modern = meta.get("modern_range")
    if modern:
        parts.append(_range_text(*modern) + "（26.x 新键）")
    if not parts:  # 兜底：老实按合并后的区间报
        parts = [_range_text(lo, hi) for lo, hi in (meta.get("ranges") or [])]
    return "、".join(parts)


def matched_names(meta: dict, versions: list[dict] | None, limit: int = 8) -> tuple[list[str], list[str]]:
    """能加载 / 需迁移 的版本名（同名目录只报一次，模组整合包常同版本多目录）。"""
    yes, no = installed_matches(meta, versions)

    def names(items: list[dict]) -> list[str]:
        out: list[str] = []
        for item in items:
            name = str(item.get("version_id") or item.get("folder") or "")
            if name and name not in out:
                out.append(name)
        return out[:limit]

    return names(yes), names(no)


def _span_lo(name: str) -> str:
    """把对照表里的名字取成区间起点（`1.20–1.20.1` → `1.20`）。"""
    for sep in ("–", "-", "~"):
        if sep in name:
            return name.split(sep)[0].strip()
    return name.strip()


def _span_hi(name: str) -> str:
    """把对照表里的名字取成区间终点（`1.20–1.20.1` → `1.20.1`）。"""
    for sep in ("–", "-", "~"):
        if sep in name:
            return name.split(sep)[-1].strip()
    return name.strip()


def _strip_colors(text: str) -> str:
    """去掉 `§a` / `§#RRGGBB` 这类原版颜色码，只留可见文字。"""
    return re.sub(r"§#[0-9a-fA-F]{6}|§.", "", text or "")


# description 里作者常直接写版本口径：`[1.14-26.3]`、`1.20.1+`
_DESC_RANGE = re.compile(
    r"\[\s*(\d{1,2}(?:\.\d{1,2}){0,2})\s*[-–~至]\s*(\d{1,2}(?:\.\d{1,2}){0,2})\s*\]"
)
_DESC_PLUS = re.compile(r"(?<![\d.])(\d{1,2}\.\d{1,2}(?:\.\d{1,2})?)\s*\+")


def desc_span(meta: dict) -> str:
    """从包自己的 description 里读出作者自述的版本口径（读不到返回空串）。

    比格式号对照更贴合作者意图：`[1.14-26.3]` → `1.14 – 26.3`，
    `南柯一梦材质包1.20.1+ …` → `1.20.1+`。只是作者写的文字，不做核实。
    """
    text = _strip_colors(str(meta.get("description") or ""))
    if not text:
        return ""
    found = _DESC_RANGE.search(text)
    if found:
        lo, hi = found.group(1), found.group(2)
        return f"{lo} – {hi}" if lo != hi else lo
    found = _DESC_PLUS.search(text)
    if found:
        return f"{found.group(1)}+"
    return ""


def version_span(meta: dict) -> str:
    """一句话的「支持哪些游戏版本」，给卡片这种窄地方用。

    先信包自己的 description（作者自述），读不出来才按格式号近似对照；
    上界认不出（或明显是手误写出的大数，如 `supported_formats: [15, 1024]`
    里的 1024）就写 `x+`，不去假装认识它。
    """
    if not meta.get("ok"):
        return meta.get("error") or "版本未识别"
    said = desc_span(meta)
    if said:
        return said
    ranges = meta.get("legacy_ranges") or meta.get("ranges") or []
    if not ranges:
        return "版本未识别"
    lo = min(r[0] for r in ranges)
    hi = max(r[1] for r in ranges)
    lo_name = hint_of(lo)
    hi_name = hint_of(hi) if hi <= 200 else ""
    if lo == hi:
        return _span_lo(lo_name) if lo_name else f"格式 {lo}"
    if not lo_name:
        return f"格式 {lo}–{hi}"
    start = _span_lo(lo_name)
    if hi_name:
        return f"{start} – {_span_hi(hi_name)}"
    return f"{start}+"


def describe(meta: dict, versions: list[dict] | None = None) -> str:
    """一行结论，给界面直接用。"""
    if not meta.get("ok"):
        return meta.get("error") or "未识别到格式信息"
    text = f"格式 {format_text(meta)}"
    if versions is None:
        return text + " ｜ 本机版本待识别"
    yes, no = matched_names(meta, versions)
    if yes or no:
        text += " ｜ 本机可加载：" + ("、".join(yes) if yes else "无")
        if no:
            text += " ｜ 需先迁移：" + "、".join(no)
    return text


if __name__ == "__main__":  # 手动核对：python pack_compat.py <包目录>
    import sys

    target = sys.argv[1] if len(sys.argv) > 1 else "."
    meta = read_meta(target)
    print(json.dumps(meta, ensure_ascii=False, indent=2))
    print(describe(meta))
