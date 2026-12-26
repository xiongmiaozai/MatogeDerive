#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""1.20.1 -> 其它版本 资源包路径适配（以目标版本原版 jar 为真相源）。

默认只做预检（dry-run），不写任何贴图；加 --apply 才落盘。

判定口径（全部拿目标版本原版 jar 的真实路径表核对）：
  1. 路径在目标版本原版里存在            -> KEEP
  2. 命中显式/正则改名规则且目标存在      -> RENAME / SPLIT / CUT8
  3. PBR 通道(_n/_s/_e/_m)跟随基色走     -> CHANNEL（基色改名则通道同步改名）
  4. 自定义路径( CIT 剑图 / _h 高度图 / mcpatcher 天空 ) -> CUSTOM
  5. 目标版本已无、且没有同名候选         -> DROP
  6. 目标版本已无、但有明确新归属         -> NEEDS_DECISION（人工决定）
  7. 其余                                -> UNKNOWN

落盘额外做三件事：
  · 按目标版本改写 pack.mcmeta（pack_format / supported_formats / min_format / max_format）
  · 在 description 追加镜像标注行
  · 写迁移账本 manifests/<ver>_migrate.json + 包内 .matoge.json，并据此 prune 上次残留

用法：
  python version_adapt.py
  python version_adapt.py --apply --target-version 26.3 --out "..."
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import zipfile
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
if __package__ in (None, ""):  # 直接以脚本方式跑（python core/xxx.py）时先把根补进 sys.path
    import sys as _sys0
    from pathlib import Path as _p0
    _sys0.path.insert(0, str(_p0(__file__).resolve().parent.parent))

from paths import ROOT  # noqa: E402  包化后统一用根锚点

TOOL_DIR = ROOT
DEFAULT_SOURCE = Path(
    r"D:\mc\光影开发\03_材质工作区\发布\1.20.1\Matoge_Hibiki 1024x Pre-alpha（Dev）1.2"
)
DEFAULT_JAR = Path(r"D:\mc\PCL\.minecraft\versions\Packtrix\Packtrix.jar")
REPORT_DIR = TOOL_DIR / "reports"
MANIFEST_DIR = TOOL_DIR / "manifests"
SAMPLE = 15

CHANNEL = re.compile(r"_(n|s|e|m)\.png$", re.IGNORECASE)
EXCLUDE_DIRS = ("assets/minecraft/tags/",)      # 资源包不读 tags（tags 属于 data/）
EXCLUDE_NAMES = {".DS_Store", "Thumbs.db"}
PASSTHROUGH = {"pack.mcmeta", "pack.png"}
README_PREFIX = "readme"

EXPLICIT = {
    "assets/minecraft/environment/sun.png":
        "assets/minecraft/textures/environment/celestial/sun.png",
    "assets/minecraft/textures/environment/sun.png":
        "assets/minecraft/textures/environment/celestial/sun.png",
    "assets/minecraft/environment/moon_phases.png":
        "assets/minecraft/textures/environment/celestial/moon_phases.png",
    "assets/minecraft/textures/environment/moon_phases.png":
        "assets/minecraft/textures/environment/celestial/moon_phases.png",
    "assets/minecraft/environment/rain.png":
        "assets/minecraft/textures/environment/rain.png",
    "assets/minecraft/environment/snow.png":
        "assets/minecraft/textures/environment/snow.png",
    "assets/minecraft/textures/entity/enchanting_table_book.png":
        "assets/minecraft/textures/entity/enchantment/enchanting_table_book.png",
    "assets/minecraft/textures/block/chain.png":
        "assets/minecraft/textures/block/iron_chain.png",
    "assets/minecraft/colormap/grass.png":
        "assets/minecraft/textures/colormap/grass.png",
    "assets/minecraft/colormap/foliage.png":
        "assets/minecraft/textures/colormap/foliage.png",
}

# 目标版本已无此路径、且新归属必须由人拍板（不静默丢弃）
NEEDS_DECISION = {
    "assets/minecraft/textures/block/grass.png":
        "旧版草方块顶面；目标版本用 grass_block_top",
    "assets/minecraft/textures/block/rooted_dirt_side.png":
        "旧命名；目标版本只有 rooted_dirt（单图）",
    "assets/minecraft/textures/block/crafting_table_bottom.png":
        "目标版本工作台无底面贴图",
    "assets/minecraft/textures/block/moss_carpet.png":
        "目标版本苔藓地毯模型直接复用 moss_block 贴图，此图无模型引用；要保留观感需改画 moss_block",
    "assets/minecraft/models/block/bamboo_leaves.json":
        "目标版本已移除竹叶模型",
}

REGEX_RULES = [
    (re.compile(r"^assets/minecraft/textures/models/armor/([a-z0-9_]+)_layer_1\.png$"),
     r"assets/minecraft/textures/entity/equipment/humanoid/\1.png"),
    (re.compile(r"^assets/minecraft/textures/models/armor/([a-z0-9_]+)_layer_2\.png$"),
     r"assets/minecraft/textures/entity/equipment/humanoid_leggings/\1.png"),
    (re.compile(r"^assets/minecraft/textures/painting/([a-z0-9_]+)_1\.png$"),
     r"assets/minecraft/textures/painting/\1.png"),
]

SPLIT_RULES = [
    (re.compile(r"^assets/minecraft/textures/block/([a-z0-9_]+_pillar)\.png$"),
     ["assets/minecraft/textures/block/{0}_side.png",
      "assets/minecraft/textures/block/{0}_top.png"]),
]

MOON_CUT = re.compile(r"^assets/minecraft/(?:textures/)?environment/moon_phases(\.png)$")
MOON_ORDER = [
    ["full_moon", "waning_gibbous", "third_quarter", "waning_crescent"],
    ["new_moon", "waxing_crescent", "first_quarter", "waxing_gibbous"],
]

CUSTOM_PREFIXES = ("assets/minecraft/mcpatcher/", "assets/minecraft/optifine/")
CUSTOM_ITEM_HINT = re.compile(r"_sword_|_damascus|/pif\.png$", re.IGNORECASE)
RATIO_TOL = 0.04


# ---------------------------------------------------------------- jar 资料

def load_jar(jar: Path) -> dict:
    """读目标版本 jar：assets 路径表、pack_version、painting_variant 尺寸。"""
    with zipfile.ZipFile(jar) as z:
        names = [n for n in z.namelist() if n.startswith("assets/minecraft/")]
        meta = {}
        try:
            meta = json.loads(z.read("version.json").decode("utf-8"))
        except KeyError:
            pass
        paintings = {}
        for n in z.namelist():
            if n.startswith("data/minecraft/painting_variant/") and n.endswith(".json"):
                try:
                    d = json.loads(z.read(n).decode("utf-8"))
                except Exception:
                    continue
                name = n.rsplit("/", 1)[-1][:-5]
                w, h = d.get("width"), d.get("height")
                if isinstance(w, int) and isinstance(h, int):
                    paintings[name] = (w * 16, h * 16)
            # 26.x 也把画作尺寸放在 assets 侧部分版本
    ref = set(names)
    by_name: dict[str, list[str]] = defaultdict(list)
    for n in names:
        by_name[n.rsplit("/", 1)[-1]].append(n)
    pv = meta.get("pack_version") or {}
    return {
        "version": meta.get("id") or meta.get("name") or "",
        "pack_version": pv,
        "resource_major": pv.get("resource_major"),
        "ref": ref,
        "by_name": by_name,
        "paintings": paintings,
        "path_count": len(ref),
    }


def fingerprint(root: Path) -> str:
    """轻量指纹：(相对路径, 大小) 排序后 SHA1，几千文件毫秒级。"""
    h = hashlib.sha1()
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        if p.name in EXCLUDE_NAMES:
            continue
        rel = str(p.relative_to(root)).replace("\\", "/")
        h.update(f"{rel}\0{p.stat().st_size}\n".encode("utf-8"))
    return "sha1:" + h.hexdigest()


# ---------------------------------------------------------------- 判定

def classify(rel: str, info: dict, source: Path) -> dict:
    ref, by_name, paintings = info["ref"], info["by_name"], info["paintings"]

    m = CHANNEL.search(rel)
    if m:
        return {"kind": "CHANNEL", "base": rel[: m.start()] + ".png", "suffix": rel[m.start():]}

    if rel in ref:
        return {"kind": "KEEP", "prio": 1}

    if rel in NEEDS_DECISION:
        return {"kind": "NEEDS_DECISION", "note": NEEDS_DECISION[rel]}

    if rel in EXPLICIT and EXPLICIT[rel] in ref:
        return {"kind": "RENAME", "targets": [EXPLICIT[rel]], "prio": 2}

    for pat, tpl in REGEX_RULES:
        mm = pat.match(rel)
        if mm:
            tgt = mm.expand(tpl)
            if tgt in ref:
                out = {"kind": "RENAME", "targets": [tgt], "prio": 2}
                if "/painting/" in rel:
                    out.update(_painting_check(rel, tgt, paintings, source))
                return out

    for pat, tpls in SPLIT_RULES:
        mm = pat.match(rel)
        if mm:
            tgts = [t.format(mm.group(1)) for t in tpls]
            if all(t in ref for t in tgts):
                return {"kind": "SPLIT", "targets": tgts, "prio": 2}

    mm = MOON_CUT.match(rel)
    if mm:
        suffix = mm.group(1)
        tgts = _moon_targets(suffix)
        if all(t in ref for t in tgts):
            return {"kind": "CUT8", "targets": tgts, "prio": 2,
                    "note": "4×2 月相拼图 -> 8 张单月相（顺序按目标版本原版逐图比对确认）"}

    if rel.startswith(CUSTOM_PREFIXES):
        return {"kind": "CUSTOM", "prio": 3,
                "note": "OptiFine/mcpatcher 系路径，原样保留，实机验证 Iris 支持"}
    if rel.endswith("_h.png"):
        return {"kind": "CUSTOM", "prio": 3, "note": "自定义高度图（_h），原样保留"}
    if CUSTOM_ITEM_HINT.search(rel):
        return {"kind": "CUSTOM", "prio": 3,
                "note": "CIT 自定义物品贴图，原样保留，实机验证 Iris 支持"}

    name = rel.rsplit("/", 1)[-1]
    hits = [h for h in by_name.get(name, []) if h != rel]
    if hits:
        return {"kind": "UNKNOWN", "candidates": hits[:4],
                "note": "目标版本有同名文件但目录不同，需人工确认"}
    return {"kind": "DROP", "note": "目标版本已无此路径，且无同名候选"}


def _painting_check(rel: str, tgt: str, paintings: dict, source: Path) -> dict:
    """画作：目标版本画幅由 painting_variant 决定，比例不符会被拉伸。"""
    from PIL import Image

    name = tgt.rsplit("/", 1)[-1][:-4]
    want = paintings.get(name)
    f = source / rel
    if not want or not f.is_file():
        return {"note": "高清版覆盖包内同名原版小图，改名后优先采用"}
    try:
        sw, sh = Image.open(f).size
    except Exception:
        return {"note": "高清版覆盖包内同名原版小图（读取尺寸失败）"}
    want_ratio = want[0] / want[1]
    got_ratio = sw / sh
    if abs(got_ratio - want_ratio) / want_ratio > RATIO_TOL:
        return {"kind": "RENAME_RATIO", "targets": [tgt], "prio": 2,
                "note": f"比例不符：源图 {sw}×{sh}（{got_ratio:.2f}），目标画幅 {want[0]}×{want[1]}"
                        f"（{want_ratio:.2f}），进游戏会被拉伸，建议按目标尺寸重画"}
    return {"note": f"画幅匹配（{want[0]}×{want[1]}）"}


# ---------------------------------------------------------------- 扫描

def scan(source: Path, info: dict) -> dict:
    entries: list[dict] = []
    for p in sorted(source.rglob("*")):
        if not p.is_file():
            continue
        rel = str(p.relative_to(source)).replace("\\", "/")
        if p.name in EXCLUDE_NAMES:
            entries.append({"rel": rel, "kind": "EXCLUDE", "note": "系统垃圾文件"})
            continue
        if rel in PASSTHROUGH or p.stem.lower() == README_PREFIX:
            entries.append({"rel": rel, "kind": "PASSTHROUGH"})
            continue
        if any(rel.startswith(d) for d in EXCLUDE_DIRS):
            entries.append({"rel": rel, "kind": "EXCLUDE", "note": "资源包不读取 tags"})
            continue
        if rel.endswith(".png.mcmeta"):
            entries.append({"rel": rel, "kind": "FOLLOW",
                            "base": rel[: -len(".mcmeta")],
                            "note": "动画/闪烁描述，随基色改名"})
            continue
        e = classify(rel, info, source)
        e["rel"] = rel
        entries.append(e)

    # SPLIT：源包自带 _side/_top 时只补缺失的一侧（须先于通道解析）
    have = {e["rel"] for e in entries if e.get("kind") == "KEEP"}
    for e in entries:
        if e.get("kind") != "SPLIT":
            continue
        keep_side = [t for t in e["targets"] if t in have]
        need = [t for t in e["targets"] if t not in have]
        if not need:
            e["kind"] = "SKIP"
            e["note"] = "两侧源包都已单独提供，无需拆分"
            continue
        if keep_side:
            e["targets"] = need
            extra = "已单独提供的一侧沿用源包文件：" + ", ".join(x.rsplit("/", 1)[-1] for x in keep_side)
            e["note"] = (e["note"] + "；" if e.get("note") else "") + extra

    # 通道 / 描述：继承基色结论，并按基色的最终目标同步路径
    by_rel = {e["rel"]: e for e in entries}
    for e in entries:
        if e["kind"] not in ("CHANNEL", "FOLLOW"):
            continue
        base = by_rel.get(e.get("base", ""))
        bk = base["kind"] if base else "MISSING_BASE"
        e["base_kind"] = bk
        e["prio"] = (base or {}).get("prio", 1)
        suffix = e.get("suffix") or (".png.mcmeta" if e["kind"] == "FOLLOW" else "")
        if bk in ("RENAME", "RENAME_RATIO"):
            e["resolved"] = "RENAME"
            e["targets"] = [t[: -len(".png")] + suffix if t.endswith(".png") else t
                            for t in base["targets"]]
        elif bk == "SPLIT":
            e["resolved"] = "SPLIT"
            e["targets"] = [t[: -len(".png")] + suffix for t in base["targets"]]
            e["note"] = "基色一拆二，通道同步复制成两份（同图），需实机确认"
        elif bk == "CUT8":
            e["resolved"] = "CUT8"
            e["targets"] = [t[: -len(".png")] + suffix for t in _moon_targets(suffix)]
            e["note"] = "通道随月相一起切成 8 份"
        elif bk in ("DROP", "MISSING_BASE", "NEEDS_DECISION"):
            e["resolved"] = "DROP" if bk != "NEEDS_DECISION" else "NEEDS_DECISION"
        elif bk == "CUSTOM":
            e["resolved"] = "CUSTOM"
        else:
            e["resolved"] = "KEEP"

    kinds = Counter()
    for e in entries:
        k = e["kind"]
        if k in ("CHANNEL", "FOLLOW"):
            k = "OK(" + e["resolved"] + ")"
        kinds[k] += 1
    return {"entries": entries, "counter": dict(kinds)}


# ---------------------------------------------------------------- 报告

def summarize(data: dict, info: dict) -> str:
    pv = info["pack_version"] or {}
    lines = [f"目标版本 {info['version'] or '?'}｜assets 路径 {info['path_count']} 条"
             f"｜pack_version {pv.get('resource_major')}.{pv.get('resource_minor', 0)}"]
    for k, v in Counter(data["counter"]).most_common():
        lines.append(f"  {k:18s} {v:5d}")
    return "\n".join(lines)


def write_report(data: dict, out: Path, source: Path, jar: Path, info: dict) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    groups: dict[str, list[dict]] = defaultdict(list)
    for e in data["entries"]:
        k = e["kind"]
        if k in ("CHANNEL", "FOLLOW"):
            k = "OK(" + e.get("resolved", "KEEP") + ")"
        groups[k].append(e)

    L = ["1.20.1 -> 目标版本 资源包路径适配 · 预检报告", "=" * 64,
         f"源包 : {source}", f"参考 : {jar}", "状态 : 预检（未写入任何文件）", "",
         summarize(data, info), ""]

    order = ["NEEDS_DECISION", "RENAME_RATIO", "RENAME", "SPLIT", "CUT8", "UNKNOWN",
             "DROP", "CUSTOM", "PASSTHROUGH", "EXCLUDE", "KEEP", "SKIP",
             "OK(KEEP)", "OK(RENAME)", "OK(SPLIT)", "OK(CUT8)", "OK(CUSTOM)",
             "OK(DROP)", "OK(NEEDS_DECISION)"]

    def dump(title: str, items: list[dict]) -> None:
        if not items:
            return
        quiet = title.startswith("OK(") or title in ("KEEP", "EXCLUDE", "PASSTHROUGH")
        shown = items[:SAMPLE] if quiet else items
        L.append("-" * 64)
        L.append(f"【{title}】 {len(items)}" + (f"（只列前 {SAMPLE} 条）" if len(items) > len(shown) else ""))
        for e in shown:
            line = "  " + e["rel"]
            if e.get("targets"):
                line += "\n      -> " + "\n      -> ".join(e["targets"])
            if e.get("candidates"):
                line += "\n      候选: " + ", ".join(e["candidates"])
            if e.get("note"):
                line += f"\n      # {e['note']}"
            L.append(line)
        L.append("")

    for k in order:
        if k in groups:
            dump(k, groups[k])
    for k in sorted(groups):
        if k not in order:
            dump(k, groups[k])

    out.write_text("\n".join(L), encoding="utf-8")
    return out


# ---------------------------------------------------------------- 落盘

def _plan_targets(data: dict) -> tuple[list[tuple[str, str]], set[str], list[dict]]:
    """返回 ([(源相对路径, 目标相对路径)], 本次应存在的目标路径, 需切图项)"""
    pairs: list[tuple[str, str]] = []
    produced: set[str] = set()
    cuts: list[dict] = []
    for e in sorted(data["entries"], key=lambda x: (x.get("prio", 1), x["rel"])):
        rel, kind = e["rel"], e["kind"]
        if kind in ("CHANNEL", "FOLLOW"):
            resolved = e.get("resolved", "KEEP")
            if resolved in ("DROP", "MISSING_BASE", "NEEDS_DECISION"):
                continue
            if resolved == "CUT8":
                produced.update(e["targets"])
                cuts.append(e)
                continue
            targets = e["targets"] if resolved in ("RENAME", "SPLIT") else [rel]
        elif kind in ("KEEP", "PASSTHROUGH", "CUSTOM"):
            targets = [rel]
        elif kind in ("RENAME", "RENAME_RATIO", "SPLIT"):
            targets = e["targets"]
        elif kind == "CUT8":
            produced.update(e["targets"])
            cuts.append(e)
            continue
        else:
            continue
        for t in targets:
            pairs.append((rel, t))
            produced.add(t)
    return pairs, produced, cuts


def _moon_targets(suffix: str = ".png") -> list[str]:
    return [f"assets/minecraft/textures/environment/celestial/moon/{n}{suffix}"
            for row in MOON_ORDER for n in row]


def _cut(src: Path, dest_root: Path, targets: list[str]) -> int:
    from PIL import Image

    im = Image.open(src)
    was_rgb = im.mode != "RGBA"
    im = im.convert("RGBA")
    w, h = im.size
    cw, ch = w // 4, h // 2
    n = 0
    for r, row in enumerate(MOON_ORDER):
        for c in range(4):
            cell = im.crop((c * cw, r * ch, (c + 1) * cw, (r + 1) * ch))
            dst = dest_root / targets[r * 4 + c]
            dst.parent.mkdir(parents=True, exist_ok=True)
            (cell.convert("RGB") if was_rgb else cell).save(dst)
            n += 1
    return n


def rewrite_mcmeta(dest: Path, info: dict, mirror_note: str) -> tuple[int | None, dict]:
    """按目标版本改写 pack.mcmeta，并追加镜像标注行。"""
    mcmeta = dest / "pack.mcmeta"
    data = json.loads(mcmeta.read_text(encoding="utf-8")) if mcmeta.exists() else {"pack": {}}
    pack = data.setdefault("pack", {})
    major = info.get("resource_major")
    if isinstance(major, int):
        if major <= 64:
            sf = pack.get("supported_formats")
            if isinstance(sf, dict):
                sf["min_inclusive"] = min(int(sf.get("min_inclusive", major)), major)
                sf["max_inclusive"] = max(int(sf.get("max_inclusive", major)), major)
            else:
                pack["supported_formats"] = {"min_inclusive": major, "max_inclusive": major}
            pack["pack_format"] = int(pack.get("pack_format", major))
        else:
            cur_min = pack.get("min_format")
            cur_max = pack.get("max_format")
            pack["min_format"] = min(int(cur_min), major) if isinstance(cur_min, int) else major
            pack["max_format"] = max(int(cur_max), major) if isinstance(cur_max, int) else major
    desc = str(pack.get("description", ""))
    if mirror_note and mirror_note not in desc:
        pack["description"] = desc.rstrip() + "\n" + mirror_note
    mcmeta.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return major, data


def apply_plan(data: dict, source: Path, dest: Path, info: dict,
               ledger_path: Path, target_version: str, clean: bool,
               progress=None) -> dict:
    """把计划写进 dest。progress(done, total, phase) 用于界面进度条。

    进度只在"复制/切图"这些真正耗时的步骤上报；写账本、改 mcmeta 很快，不再单独报。
    """
    copied = skipped = removed = 0
    overwritten: dict[str, tuple[str, str]] = {}
    written: dict[str, str] = {}
    pairs, produced, cuts = _plan_targets(data)

    total = len(pairs) + len(cuts)
    done = 0

    def tick(phase: str = "复制", force: bool = False) -> None:
        nonlocal done
        if progress and (force or done % 100 == 0):
            progress(done, max(total, 1), phase)

    for e in cuts:
        copied += _cut(source / e["rel"], dest, e["targets"])
        done += 1
        tick("切图")

    for rel, t in pairs:
        if t in written:
            overwritten[t] = (written[t], rel)
        dst = dest / t
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / rel, dst)
        written[t] = rel
        copied += 1
        done += 1
        tick()

    if progress:
        progress(done, max(total, 1), "复制")

    # prune：只删上次账本记录过、本次不再产出的文件（不碰用户手放的文件）
    if clean and ledger_path.is_file():
        try:
            old = json.loads(ledger_path.read_text(encoding="utf-8"))
            old_files = set(old.get("produced") or [])
            for t in sorted(old_files - produced):
                f = dest / t
                if f.is_file():
                    f.unlink()
                    removed += 1
        except Exception as exc:  # 账本坏了不影响主流程
            print(f"[警告] 读旧账本失败，跳过清理: {exc}")

    for e in data["entries"]:
        if e["kind"] in ("DROP", "NEEDS_DECISION", "UNKNOWN"):
            skipped += 1
        elif e["kind"] in ("CHANNEL", "FOLLOW") and e.get("resolved") in ("DROP", "NEEDS_DECISION"):
            skipped += 1

    # 账本 + 包内标注
    ledger = {
        "target_version": target_version,
        "target_pack_version": info["pack_version"],
        "source": str(source),
        "source_fingerprint": fingerprint(source),
        "migrated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "counts": data["counter"],
        "copied": copied,
        "removed": removed,
        "produced": sorted(produced),
        "entries": [{k: v for k, v in e.items() if k != "prio"} for e in data["entries"]],
    }
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    ledger_path.write_text(json.dumps(ledger, ensure_ascii=False, indent=1), encoding="utf-8")

    stamp = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M")
    dot = {
        "role": "migrated",
        "source": str(source),
        "source_version": "1.20.1",
        "target_version": target_version or info["version"],
        "source_fingerprint": ledger["source_fingerprint"],
        "index_version": f"{info['version']}@assets-{info['path_count']}",
        "migrated_at": ledger["migrated_at"],
        "tool": "MatogeDerive version_adapt",
    }
    (dest / ".matoge.json").write_text(json.dumps(dot, ensure_ascii=False, indent=2) + "\n",
                                       encoding="utf-8")
    note = f"§e[{dot['target_version']} 迁移镜像 · 源 1.20.1 · {stamp}]"
    rewrite_mcmeta(dest, info, note)

    return {"copied": copied, "skipped": skipped, "removed": removed,
            "overwritten": [f"{t}（先 {a}，后 {b}）" for t, (a, b) in overwritten.items()]}


def main() -> int:
    # 管道输出默认是块缓冲，界面会等到进程结束才收到日志——强制按行刷
    try:
        sys.stdout.reconfigure(line_buffering=True)
        sys.stderr.reconfigure(line_buffering=True)
    except Exception:
        pass

    ap = argparse.ArgumentParser(description="1.20.1 -> 目标版本 资源包路径适配")
    ap.add_argument("--source", default=str(DEFAULT_SOURCE))
    ap.add_argument("--jar", default=str(DEFAULT_JAR))
    ap.add_argument("--target-version", default="", help="目标 MC 版本号，用于标注与账本命名")
    ap.add_argument("--report", default="")
    ap.add_argument("--json", default="")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--out", default="")
    ap.add_argument("--no-clean", action="store_true", help="不删除上次账本里残留的文件")
    args = ap.parse_args()

    source, jar = Path(args.source), Path(args.jar)
    if not source.is_dir():
        print(f"[错误] 源包不存在: {source}")
        return 2
    if not jar.is_file():
        print(f"[错误] 参考 jar 不存在: {jar}")
        return 2

    print(f"[阶段] 读目标 jar 路径表：{jar.name}", flush=True)
    info = load_jar(jar)
    tag = args.target_version or info["version"] or "target"
    report_path = Path(args.report) if args.report else REPORT_DIR / f"{tag}_迁移预检.txt"
    json_path = Path(args.json) if args.json else REPORT_DIR / f"{tag}_迁移计划.json"
    ledger_path = MANIFEST_DIR / f"{tag}_migrate.json"

    print(f"[阶段] 扫描源包：{source}", flush=True)
    _pv = info["pack_version"]
    _pv_show = (_pv.get("resource_major") or _pv.get("resource")) if isinstance(_pv, dict) else _pv
    print(f"[阶段] 目标格式：{info['version']} · 资源包格式 {_pv_show} · 路径 {info['path_count']} 条", flush=True)
    data = scan(source, info)
    rpt = write_report(data, report_path, source, jar, info)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps({"target": info["version"], "pack_version": info["pack_version"],
                                     "entries": data["entries"]},
                                    ensure_ascii=False, indent=1), encoding="utf-8")

    print(summarize(data, info))
    print(f"\n报告: {rpt}")

    if args.apply:
        if not args.out:
            print("[错误] --apply 需要同时给 --out")
            return 2
        dest = Path(args.out)
        print(f"\n[阶段] 开始写入：{dest}", flush=True)
        r = apply_plan(data, source, dest, info, ledger_path, tag, not args.no_clean,
                       progress=lambda d, t, p: print(f"[进度] {d}/{t} {p}", flush=True))
        print(f"\n[阶段] 写入完成", flush=True)
        print(f"已写入 {dest}")
        print(f"  复制 {r['copied']} 个文件，跳过 {r['skipped']} 个，清理残留 {r['removed']} 个")
        if r["overwritten"]:
            print(f"  同名目标被覆盖 {len(r['overwritten'])} 处（后者最终生效）:")
            for line in r["overwritten"]:
                print("    -", line)
        print(f"  账本: {ledger_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
