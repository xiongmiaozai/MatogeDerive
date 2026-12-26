# -*- coding: utf-8 -*-
"""两个不同方块相邻时的 CTM 演示：橡木板 vs 云杉木板。

结论先行：`connect` 默认是 `block`（相邻方块 ID 相同才连），所以两种木板
**不会**互相连接，交界处两边各画一道边 -> 双缝。本脚本把这件事渲染出来，
并给出"把缝宽减半"的折中效果。

产物：
  Matoge_CTM_TwoWood/            演示包（两套 5 图，各自 properties）
  preview_two_wood.png           上：标准缝宽（双缝）  下：缝宽减半（读起来像一道板缝）
  preview_two_wood_zoom.png      交界处 2x 放大

用法： python _build_two_wood_demo.py
"""
import json
import shutil
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

S = 1024
DARK_STR = 0.62
LIGHT_STR = 0.30

PACKDIR = Path(r"D:\mc\光影开发\03_材质工作区\发布\1.20.1\Matoge_Hibiki 1024x Pre-alpha（Dev）1.2"
               r"\assets\minecraft\textures\block")
HERE = Path(__file__).resolve().parent
PACK = HERE / "Matoge_CTM_TwoWood"

MATS = {
    "o": ("oak_planks", "oak"),
    "d": ("dark_oak_planks", "dark_oak"),
}


# ------------------------------------------------------------------ 画边
def profiles(band):
    d = np.arange(S, dtype=np.float32)
    seam = np.clip(1.0 - d / (band * 0.62), 0.0, 1.0) ** 0.72
    ridge = np.exp(-((d - band * 0.92) / (band * 0.30)) ** 2)
    return seam * DARK_STR, ridge * LIGHT_STR


def paint_edge(darkmap, lightmap, band, side, span0=0, span1=S, anchor0=True, anchor1=True):
    dark, light = profiles(band)
    idx = np.arange(S, dtype=np.float32)
    f = band * 0.9
    span = ((idx >= span0) & (idx < span1)).astype(np.float32)
    if not anchor0:
        span *= np.clip((idx - span0) / f, 0.0, 1.0)
    if not anchor1:
        span *= np.clip(((span1 - 1) - idx) / f, 0.0, 1.0)

    if side == "top":
        np.maximum(darkmap[0:S, :], dark[:, None] * span[None, :], out=darkmap[0:S, :])
        np.maximum(lightmap[0:S, :], light[:, None] * span[None, :], out=lightmap[0:S, :])
    elif side == "bottom":
        np.maximum(darkmap[::-1, :], dark[:, None] * span[None, :], out=darkmap[::-1, :])
        np.maximum(lightmap[::-1, :], light[:, None] * span[None, :], out=lightmap[::-1, :])
    elif side == "left":
        np.maximum(darkmap[:, 0:S], dark[None, :] * span[:, None], out=darkmap[:, 0:S])
        np.maximum(lightmap[:, 0:S], light[None, :] * span[:, None], out=lightmap[:, 0:S])
    elif side == "right":
        np.maximum(darkmap[:, ::-1], dark[None, :] * span[:, None], out=darkmap[:, ::-1])
        np.maximum(lightmap[:, ::-1], light[None, :] * span[:, None], out=lightmap[:, ::-1])
    else:
        raise ValueError(side)


def make_tile(base_arr, band, edges):
    dark = np.zeros((S, S), np.float32)
    light = np.zeros((S, S), np.float32)
    for e in edges:
        side, a, b = e[0], e[1], e[2]
        a0 = e[3] if len(e) > 3 else True
        a1 = e[4] if len(e) > 4 else True
        paint_edge(dark, light, band, side, a, b, a0, a1)
    out = base_arr * (1.0 - dark[:, :, None]) * (1.0 + light[:, :, None])
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGBA")


def build_tiles(base_arr, band):
    arm = band * 3
    return [
        make_tile(base_arr, band, [("top", 0, S), ("bottom", 0, S), ("left", 0, S), ("right", 0, S)]),
        make_tile(base_arr, band, [("top", 0, S), ("bottom", 0, S)]),
        make_tile(base_arr, band, [("left", 0, S), ("right", 0, S)]),
        make_tile(base_arr, band, [("top", 0, arm, True, False), ("left", 0, arm, True, False),
                                   ("top", S - arm, S, False, True), ("right", 0, arm, True, False),
                                   ("bottom", 0, arm, True, False), ("left", S - arm, S, False, True),
                                   ("bottom", S - arm, S, False, True), ("right", S - arm, S, False, True)]),
        make_tile(base_arr, band, []),
    ]


# ------------------------------------------------------------------ 渲染
def pick_corner(n, w, nw):
    if n and w and nw:
        return 4
    if n and w:
        return 3
    if n:
        return 2
    if w:
        return 1
    return 0


def render(grid, tiles_by_mat, bs, bg=(150, 154, 150), pad=28):
    rows, cols = len(grid), len(grid[0])
    q = bs // 2
    canvas = Image.new("RGBA", (cols * bs + pad * 2, rows * bs + pad * 2), bg + (255,))

    def cell(x, y):
        return grid[y][x] if 0 <= y < rows and 0 <= x < cols else "."

    for y in range(rows):
        for x in range(cols):
            me = cell(x, y)
            if me == ".":
                continue
            px, py = x * bs + pad, y * bs + pad

            # connect=block：只有同 ID 才算相邻连通
            def conn(dx, dy):
                return cell(x + dx, y + dy) == me

            corners = {
                "TL": (conn(0, -1), conn(-1, 0), conn(-1, -1)),
                "TR": (conn(0, -1), conn(1, 0), conn(1, -1)),
                "BL": (conn(0, 1), conn(-1, 0), conn(-1, 1)),
                "BR": (conn(0, 1), conn(1, 0), conn(1, 1)),
            }
            tiles = tiles_by_mat[me]
            for name, (t, b, d) in corners.items():
                idx = pick_corner(t, b, d)
                sx = 0 if name[1] == "L" else q
                sy = 0 if name[0] == "T" else q
                canvas.paste(tiles[idx].crop((sx, sy, sx + q, sy + q)), (px + sx, py + sy))
    return canvas


def font(size):
    for name in ("msyhbd.ttc", "msyh.ttc", "simhei.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def with_caption(img, title, sub=""):
    f1, f2 = font(38), font(26)
    bar = 96 if sub else 66
    out = Image.new("RGB", (img.width, img.height + bar), (28, 28, 30))
    out.paste(img, (0, bar))
    d = ImageDraw.Draw(out)
    d.text((28, 14), title, font=f1, fill=(255, 255, 255))
    if sub:
        d.text((28, 58), sub, font=f2, fill=(170, 175, 185))
    return out


GRID = [
    "................",
    ".ooooodddd......",
    ".ooooodddd......",
    ".ooooodddd......",
    ".ooooodddd......",
    "................",
    "..ooooodddddddd.",
    "..ooooodddddddd.",
    "................",
    "...o.......d....",
]
for _r in GRID:
    assert len(_r) == 16, _r


def build_pack(tiles_by_mat, band):
    for d in (PACK / "assets/minecraft/textures/block",):
        d.mkdir(parents=True, exist_ok=True)
    for key, (tex, folder) in MATS.items():
        ctm = PACK / f"assets/minecraft/optifine/ctm/{folder}"
        ctm.mkdir(parents=True, exist_ok=True)
        for i, t in enumerate(tiles_by_mat[key]):
            t.save(ctm / f"{i}.png")
        (ctm / f"{tex}.properties").write_text(
            f"# Matoge CTM 双材质演示：{tex}\n"
            "method=ctm_compact\n"
            "tiles=0-4\n"
            f"matchBlocks=minecraft:{tex}\n"
            "# connect 默认 block：只和同 ID 的方块连接，所以两种木板交界处不会合并\n"
            "innerSeams=false\n",
            encoding="utf-8")
        shutil.copy2(PACKDIR / f"{tex}.png", PACK / f"assets/minecraft/textures/block/{tex}.png")

    (PACK / "pack.mcmeta").write_text(json.dumps(
        {"pack": {"pack_format": 15,
                  "description": "Matoge CTM Demo · oak + spruce (two materials)"}},
        ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    bases = {}
    for key, (tex, _) in MATS.items():
        im = Image.open(PACKDIR / f"{tex}.png").convert("RGBA")
        if im.size != (S, S):
            im = im.resize((S, S), Image.LANCZOS)
        bases[key] = np.asarray(im, dtype=np.float32)

    BS = 176
    panels = []
    for band, title, sub in [
        (S // 36, "两种木板各自 CTM（connect=block 默认）：交界两边各画一道边 → 双缝",
         "oak_planks 与 dark_oak_planks 是不同 ID，CTM 不会把它们当成同一片"),
        (S // 72, "同一摆放，缝宽减半：双缝读起来接近一条正常板缝",
         "代价是最外圈轮廓的边也变细；不改连接逻辑时这是最省事的折中"),
    ]:
        tiles = {k: build_tiles(bases[k], band) for k in MATS}
        small = {k: [t.resize((BS, BS), Image.LANCZOS) for t in tiles[k]] for k in MATS}
        img = render(GRID, small, BS)
        panels.append(with_caption(img, title, sub))
        if band == S // 36:
            build_pack(tiles, band)
            zoom = img.crop((3 * BS, 0, 9 * BS, 6 * BS))
            zoom = zoom.resize((zoom.width * 2, zoom.height * 2), Image.NEAREST)
            zoom.save(HERE / "preview_two_wood_zoom.png")

    gap = 16
    combo = Image.new("RGB", (panels[0].width, panels[0].height * 2 + gap * 2), (18, 18, 20))
    combo.paste(panels[0], (0, 0))
    combo.paste(panels[1], (0, panels[0].height + gap))
    combo.save(HERE / "preview_two_wood.png")
    print("pack:", PACK)
    print("save:", (HERE / "preview_two_wood.png").stat().st_size // 1024, "KB")


if __name__ == "__main__":
    main()
