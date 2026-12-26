# -*- coding: utf-8 -*-
"""从 version_adapt.py 抽「跨 Minecraft 版本」映射规则表，生成 md。

跑法：python _dump_version_map.py
输出：D:\mc\光影开发\04_文档\j2b_跨版本映射表.md
"""
import ast
import re
from pathlib import Path

SRC = Path(r"D:\mc\光影开发\05_工具\多分辨率转化\version_adapt.py")
DST = Path(r"D:\mc\光影开发\04_文档\j2b_跨版本映射表.md")
src = SRC.read_text(encoding="utf-8")


def block_after(name):
    """取 NAME = <字面量> 的原文片段（按括号配平）。"""
    m = re.search(rf"^{name}\s*=\s*([\{{\[(])", src, re.M)
    if not m:
        return None
    i = m.start(1)
    depth = 0
    for j in range(i, len(src)):
        if src[j] in "{[(":
            depth += 1
        elif src[j] in "}])":
            depth -= 1
            if depth == 0:
                return src[i:j + 1]
    return None


def lit(name):
    seg = block_after(name)
    return ast.literal_eval(seg) if seg else None


def rules(name):
    """解析 [(re.compile(r"..."), r"..."), ...] 这种规则表。"""
    seg = block_after(name) or ""
    pat = re.compile(r're\.compile\(\s*r"((?:[^"\\]|\\.)*)"\s*\)\s*,\s*(r?"(?:[^"\\]|\\.)*"|\[[^\]]*\])', re.S)
    out = []
    for m in pat.finditer(seg):
        raw = m.group(1)
        rhs = m.group(2).strip()
        if rhs.startswith('['):
            items = [i.replace('{0}', '*') for i in re.findall(r'"([^"]+)"', rhs)]
            rhs = ' ＋ '.join(items)
        else:
            rhs = rhs.lstrip('r').strip('"').strip()
        out.append((raw, rhs))
    return out


EXPLICIT = lit("EXPLICIT") or {}
NEEDS_DECISION = lit("NEEDS_DECISION") or {}
MOON_ORDER = lit("MOON_ORDER") or []
EXCLUDE = lit("EXCLUDE_NAMES") or set()
PASSTHROUGH = lit("PASSTHROUGH") or set()
CUSTOM_PREFIXES = lit("CUSTOM_PREFIXES") or ()
RATIO_TOL = re.search(r"^RATIO_TOL\s*=\s*([\d.]+)", src, re.M)
MOON_CUT = re.search(r'^MOON_CUT\s*=\s*re\.compile\(\s*r"((?:[^"\\]|\\.)*)"', src, re.M)
ORDER = re.search(r"^\s*order = \[(.*?)\]", src, re.S | re.M)

L = []
L.append("# 跨 Minecraft 版本 · 资源包路径映射表\n")
L.append("- 抽取源：`05_工具/多分辨率转化/version_adapt.py`")
L.append("- 抽取脚本：`05_工具/多分辨率转化/_dump_version_map.py`（源码改了就重跑）")
L.append("- 方向：以 **1.20.1 包为源**，向目标版本（如 26.3）适配；目标版本原版 jar 为真相源\n")
L.append("## 判定口径（顺序即优先级）\n")
L.append("| # | 条件 | 结果 |")
L.append("|---|---|---|")
for i, row in enumerate([
    ("路径在目标版本原版里存在", "KEEP"),
    ("命中显式/正则改名规则且目标存在", "RENAME / SPLIT / CUT8"),
    ("PBR 通道 `_n/_s/_e/_m` 跟随基色走", "CHANNEL（基色改名则通道同步）"),
    ("自定义路径（CIT 剑图 / `_h` 高度图 / mcpatcher 天空）", "CUSTOM"),
    ("目标版本已无、且无同名候选", "DROP"),
    ("目标版本已无、但有明确新归属", "NEEDS_DECISION（人工拍板）"),
    ("其余", "UNKNOWN"),
], 1):
    L.append(f"| {i} | {row[0]} | `{row[1]}` |")
L.append("")
L.append("优先级数值：`EXPLICIT`/`REGEX`/`SPLIT` 走 `prio=2`，`RENAME_RATIO` 亦为 `prio=2`，字体/画作等特判各自分级；"
         "源码里的排序键顺序："
         "`NEEDS_DECISION → RENAME_RATIO → RENAME → SPLIT → CUT8 → UNKNOWN → OK(*)`。\n")

L.append(f"## 一、显式路径改名 EXPLICIT（{len(EXPLICIT)} 条）\n")
L.append("| # | Java 源路径（1.20.1） | 目标版本路径 |")
L.append("|---|---|---|")
for i, (k, v) in enumerate(sorted(EXPLICIT.items()), 1):
    L.append(f"| {i} | `{k}` | `{v}` |")
L.append("")

L.append(f"## 二、需人工拍板 NEEDS_DECISION（{len(NEEDS_DECISION)} 条，不静默丢弃）\n")
L.append("| # | 源路径 | 原因 / 建议 |")
L.append("|---|---|---|")
for i, (k, v) in enumerate(sorted(NEEDS_DECISION.items()), 1):
    L.append(f"| {i} | `{k}` | {v} |")
L.append("")

rr = rules("REGEX_RULES")
L.append(f"## 三、正则改名 REGEX_RULES（{len(rr)} 条）\n")
L.append("| # | 匹配（源路径） | 替换为 |")
L.append("|---|---|---|")
for i, (pat, rep) in enumerate(rr, 1):
    L.append(f"| {i} | `{pat}` | `{rep}` |")
L.append("")

sr = rules("SPLIT_RULES")
L.append(f"## 四、一图拆两张 SPLIT_RULES（{len(sr)} 条）\n")
L.append("| # | 匹配（源路径） | 拆成 |")
L.append("|---|---|---|")
for i, (pat, rep) in enumerate(sr, 1):
    L.append(f"| {i} | `{pat}` | `{rep}` |")
L.append("")

L.append("## 五、月相裁帧 CUT8\n")
L.append(f"- 匹配：`{MOON_CUT.group(1) if MOON_CUT else '-'}`")
L.append("- 目标版本把 4×2 的月相大图拆成 8 张单图，裁帧顺序（行优先，与游戏内相位对应）：\n")
for i, row in enumerate(MOON_ORDER, 1):
    L.append(f"  - 第 {i} 行：{' → '.join(f'`{x}`' for x in row)}")
L.append("")

L.append("## 六、画作比例校验 RENAME_RATIO\n")
L.append(f"- 源图宽高比与目标版本 `painting_variant` 声明尺寸的比例差 > **{RATIO_TOL.group(1) if RATIO_TOL else '0.04'}** 时标记 `RENAME_RATIO`，")
L.append("  进游戏会被拉伸，提示按目标尺寸重画；比例在容差内则只改名。\n")

L.append("## 七、其它常量\n")
L.append(f"- `EXCLUDE_NAMES`：{'、'.join(f'`{x}`' for x in sorted(EXCLUDE))}（垃圾文件，直接排除）")
L.append(f"- `PASSTHROUGH`：{'、'.join(f'`{x}`' for x in sorted(PASSTHROUGH))}（原样透传）")
L.append(f"- `CUSTOM_PREFIXES`：{'、'.join(f'`{x}`' for x in CUSTOM_PREFIXES)}（自定义目录，走 CUSTOM 不迁移）")
L.append("")

L.append("## 八、与另一张表的关系\n")
L.append("| 表 | 文件 | 管什么 |")
L.append("|---|---|---|")
L.append("| Java → 基岩版（VV） | `多分辨率转化/bedrock_data.json`（`name_map` 522 条、`dir_redirect` 16 条…） | 跨**平台/版本格式**改名、PBR 目录、`.tga` 名单 |")
L.append("| 跨 Minecraft 版本（本表） | `多分辨率转化/version_adapt.py` | 同一平台内 1.20.1 → 目标版本的路径迁移 |")
L.append("")
L.append("两张表互不替代：基岩转换走 `bedrock_data.json`，版本迁移走 `version_adapt.py`；PBR 通道（`_n/_s/_e/_m`）在两条链路上都是**跟随基色**改名。")

DST.write_text("\n".join(L) + "\n", encoding="utf-8")
print(DST, DST.stat().st_size, "bytes")
print("EXPLICIT", len(EXPLICIT), "NEEDS_DECISION", len(NEEDS_DECISION), "REGEX", len(rr), "SPLIT", len(sr), "MOON", len(MOON_ORDER))

