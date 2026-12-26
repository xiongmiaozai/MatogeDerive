# -*- coding: utf-8 -*-
"""生成 CTM 参考用的编号脚手架图（不替代官方模板，只标编号与切分位置）。

产出：
  ctm_compact_quadrants.png   ctm_compact 的 5 张图 → 20 个象限（0-19）编号图
  ctm_overlay_21_template.png overlay 的 7x3 网格，0-16 使用、17-20 未使用

用法： python _gen_templates.py
"""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parent
CELL = 96
GAP = 14
PAD = 24
WHITE = (252, 252, 252)
LINE = (70, 70, 70)
GRID = (170, 170, 170)
DARK = (40, 40, 40)
UNUSED_FILL = (198, 198, 198)
TITLE_FILL = (20, 20, 20)


def font(size):
    # 优先带中文字形的字体，否则中文会渲染成方框
    for name in ("msyhbd.ttc", "msyh.ttc", "simhei.ttf", "arialbd.ttf", "segoeui.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def cell_num(draw, box, text, f):
    w = draw.textlength(text, font=f)
    x = box[0] + (box[2] - box[0] - w) / 2
    y = box[1] + (box[3] - box[1]) / 2 - f.size * 0.62
    draw.text((x, y), text, font=f, fill=DARK)


def compact_quadrants():
    tiles = 5
    W = PAD * 2 + tiles * CELL + (tiles - 1) * GAP
    H = PAD * 2 + 34 + CELL + 26
    img = Image.new("RGB", (W, H), (246, 246, 246))
    d = ImageDraw.Draw(img)
    ft = font(22)
    fs = font(15)
    fnum = font(26)
    d.text((PAD, PAD - 6), "ctm_compact: 5 张图 = 20 个象限 (0-19)", font=ft, fill=TITLE_FILL)
    for i in range(tiles):
        x0 = PAD + i * (CELL + GAP)
        y0 = PAD + 34
        box = (x0, y0, x0 + CELL, y0 + CELL)
        d.rectangle(box, fill=WHITE, outline=LINE, width=2)
        mx = (box[0] + box[2]) // 2
        my = (box[1] + box[3]) // 2
        d.line((mx, box[1], mx, box[3]), fill=GRID, width=1)
        d.line((box[0], my, box[2], my), fill=GRID, width=1)
        base = i * 4
        quads = [(box[0], box[1], mx, my), (mx, box[1], box[2], my),
                 (box[0], my, mx, box[3]), (mx, my, box[2], box[3])]
        for q, qb in zip(range(4), quads):
            cell_num(d, qb, str(base + q), fnum)
        label = f"{i}.png"
        lw = d.textlength(label, font=fs)
        d.text((x0 + (CELL - lw) / 2, y0 + CELL + 8), label, font=fs, fill=(70, 70, 70))
    img.save(OUT / "ctm_compact_quadrants.png")


def overlay_grid():
    cols, rows = 7, 3
    W = PAD * 2 + cols * CELL + (cols - 1) * GAP
    H = PAD * 2 + 34 + rows * CELL + (rows - 1) * GAP + 26
    img = Image.new("RGB", (W, H), (246, 246, 246))
    d = ImageDraw.Draw(img)
    ft = font(22)
    fs = font(15)
    fnum = font(26)
    d.text((PAD, PAD - 6), "method=overlay: 7 x 3 网格，0-16 使用", font=ft, fill=TITLE_FILL)
    for r in range(rows):
        for c in range(cols):
            idx = r * cols + c
            x0 = PAD + c * (CELL + GAP)
            y0 = PAD + 34 + r * (CELL + GAP)
            box = (x0, y0, x0 + CELL, y0 + CELL)
            if idx <= 16:
                d.rectangle(box, fill=WHITE, outline=LINE, width=2)
                cell_num(d, box, str(idx), fnum)
            else:
                d.rectangle(box, fill=UNUSED_FILL, outline=LINE, width=2)
                t = "未使用"
                tw = d.textlength(t, font=fs)
                d.text((x0 + (CELL - tw) / 2, y0 + CELL / 2 - 8), t, font=fs, fill=(90, 90, 90))
    d.text((PAD, H - 24), "第 17-20 格为保留空位，不要放图", font=fs, fill=(90, 90, 90))
    img.save(OUT / "ctm_overlay_21_template.png")


if __name__ == "__main__":
    compact_quadrants()
    overlay_grid()
    print("done:", OUT)
