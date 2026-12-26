# -*- coding: utf-8 -*-
"""基岩 PBR 包 → Java LabPBR 资源包（反向）。

用途：拿到别人的基岩包（或自己早先转出去的产物），想回 PC 光影里继续调；
或者想拿基岩端 MERS 量化后的数据反推一份 LabPBR 贴图做对照。

口径（这几点是有损的，先说清，别指望和原 Java 包逐字节一致）：

- `_s.R`（perceptual smoothness）← MERS.R（roughness）的反函数：`255*(1-sqrt(rough))`。
  正向换算用的是 `rough = (1-r/255)**2`（见 mers_array），所以这里严格是它的逆。
- `_s.G`（F0）← MERS.R 的金属位：`>=128` 记 `230`（LabPBR 的「金属」档），否则 `0`
  （非金属、F0 用介质默认）。**金属 F0 的具体数值在正向时已经被量化掉了，回不来。**
- `_s.B`（SSS）← MERS.A：`gate + sss*(255-gate)`；sss 为 0 时直接写 0，避免落在阈值边上。
- `_s.A`（emissive mask）← MERS.B 的反函数：`emis=0 → 255`（无发光），否则
  `254*(emis/scale)`，并封在 254 以内。**scale 必须和当初转换用的一致**，默认 0.16。
- `_n`：R/G 原样搬，B 写 255（基岩不存 AO，LabPBR 的 `_n.B` 本来放 AO，这里只能给「无遮蔽」）。

名字与目录：反向查 `bedrock_data.json` 的 name_map，`blocks/`→`block/`、`items/`→`item/`，
其余目录同名；查不到就用同名（可能对不上 Java 的旧名，日志里会列出来）。
"""
from __future__ import annotations

import json
import math
import shutil
from pathlib import Path

import numpy as np
from PIL import Image

import core.bedrock_convert as bc
# 基岩目录 → Java 目录（反向；正向在 bedrock_convert 里是再折一层到 blocks/items）
DIR_BACK = {
    "blocks": "block",
    "items": "item",
}

# Java 侧 pack.mcmeta 的 pack_format：1.20.1 是 15
JAVA_PACK_FORMAT = 15
JAVA_PACK_DESC = "由 MatogeDerive 从基岩 PBR 包反推（MERS → LabPBR _s/_n）"


def _reverse_name_map() -> dict[str, str]:
    """基岩基名 → Java 基名。多对一时取表里先出现的那个（值相同的键里最小的）。"""
    out: dict[str, str] = {}
    for java, bedrock in bc.name_map().items():
        out.setdefault(str(bedrock), str(java))
    return out


def reverse_mers(mers: np.ndarray, opt: dict | None = None) -> np.ndarray:
    """一张 MERS（H×W×4 uint8）→ LabPBR `_s`（H×W×4 uint8）。"""
    opt = opt or {}
    gate = float(bc.data()["mers_defaults"].get("sss_gate") or 65.0)
    escale = float(opt.get("emissive_scale", 0.16)) or 0.16
    metal_value = int(opt.get("metal_value", 230))

    metal = mers[..., 0].astype(np.float64) / 255.0
    emis = mers[..., 1].astype(np.float64) / 255.0
    rough = mers[..., 2].astype(np.float64) / 255.0
    sss = mers[..., 3].astype(np.float64) / 255.0

    # rough = (1 - r/255)^2  →  r = 255 * (1 - sqrt(rough))
    smooth = np.clip(255.0 * (1.0 - np.sqrt(np.clip(rough, 0.0, 1.0))), 0.0, 255.0)

    # metal 位 → LabPBR 的 G：金属档固定值，非金属 0
    g = np.where(metal >= 0.5, float(metal_value), 0.0)

    # emis = (a/254)*escale, a==255 → 无发光  →  反解 a
    with np.errstate(divide="ignore", invalid="ignore"):
        a_raw = 254.0 * (emis / escale)
    a = np.where(emis <= 0.0, 255.0, np.clip(a_raw, 0.0, 254.0))
    a = np.clip(a, 0.0, 255.0)

    # sss = (B - gate)/(255-gate) → B = gate + sss*(255-gate)；sss 为 0 时写 0（不踩阈值）
    b = np.where(sss <= 0.0, 0.0, gate + sss * (255.0 - gate))

    out = np.empty(mers.shape, dtype=np.uint8)
    out[..., 0] = np.floor(smooth + 0.5).astype(np.uint8)
    out[..., 1] = np.floor(np.clip(g, 0, 255) + 0.5).astype(np.uint8)
    out[..., 2] = np.floor(np.clip(b, 0, 255) + 0.5).astype(np.uint8)
    out[..., 3] = np.floor(a + 0.5).astype(np.uint8)
    return out


def reverse_normal(normal: np.ndarray) -> np.ndarray:
    """基岩法线（真 Z）→ LabPBR `_n`（B 放 AO，这里只能写 255 = 无遮蔽）。"""
    out = np.empty(normal.shape, dtype=np.uint8)
    out[..., 0] = normal[..., 0]
    out[..., 1] = normal[..., 1]
    out[..., 2] = 255
    out[..., 3] = 255
    return out


def _load_rgba(path: Path) -> Image.Image:
    if path.suffix.lower() == ".tga":
        return bc.decode_tga(path.read_bytes()).convert("RGBA")
    return Image.open(path).convert("RGBA")


def _java_dir(bedrock_dir: str) -> str:
    head, _, tail = bedrock_dir.partition("/")
    if not tail and head not in DIR_BACK:
        return head
    if head in DIR_BACK:
        return DIR_BACK[head] + ("/" + tail if tail else "")
    return bedrock_dir


SKIP_DIRS = ("models/armor",)


def reverse_pack(
    source: Path | str,
    out_dir: Path | str,
    pack_name: str = "",
    options: dict | None = None,
    progress=None,
    should_stop=None,
) -> dict:
    """把一个基岩包目录反推成 Java 资源包目录（out_dir 里就是包根）。"""
    source = Path(source)
    out_dir = Path(out_dir)
    opt = dict(options or {})
    tex = source / "textures"
    result = {
        "ok": False,
        "out_dir": out_dir,
        "converted": 0,
        "with_normal": 0,
        "with_spec": 0,
        "skipped": 0,
        "failures": [],
        "unmapped": [],
        "armor_skipped": 0,
        "cancelled": False,
    }
    if not tex.is_dir():
        result["failures"].append(f"不是基岩包：找不到 {tex}")
        return result

    reverse = _reverse_name_map()
    java_root = out_dir / "assets" / "minecraft" / "textures"

    # 先收集基色：不算 _mers / _normal / texture_set 的就是基色
    colors: list[Path] = []
    for path in sorted(tex.rglob("*")):
        if not path.is_file():
            continue
        low = path.name.lower()
        if low.endswith(".texture_set.json"):
            continue
        if path.suffix.lower() not in (".tga", ".png", ".jpg"):
            continue
        stem = path.stem
        if stem.endswith("_mers") or stem.endswith("_normal"):
            continue
        # models/armor 两侧分层命名不同（Java 是 <材质>_layer_n.png），硬逆只会出一堆错结构
        crel = str(path.relative_to(tex).parent).replace("\\", "/")
        if any(crel == d or crel.startswith(d + "/") for d in SKIP_DIRS):
            result["armor_skipped"] += 1
            continue
        colors.append(path)

    total = len(colors)
    for index, path in enumerate(colors, 1):
        if should_stop is not None and should_stop():
            result["cancelled"] = True
            break
        rel = path.relative_to(tex)
        bdir = str(rel.parent).replace("\\", "/")
        base = path.stem
        java_base = reverse.get(base, base)
        if base not in reverse:
            result["unmapped"].append(f"{bdir}/{base}")
        jdir = _java_dir(bdir)
        dest_dir = java_root / jdir
        try:
            dest_dir.mkdir(parents=True, exist_ok=True)
            img = _load_rgba(path)
            img.save(dest_dir / f"{java_base}.png", format="PNG")

            mers_path = path.with_name(f"{base}_mers.tga")
            if not mers_path.is_file():
                mers_path = path.with_name(f"{base}_mers.png")
            if mers_path.is_file():
                mers = np.asarray(_load_rgba(mers_path), dtype=np.uint8)
                spec = reverse_mers(mers, opt)
                Image.fromarray(spec, "RGBA").save(dest_dir / f"{java_base}_s.png", format="PNG")
                result["with_spec"] += 1
            else:
                result["skipped"] += 1

            nrm_path = path.with_name(f"{base}_normal.tga")
            if not nrm_path.is_file():
                nrm_path = path.with_name(f"{base}_normal.png")
            if nrm_path.is_file():
                nrm = np.asarray(_load_rgba(nrm_path), dtype=np.uint8)
                nimg = reverse_normal(nrm)
                Image.fromarray(nimg, "RGBA").save(dest_dir / f"{java_base}_n.png", format="PNG")
                result["with_normal"] += 1
            result["converted"] += 1
        except Exception as exc:  # noqa: BLE001 — 一张错不能拖垮整包
            result["failures"].append(f"{bdir}/{base}: {type(exc).__name__}: {exc}")
        if progress is not None:
            progress(index, total, f"{bdir}/{base}")

    # pack.mcmeta + 图标
    mcmeta = {"pack": {"pack_format": JAVA_PACK_FORMAT,
                       "description": opt.get("description") or JAVA_PACK_DESC}}
    (out_dir / "pack.mcmeta").write_text(
        json.dumps(mcmeta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    icon = source / "pack_icon.png"
    if icon.is_file():
        shutil.copyfile(icon, out_dir / "pack.png")

    result["ok"] = not result["failures"] or result["converted"] > 0
    result["total"] = total
    result["pack_name"] = pack_name or source.name
    return result


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 3:
        print("用法：python bedrock_reverse.py <基岩包目录> <输出目录>")
        raise SystemExit(2)
    info = reverse_pack(sys.argv[1], sys.argv[2], pack_name=Path(sys.argv[1]).name)
    print(json.dumps({k: v for k, v in info.items() if k not in ("unmapped", "failures")},
                     ensure_ascii=False, indent=2))
    if info["unmapped"]:
        print(f"未命中反查表（同名输出）：{len(info['unmapped'])} 个，例：{info['unmapped'][:5]}")
    if info["failures"]:
        print("失败：", info["failures"][:5])
