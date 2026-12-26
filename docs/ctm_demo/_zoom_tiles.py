# -*- coding: utf-8 -*-
"""从对照图里裁出十字形的凹角区域，1:1 检查内角收口。"""
from pathlib import Path
from PIL import Image

HERE = Path(__file__).resolve().parent
im = Image.open(HERE / "preview_before_after.png")
print("size", im.size)
# 上下面板各占一半，下面板从 y≈755 开始（标题条 96px + 图高）
w, h = im.size
bs = w // 16
top_off = 96
panel_h = 10 * bs
crop = im.crop((10 * bs - 40, top_off + panel_h + 16 + 96 + 1 * bs - 40,
                14 * bs + 40, top_off + panel_h + 16 + 96 + 4 * bs + 40))
crop = crop.resize((crop.width * 2, crop.height * 2), Image.LANCZOS)
crop.save(HERE / "_zoom_plus.png")
print("crop", crop.size)
