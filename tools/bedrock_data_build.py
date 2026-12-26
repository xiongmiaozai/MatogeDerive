# -*- coding: utf-8 -*-
"""从 LabPBR2VV.html 抽基岩转换用的映射数据，生成 bedrock_data.json。

HTML 里那些常量是手写维护的（作者逐版对着官方 bedrock-samples 核对过），
所以这里不做任何"优化"，原样抽出来落成 JSON，软件只读 JSON。

用法：
    python bedrock_data_build.py "C:\\path\\to\\LabPBR2VV.html"
"""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path
from paths import ROOT  # noqa: E402  包化后统一用根锚点

HERE = ROOT
OUT = HERE / "bedrock_data.json"


def _js_to_py(text: str) -> object:
    """把 JS 对象/数组字面量转成 Python 字面量再 eval。"""
    s = text.strip()
    # 先剥 JS 注释（作者在表里写了不少「为什么」）
    s = re.sub(r"/\*.*?\*/", "", s, flags=re.DOTALL)
    s = re.sub(r"//[^\n]*", "", s)
    s = re.sub(r"^new\s+Set\(", "", s)
    s = re.sub(r"\)\s*$", "", s)
    s = s.replace("true", "True").replace("false", "False").replace("null", "None")
    # 无引号键补引号：{ a: 1, b: 2 } / { 'a': 1 }
    s = re.sub(r"([{,]\s*)([A-Za-z_]\w*)\s*:", r'\1"\2":', s)
    return ast.literal_eval(s)


def grab(html: str, head: str) -> object | None:
    """抓 `const NAME = <literal>;` 里那个字面量。"""
    pattern = re.compile(
        r"const\s+" + re.escape(head) + r"\s*=\s*", re.MULTILINE
    )
    m = pattern.search(html)
    if not m:
        return None
    start = m.end()
    depth = 0
    for i in range(start, len(html)):
        ch = html[i]
        if ch in "{[":
            depth += 1
        elif ch in "}]":
            depth -= 1
            if depth <= 0:
                # 到这一层的闭合符为止（Set(...) 还要吃掉后面的右括号）
                end = i + 1
                tail = html[end:end + 4]
                if tail.startswith(")"):
                    end += 1
                return _js_to_py(html[start:end])
    return None


def main() -> int:
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if src is None or not src.is_file():
        print("用法：python bedrock_data_build.py <LabPBR2VV.html>")
        return 2
    html = src.read_text(encoding="utf-8", errors="replace")

    data = {
        "source": "LabPBR2VV.html",
        "source_note": "映射表由原工具作者按官方 bedrock-samples v1.26.70.23-preview 核对",
        "name_map": grab(html, "BUILTIN_MAP") or {},
        "dir_redirect": grab(html, "DIR_REDIRECT") or {},
        "pbr_dirs": sorted(grab(html, "PBR_DIRS") or []),
        "armor_dirs": grab(html, "ARMOR_DIRS") or {},
        "armor_mat": grab(html, "ARMOR_MAT") or {},
        "armor_mat_baby": grab(html, "ARMOR_MAT_BABY") or {},
        "tga_base": sorted(grab(html, "TGA_BASE") or []),
        "junk_base": sorted(grab(html, "JUNK_BASE") or []),
        "shadowed_by_overlay": sorted(grab(html, "SHADOWED_BY_OVERLAY") or []),
        "texture_set_format": "1.21.30",
        "mers_defaults": {"emissive_scale": 0.16, "metal_cut": 230, "sss_gate": 65},
    }

    missing = [k for k, v in data.items() if v in ({}, [], None) and k not in
               ("source", "source_note", "texture_set_format", "mers_defaults")]
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"写出 {OUT.name}：")
    for key in ("name_map", "dir_redirect", "pbr_dirs", "armor_dirs", "tga_base",
                "junk_base", "shadowed_by_overlay"):
        value = data[key]
        print(f"  {key}: {len(value)}")
    if missing:
        print("⚠ 这些没抽到，检查 HTML 结构：", missing)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
