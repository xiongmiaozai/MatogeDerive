# -*- coding: utf-8 -*-
"""用 Matoge_Hibiki 的橡木板做一套 CTM 演示（ctm_compact 5 图）。

产物：
  Matoge_CTM_Demo/                     可直接放进 resourcepacks 的演示包（1.20.1）
    pack.mcmeta
    assets/minecraft/textures/block/oak_planks.png     基色（自包含，脱离母包也能看）
    assets/minecraft/optifine/ctm/planks/0.png..4.png   ctm_compact 的 5 张图
    assets/minecraft/optifine/ctm/planks/oak_planks.properties
  preview_before_after.png             无 CTM（每格都包边）vs CTM（连通）对照
  preview_5tiles.png                   5 张图各自的含义

设计：沿"开口边"画倒角包边（暗缝 + 亮棱），凹角（内角）只画短臂，
所以连通处无缝、断开处有边框，正好体现 CTM 的作用。

用法： python _build_plank_ctm_demo.py
"""
import json
import shutil
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

S = 1024                     # 母包分辨率
BAND = max(4, S // 36)       # 缝宽 ~28px
ARM = None                   # 运行时按 BAND 计算：内角只补角上那一小块"收口"
DARK_STR = 0.62
LIGHT_STR = 0.30

SRC = Path(r"D:\mc\光影开发\03_材质工作区\发布\1.20.1\Matoge_Hibiki 1024x Pre-alpha（Dev）1.2"
           r"\assets\minecraft\textures\block\oak_planks.png")
HERE = Path(__file__).resolve().parent
PACK = HERE / "Matoge_CTM_Demo"
CTM_DIR = PACK / "assets/minecraft/optifine/ctm/planks"


# ---------------------------------------------------------------- 画边
def profiles(n=S):
    """倒角断面：贴边是深缝，往里一条亮棱，再回到平面（像刨出来的板边）。"""
    d = np.arange(n, dtype=np.float32)
    seam = np.clip(1.0 - d / (BAND * 0.62), 0.0, 1.0) ** 0.72
    ridge = np.exp(-((d - BAND * 0.92) / (BAND * 0.30)) ** 2)
    return seam * DARK_STR, ridge * LIGHT_STR


def paint_edge(darkmap, lightmap, side, span0=0, span1=S, anchor0=True, anchor1=True):
    """在 side 边（top/bottom/left/right）画一段包边。

    span0..span1 为沿边范围；anchor* 为真表示该端顶到角落、不做收尾淡出
    （整条边必须两端都 anchor，否则拐角会缺一小截）。
    """
    dark, light = profiles()
    idx = np.arange(S, dtype=np.float32)
    f = BAND * 0.9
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


def make_tile(base_arr, edges):
    dark = np.zeros((S, S), np.float32)
    light = np.zeros((S, S), np.float32)
    for e in edges:
        side, a, b = e[0], e[1], e[2]
        anchor0 = e[3] if len(e) > 3 else True
        anchor1 = e[4] if len(e) > 4 else True
        paint_edge(dark, light, side, a, b, anchor0, anchor1)
    out = base_arr * (1.0 - dark[:, :, None]) * (1.0 + light[:, :, None])
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGBA")


def build_tiles(base):
    # 内角只需要把"两段相邻边框在角上对不齐的那个小缺口"补上：
    # 长度取 3 个缝宽，两端都向内收尾，视觉上就是角上一小块补丁。
    arm = BAND * 3
    tiles = [
        # 0 孤立：四边全包
        make_tile(base, [("top", 0, S), ("bottom", 0, S), ("left", 0, S), ("right", 0, S)]),
        # 1 横向中段：只包上下（左右开口）
        make_tile(base, [("top", 0, S), ("bottom", 0, S)]),
        # 2 纵向中段：只包左右
        make_tile(base, [("left", 0, S), ("right", 0, S)]),
        # 3 内角：四个角各补一小块，锚在角落、向内收尾
        make_tile(base, [("top", 0, arm, True, False), ("left", 0, arm, True, False),
                         ("top", S - arm, S, False, True), ("right", 0, arm, True, False),
                         ("bottom", 0, arm, True, False), ("left", S - arm, S, False, True),
                         ("bottom", S - arm, S, False, True), ("right", S - arm, S, False, True)]),
        # 4 满连：不画边
        make_tile(base, []),
    ]
    return tiles


# ---------------------------------------------------------------- 拼贴渲染
def pick_corner(n_conn, w_conn, nw_conn):
    """返回 (图块号, 象限) —— 象限 TL/TR/BL/BR。"""
    if n_conn and w_conn and nw_conn:
        return 4
    if n_conn and w_conn:
        return 3
    if n_conn:
        return 2      # 上方连、左方断 -> 需要左边框 -> 纵向图块
    if w_conn:
        return 1      # 左方连、上方断 -> 需要上边框 -> 横向图块
    return 0


def render(grid, tiles_small, bs, bg=(150, 154, 150), use_ctm=True):
    rows, cols = len(grid), len(grid[0])
    q = bs // 2
    canvas = Image.new("RGBA", (cols * bs, rows * bs), bg + (255,))

    def solid(x, y):
        return 0 <= y < rows and 0 <= x < cols and grid[y][x] == "#"

    for y in range(rows):
        for x in range(cols):
            if not solid(x, y):
                continue
            px, py = x * bs, y * bs
            if not use_ctm:
                canvas.paste(tiles_small[0], (px, py))
                continue
            # 四个角的判定：本面所在的水平/垂直邻居 + 对角
            corners = {
                "TL": (solid(x, y - 1), solid(x - 1, y), solid(x - 1, y - 1)),
                "TR": (solid(x, y - 1), solid(x + 1, y), solid(x + 1, y - 1)),
                "BL": (solid(x, y + 1), solid(x - 1, y), solid(x - 1, y + 1)),
                "BR": (solid(x, y + 1), solid(x + 1, y), solid(x + 1, y + 1)),
            }
            for name, (t, b, d) in corners.items():
                idx = pick_corner(t, b, d)
                sx = 0 if name[1] == "L" else q
                sy = 0 if name[0] == "T" else q
                canvas.paste(tiles_small[idx].crop((sx, sy, sx + q, sy + q)),
                             (px + sx, py + sy))
    return canvas


def font(size):
    for name in ("msyhbd.ttc", "msyh.ttc", "simhei.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def with_caption(img, title, sub=""):
    f1, f2 = font(40), font(28)
    bar = 96 if sub else 70
    out = Image.new("RGB", (img.width, img.height + bar), (28, 28, 30))
    out.paste(img, (0, bar))
    d = ImageDraw.Draw(out)
    d.text((28, 18), title, font=f1, fill=(255, 255, 255))
    if sub:
        d.text((28, 62), sub, font=f2, fill=(170, 175, 185))
    return out


# ---------------------------------------------------------------- 主流程
def main():
    base_img = Image.open(SRC).convert("RGBA")
    if base_img.size != (S, S):
        base_img = base_img.resize((S, S), Image.LANCZOS)
    base = np.asarray(base_img, dtype=np.float32)

    for p in (CTM_DIR, PACK / "assets/minecraft/textures/block"):
        p.mkdir(parents=True, exist_ok=True)

    tiles = build_tiles(base)
    for i, t in enumerate(tiles):
        t.save(CTM_DIR / f"{i}.png")

    shutil.copy2(SRC, PACK / "assets/minecraft/textures/block/oak_planks.png")

    (CTM_DIR / "oak_planks.properties").write_text(
        "# Matoge CTM 演示：橡木板，5 图 ctm_compact\n"
        "method=ctm_compact\n"
        "tiles=0-4\n"
        "matchBlocks=minecraft:oak_planks\n"
        "# 边框本身是画在图里的，内边缘不需要再补接缝\n"
        "innerSeams=false\n",
        encoding="utf-8")

    (PACK / "pack.mcmeta").write_text(json.dumps(
        {"pack": {"pack_format": 15,
                  "description": "Matoge CTM Demo · oak_planks (ctm_compact)"}},
        ensure_ascii=False, indent=2), encoding="utf-8")

    grid = [
        "................",
        ".####.......#...",
        ".####......###..",
        ".####.......#...",
        ".####...........",
        "................",
        "......##........",
        "................",
        "....##..##..##..",
        "................",
    ]
    for r in grid:
        assert len(r) == len(grid[0]), "每行长度要一致"

    BS = 176
    small = [t.resize((BS, BS), Image.LANCZOS) for t in tiles]
    before = render(grid, small, BS, use_ctm=False)
    after = render(grid, small, BS, use_ctm=True)

    gap = 16
    W = before.width
    combo = Image.new("RGB", (W, before.height + after.height + gap * 3), (18, 18, 20))
    combo.paste(with_caption(before, "关闭 CTM：每格自带边框，网格感明显",
                             "等同于把包边直接烤进 oak_planks.png"), (0, 0))
    combo.paste(with_caption(after, "开启 CTM：连接处无缝，只有轮廓有边框",
                             "method=ctm_compact  tiles=0-4  matchBlocks=minecraft:oak_planks"),
                (0, before.height + gap * 2))
    combo.save(HERE / "preview_before_after.png")

    # 5 张图含义条
    TW = 300
    pad = 20
    strip = Image.new("RGB", ((TW + pad) * 5 + pad, TW + 132), (246, 246, 246))
    d = ImageDraw.Draw(strip)
    names = [("0.png", "孤立：四边全包"), ("1.png", "横向中段：包上下"),
             ("2.png", "纵向中段：包左右"), ("3.png", "内角：四角短臂"),
             ("4.png", "满连：不画边")]
    ft, fs = font(26), font(20)
    for i, (fn, desc) in enumerate(names):
        x = pad + i * (TW + pad)
        strip.paste(tiles[i].resize((TW, TW), Image.LANCZOS), (x, pad))
        d.text((x, pad + TW + 8), fn, font=ft, fill=(20, 20, 20))
        d.text((x, pad + TW + 44), desc, font=fs, fill=(90, 90, 90))
    d.text((pad, 8 + TW + 84), "ctm_compact：这 5 张各切成 4 个象限（共 20 块），运行时按邻接关系重新拼",
           font=fs, fill=(60, 60, 60))
    strip.save(HERE / "preview_5tiles.png")

    print("pack :", PACK)
    for f in sorted(HERE.glob("preview_*.png")):
        print("save :", f.name, f.stat().st_size // 1024, "KB")


if __name__ == "__main__":
    main()
