"""MatogeDerive 应用图标构建脚本。

从即梦出的 2048×2048 成图切出图标：自动找非白包围盒、按顶边直线段起点
反推圆角半径、用超采样圆角遮罩做透明角，然后导出多尺寸 PNG / ICO / ICNS。

16/24/32 三个档位不用缩放，而是重绘成「单层蓝框 + 居中实心方块」——
三层同心框在这个尺寸里会糊成一团，缩出来的线宽还会忽 1 忽 2。

用法：
    python build_icon.py <源图.png> [输出目录]
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw

SIZES = [1024, 512, 256, 128, 64, 48, 32, 24, 16]
SMALL = (16, 24, 32)  # 走重绘，不走缩放
SS = 8  # 超采样倍数

BG = (24, 28, 34)  # #181c22，与 theme.DARK["surface"] 同色
ACCENT = (47, 107, 255)  # #2f6bff，theme.LIGHT["accent"]
CORE = (128, 160, 244)  # 小尺寸中心块用浅一档的蓝，和框拉开层次
# size: (外框边距, 线宽, 中心方块边长)，单位是最终像素
SMALL_SPEC = {
    16: (3, 2, 3),
    24: (4, 2, 4),
    32: (5, 2, 6),
}


# ---------- 从成图切图标 ----------

def _fg_mask(img: Image.Image, white: int = 240) -> Image.Image:
    """非白前景遮罩：白底 255、深色图标亮度约 28，阈值取 white-15 足够分开。"""
    return img.convert("L").point(lambda v: 255 if v < white else 0)


def find_bbox(img: Image.Image, white: int = 240) -> tuple[int, int, int, int]:
    """非白区域的包围盒（走 getbbox，C 实现，比逐像素快两个数量级）。"""
    bbox = _fg_mask(img, white).getbbox()
    if not bbox:
        raise SystemExit("没有找到非白区域")
    return bbox


def corner_radius(img: Image.Image, bbox: tuple[int, int, int, int],
                  white: int = 240) -> int:
    """顶边直线段的起点横坐标差就是圆角半径。"""
    l, t, r, _ = bbox
    mask = _fg_mask(img, white)
    row = mask.crop((l, t + 1, r, t + 2)).getbbox()
    return max(0, row[0]) if row else 0


def rounded_alpha(size: int, radius: int) -> Image.Image:
    big = Image.new("L", (size * SS, size * SS), 0)
    ImageDraw.Draw(big).rounded_rectangle(
        (0, 0, size * SS - 1, size * SS - 1), radius=radius * SS, fill=255
    )
    return big.resize((size, size), Image.LANCZOS)


def cut_icon(src: Path) -> Image.Image:
    img = Image.open(src).convert("RGB")
    bbox = find_bbox(img)
    l, t, r, b = bbox
    side = min(r - l, b - t)
    cx, cy = (l + r) // 2, (t + b) // 2
    box = (cx - side // 2, cy - side // 2, cx - side // 2 + side, cy - side // 2 + side)

    radius = corner_radius(img, bbox)
    radius = max(1, round(radius * side / (r - l)))

    icon = img.crop(box).convert("RGBA")
    icon.putalpha(rounded_alpha(side, radius))
    print(f"bbox={bbox} side={side} radius={radius} ({radius / side:.1%})")
    return icon


# ---------- 小尺寸重绘 ----------

def draw_small(size: int) -> Image.Image:
    margin, frame, center = (v * SS for v in SMALL_SPEC[size])
    s = size * SS
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, s - 1, s - 1), radius=round(s * 0.10), fill=BG + (255,))
    d.rectangle((margin, margin, s - 1 - margin, s - 1 - margin),
                outline=ACCENT + (255,), width=round(frame))
    cx = cy = s / 2
    h = center / 2
    d.rectangle((cx - h, cy - h, cx + h, cy + h), fill=CORE + (255,))
    return img.resize((size, size), Image.LANCZOS)


# ---------- 汇总导出 ----------

def preview_sheet(out: Path) -> None:
    zoom, pad = 4, 12
    tiles = []
    for s in (16, 24, 32, 48, 64, 128):
        im = Image.open(out / f"icon_{s}.png")
        tiles.append(im.resize((s * zoom, s * zoom), Image.NEAREST))
    w = sum(t.width for t in tiles) + pad * (len(tiles) + 1)
    h = max(t.height for t in tiles) + pad * 2
    for name, bg in (("sizes_light.png", (255, 255, 255, 255)),
                     ("sizes_dark.png", (24, 28, 34, 255))):
        sheet = Image.new("RGBA", (w, h), bg)
        x = pad
        for t in tiles:
            sheet.alpha_composite(t, (x, pad + (h - pad * 2 - t.height) // 2))
            x += t.width + pad
        sheet.convert("RGB").save(out / name)


def main() -> None:
    src = Path(sys.argv[1])
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(__file__).resolve().parent
    out.mkdir(parents=True, exist_ok=True)

    icon = cut_icon(src)
    master = icon.resize((1024, 1024), Image.LANCZOS)

    for s in SIZES:
        if s in SMALL:
            im = draw_small(s)
        else:
            im = master.resize((s, s), Image.LANCZOS)
        im.save(out / f"icon_{s}.png")
    master.save(out / "icon.png")

    frames = [Image.open(out / f"icon_{s}.png").convert("RGBA")
              for s in (16, 24, 32, 48, 64, 128, 256)]
    frames[-1].save(out / "app.ico",
                    sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)],
                    append_images=frames[:-1])
    try:
        master.save(out / "app.icns")
    except Exception as exc:  # 部分 Pillow 构建不带 ICNS 写入
        print(f"icns 跳过：{exc}")

    preview_sheet(out)
    print("输出：")
    for p in sorted(out.iterdir()):
        if p.is_file():
            print(f"  {p.name} {p.stat().st_size}B")


if __name__ == "__main__":
    main()
