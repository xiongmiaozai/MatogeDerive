# -*- coding: utf-8 -*-
"""MatogeDerive 演示片渲染器（代码逐帧渲染 → ffmpeg 合成）。

设计原则
--------
1. 界面部分全部用**真实截图**，不重绘假 UI——观众认得出真假。
2. 只有两类东西是程序画的：软件里本来就没有的画面（开场数字、通道拆条、法线球、落版），
   以及绝不能假手于人的动效（数字滚动、镜头推近、四连切）。数字滚动用派生任务的真实口径。
3. 没有配音。信息由字幕承担，节奏由镜头长度承担。

用法
----
    python tools/demo_film/render_demo.py            # 出全片 mp4
    python tools/demo_film/render_demo.py --stills   # 只出每镜关键帧 PNG（快速检查构图）
"""

from __future__ import annotations

import argparse
import math
import os
import subprocess
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TESTS = os.path.join(ROOT, "tests")
ASSETS = os.path.join(ROOT, "assets", "icon")
OUT_DIR = os.path.join(ROOT, "docs", "demo")

W, H = 1920, 1080
FPS = 30
DURATION = 38.0

# ── 设计令牌：跟软件本体同一套 ────────────────────────────────────────────
NAVY = (15, 76, 156)
NAVY_DEEP = (10, 45, 102)
ACCENT = (30, 111, 217)
ACCENT_SOFT = (232, 241, 253)
BG_LIGHT = (238, 241, 246)
BG_LIGHT2 = (226, 231, 240)
INK = (23, 32, 48)
INK_MUTED = (108, 120, 138)
WHITE = (255, 255, 255)

FONT_CN = "C:/Windows/Fonts/msyh.ttc"
FONT_CN_BOLD = "C:/Windows/Fonts/msyhbd.ttc"
FONT_MONO = "C:/Windows/Fonts/consola.ttf"

_font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}


def font(path: str, size: int) -> ImageFont.FreeTypeFont:
    key = (path, size)
    if key not in _font_cache:
        _font_cache[key] = ImageFont.truetype(path, size)
    return _font_cache[key]


# ── 缓动 ────────────────────────────────────────────────────────────────
def clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return lo if v < lo else hi if v > hi else v


def span(t: float, start: float, dur: float) -> float:
    """把绝对时间映射成 0..1 的镜头内进度。"""
    if dur <= 0:
        return 1.0 if t >= start else 0.0
    return clamp((t - start) / dur)


def ease_out(p: float) -> float:
    return 1 - (1 - p) ** 3


def ease_in(p: float) -> float:
    return p ** 3


def ease_in_out(p: float) -> float:
    return 3 * p * p - 2 * p * p * p


def ease_out_back(p: float, k: float = 1.7) -> float:
    return 1 + (k + 1) * (p - 1) ** 3 + k * (p - 1) ** 2


def lerp(a: float, b: float, p: float) -> float:
    return a + (b - a) * p


def lerp_color(c1, c2, p: float):
    return tuple(int(round(lerp(c1[i], c2[i], p))) for i in range(3))


# ── 画布工具 ────────────────────────────────────────────────────────────
def vgrad(size, top, bottom) -> Image.Image:
    w, h = size
    col = np.zeros((h, 1, 3), dtype=np.uint8)
    for y in range(h):
        p = y / max(1, h - 1)
        col[y, 0] = [int(round(lerp(top[i], bottom[i], p))) for i in range(3)]
    return Image.fromarray(np.repeat(col, w, axis=1), "RGB")


def rounded_mask(size, radius: int) -> Image.Image:
    w, h = size
    s = 4
    m = Image.new("L", (w * s, h * s), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, w * s - 1, h * s - 1), radius=radius * s, fill=255)
    return m.resize((w, h), Image.LANCZOS)


def with_shadow(img: Image.Image, radius: int = 14, blur: int = 36, alpha: int = 78,
                offset: tuple[int, int] = (0, 18)) -> Image.Image:
    """给图片加圆角 + 投影，返回带透明边的 RGBA。"""
    pad = blur * 2
    w, h = img.size
    canvas = Image.new("RGBA", (w + pad * 2, h + pad * 2), (0, 0, 0, 0))
    mask = rounded_mask((w, h), radius)
    shadow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    sh = Image.new("RGBA", (w, h), (12, 22, 38, alpha))
    shadow.paste(sh, (pad + offset[0], pad + offset[1]), mask)
    shadow = shadow.filter(ImageFilter.GaussianBlur(blur))
    canvas.alpha_composite(shadow)
    body = img.convert("RGBA")
    body.putalpha(mask)
    canvas.alpha_composite(body, (pad, pad))
    return canvas


def paste_alpha(base: Image.Image, layer: Image.Image, xy: tuple[int, int]) -> None:
    base.alpha_composite(layer, (int(xy[0]), int(xy[1])))


def draw_text(draw: ImageDraw.ImageDraw, xy, text, f, fill, anchor="la", alpha=255):
    if alpha >= 255:
        draw.text(xy, text, font=f, fill=fill, anchor=anchor)
    else:
        r, g, b = fill[:3]
        draw.text(xy, text, font=f, fill=(r, g, b, alpha), anchor=anchor)


def text_width(text: str, f) -> int:
    return int(f.getlength(text))


# ── 素材 ────────────────────────────────────────────────────────────────
_shot_cache: dict[str, Image.Image] = {}


def shot(name: str, box: tuple[int, int] | None = None) -> Image.Image:
    """读真实截图；box 给定时按目标尺寸缩放（2560x1600 等比）。"""
    key = f"{name}|{box}"
    if key in _shot_cache:
        return _shot_cache[key]
    img = Image.open(os.path.join(TESTS, name)).convert("RGB")
    if box:
        img = img.resize(box, Image.LANCZOS)
    _shot_cache[key] = img
    return img


def icon_img(size: int) -> Image.Image:
    ic = Image.open(os.path.join(ASSETS, "icon_512.png")).convert("RGBA")
    return ic.resize((size, size), Image.LANCZOS)


def draw_cursor(canvas: Image.Image, x: float, y: float, scale: float = 1.0,
                press: float = 0.0) -> None:
    """画一个箭头光标；press 0..1 控制按下时的收缩。"""
    s = 26 * scale * (1 - 0.14 * press)
    pts = [(0, 0), (0, 34), (8, 26), (13, 38), (19, 36), (14, 24), (23, 23)]
    pts = [(x + px * s / 26, y + py * s / 26) for px, py in pts]
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.polygon(pts, fill=(255, 255, 255, 255), outline=(24, 32, 46, 255), width=2)
    canvas.alpha_composite(layer)


def ripple(canvas: Image.Image, x: float, y: float, p: float) -> None:
    """点击涟漪，p 0..1。"""
    if p <= 0 or p >= 1:
        return
    r = 10 + 46 * ease_out(p)
    a = int(190 * (1 - p))
    layer = Image.new("RGBA", (int(r * 2 + 8), int(r * 2 + 8)), (0, 0, 0, 0))
    ImageDraw.Draw(layer).ellipse((4, 4, r * 2 + 3, r * 2 + 3),
                                  outline=(30, 111, 217, a), width=max(2, int(4 * (1 - p)) + 1))
    paste_alpha(canvas, layer, (x - r - 4, y - r - 4))


def camera(img: Image.Image, cx: float, cy: float, zoom: float, out_size=(W, H)) -> Image.Image:
    """以 (cx, cy)（原图像素）为中心，按 zoom 放大裁剪后铺满 out_size。"""
    w, h = img.size
    vw, vh = w / zoom, h / zoom
    x0 = clamp(cx - vw / 2, 0, max(0, w - vw))
    y0 = clamp(cy - vh / 2, 0, max(0, h - vh))
    crop = img.crop((int(x0), int(y0), int(x0 + vw), int(y0 + vh)))
    return crop.resize(out_size, Image.LANCZOS)


def window_layer(img: Image.Image, scale: float = 1.0, radius: int = 16) -> Image.Image:
    """把截图包成带圆角投影的窗口。"""
    w, h = img.size
    size = (int(w * scale), int(h * scale))
    body = img.resize(size, Image.LANCZOS)
    return with_shadow(body, radius=radius, blur=30, alpha=90, offset=(0, 16))


IMG_PAD = 60   # with_shadow(blur=30) 的透明边宽度，算内容坐标时要扣掉


def paste_centered(canvas: Image.Image, lay: Image.Image, dy: int = 0) -> tuple[float, float, float, float]:
    """居中贴入（可竖向偏移），返回**截图内容区**的 (x, y, w, h)（已扣除投影透明边）。"""
    x = (W - lay.width) / 2
    y = (H - lay.height) / 2 + dy
    paste_alpha(canvas, lay, (x, y))
    return (x + IMG_PAD, y + IMG_PAD, lay.width - 2 * IMG_PAD, lay.height - 2 * IMG_PAD)


def win_point(win, rx: float, ry: float) -> tuple[float, float]:
    """把截图的相对坐标（0..1）映射到画布坐标。"""
    x, y, w, h = win
    return x + w * rx, y + h * ry


# ── 字幕与品牌 ──────────────────────────────────────────────────────────
def subtitle(canvas: Image.Image, text: str, alpha: float = 1.0, y: int = 966,
             text_alpha: int = 255) -> None:
    if alpha <= 0.01 or not text:
        return
    f = font(FONT_CN, 38)
    tw = text_width(text, f)
    pad_x, pad_y = 40, 18
    box_w, box_h = tw + pad_x * 2, 38 + pad_y * 2
    x = (W - box_w) // 2
    layer = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.rounded_rectangle((0, 0, box_w - 1, box_h - 1), radius=box_h // 2,
                        fill=(15, 26, 43, int(214 * alpha)))
    d.text((box_w // 2, box_h // 2), text, font=f, anchor="mm",
           fill=(255, 255, 255, int(text_alpha * alpha)))
    canvas.alpha_composite(layer, (x, y))


def brand(canvas: Image.Image, alpha: float = 0.5) -> None:
    f = font(FONT_CN, 24)
    draw_text(ImageDraw.Draw(canvas), (W - 44, H - 34), "MatogeDerive",
              f, (255, 255, 255), anchor="rs", alpha=int(255 * alpha))


# ── 法线球（程序渲染，用来看「坡度」到底改变了什么） ──────────────────────
_SPHERE_CACHE: dict[int, Image.Image] = {}


def normal_sphere(strength: float, size: int = 420) -> Image.Image:
    """渲染一颗带凹凸的球，strength 0..1 控制高度幅度（模拟坡度档位）。"""
    key = int(round(strength * 100))
    if key in _SPHERE_CACHE:
        return _SPHERE_CACHE[key]

    r = size // 2
    ys, xs = np.mgrid[0:size, 0:size]
    nx = (xs - r + 0.5) / r
    ny = (ys - r + 0.5) / r
    rr = nx * nx + ny * ny
    inside = rr <= 1.0
    nz = np.sqrt(np.clip(1.0 - rr, 0, 1))

    amp = 0.05 + 0.55 * strength
    freq = 5.5
    hgt = amp * np.sin(freq * nx) * np.cos(freq * ny)

    # 高度场梯度 → 法线扰动（简化的等高线烘焙口径）
    dhy, dhx = np.gradient(hgt)
    k = 3.0
    vx, vy, vz = -dhx * k, -dhy * k, np.ones_like(nz)
    ln = np.sqrt(vx * vx + vy * vy + vz * vz)
    vx, vy, vz = vx / ln, vy / ln, vz / ln

    # 侧上方光（越侧越能看出起伏）
    lx, ly, lz = -0.58, -0.44, 0.69
    ndl = np.clip(vx * lx + vy * ly + vz * lz, 0, 1)
    shade = 0.16 + 0.84 * ndl
    shade = shade * (1.0 + 0.28 * (hgt / amp))      # 凹处压暗，起伏更立体
    rim = np.clip(1.0 - nz, 0, 1) * 0.50
    base = np.array([212, 220, 232], dtype=np.float64)
    rgb = base[None, None, :] * (np.clip(shade, 0.10, 1.45)[:, :, None] ** 0.95)
    rgb = rgb * (1 - rim[:, :, None] * 0.5)
    # 高光
    spec = np.clip(ndl, 0, 1) ** 24 * 255 * 0.35
    rgb = rgb + spec[:, :, None]

    arr = np.clip(rgb, 0, 255).astype(np.uint8)
    # 边缘抗锯齿
    edge = np.clip((1.0 - rr) * r * 0.5, 0, 1)
    alpha = (edge * 255).astype(np.uint8)
    img = Image.fromarray(np.dstack([arr, alpha[..., None]]).astype(np.uint8), "RGBA")
    _SPHERE_CACHE[key] = img
    return img


# ── 场景：开场 ──────────────────────────────────────────────────────────
def scene_intro(canvas: Image.Image, t: float) -> None:
    """0.0–3.2s：深蓝底上一个 1024，从模糊拉焦到清晰，网格向外点亮。"""
    p = span(t, 0.0, 1.6)
    grid_p = span(t, 0.3, 1.9)

    # 网格
    step = 48
    d = ImageDraw.Draw(canvas)
    cx, cy = W / 2, H / 2 - 20
    radius = 90 + grid_p * 1500
    for gx in range(0, W + step, step):
        for gy in range(0, H + step, step):
            dist = math.hypot(gx - cx, gy - cy)
            if dist > radius:
                continue
            fade = clamp(1.0 - dist / max(1.0, radius))
            a = int(66 * fade * grid_p)
            if a <= 2:
                continue
            d.ellipse((gx - 1.6, gy - 1.6, gx + 1.6, gy + 1.6), fill=(120, 170, 240, a))

    # 数字：模糊 → 清晰（前半段保持虚焦，靠拉焦感）
    f = font(FONT_CN_BOLD, 300)
    label = "1024"
    blur = (1 - p) ** 2 * 34
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    ld.text((W // 2, H // 2 - 30), label, font=f, anchor="mm",
            fill=(255, 255, 255, int(255 * clamp(p * 1.6))))
    if blur > 0.4:
        layer = layer.filter(ImageFilter.GaussianBlur(blur))
    canvas.alpha_composite(layer)

    # 下方小字
    sub_p = span(t, 0.9, 0.9)
    if sub_p > 0:
        f2 = font(FONT_CN, 40)
        d.text((W // 2, H // 2 + 150), "源包分辨率", font=f2, anchor="mm",
               fill=(150, 190, 240, int(230 * sub_p)))


def scene_pack(canvas: Image.Image, t: float) -> None:
    """3.2–7.0s：1024 翻面成包图标，下方浮出真实统计。"""
    flip = span(t, 4.15, 0.7)
    info_p = span(t, 4.7, 1.4)

    if flip < 0.5:
        # 前半段：1024 文字横向压扁（走到侧面）
        sx = math.cos(flip * math.pi)
        f = font(FONT_CN_BOLD, 300)
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(layer).text((W // 2, H // 2 - 30), "1024", font=f,
                                   anchor="mm", fill=(255, 255, 255, 255))
        nw = max(2, int(W * abs(sx)))
        layer = layer.resize((nw, H), Image.LANCZOS)
        canvas.alpha_composite(layer, (int(W / 2 - nw / 2), 0))
    else:
        size = int(lerp(430, 380, ease_out(span(t, 4.15, 0.9))))
        ic = icon_img(size)
        canvas.alpha_composite(ic, (W // 2 - size // 2, int(H / 2 - 40 - size / 2)))

    # 两行真实数据
    if info_p > 0:
        f1 = font(FONT_CN_BOLD, 50)
        f2 = font(FONT_CN, 36)
        y1 = int(lerp(H / 2 + 150, H / 2 + 138, ease_out(info_p)))
        a1 = int(255 * clamp(info_p * 1.4))
        draw_text(ImageDraw.Draw(canvas), (W // 2, y1), "3246 个文件 · 2823 张贴图",
                  f1, (255, 255, 255), anchor="ma", alpha=a1)
        a2 = int(255 * clamp((info_p - 0.25) * 1.6))
        draw_text(ImageDraw.Draw(canvas), (W // 2, y1 + 70), "适配 Minecraft 1.14 – 26.3",
                  f2, (150, 190, 240), anchor="ma", alpha=a2)


# ── 场景：项目页 ────────────────────────────────────────────────────────
def scene_hub(canvas: Image.Image, t: float) -> None:
    """7.0–11.0s：软件窗口从下方推入，停在项目页。"""
    p = ease_out(span(t, 7.0, 1.0))
    sub = span(t, 7.7, 0.7)

    lay = window_layer(shot("demo_projects.png"), scale=1.06)
    y = lerp(H + 40, (H - lay.height) / 2 - 14, p)
    layer = lay.copy()
    if p < 1:
        arr = np.array(layer)
        arr[..., 3] = (arr[..., 3].astype(np.float32) * p).astype(np.uint8)
        layer = Image.fromarray(arr, "RGBA")
    paste_alpha(canvas, layer, ((W - lay.width) / 2, y))

    subtitle(canvas, "一个母包，一个项目", alpha=clamp(sub * 1.4))


# ── 场景：尺寸转化 ──────────────────────────────────────────────────────
def scene_derive(canvas: Image.Image, t: float) -> None:
    """11.0–19.0s：整窗 → 档位高亮 + 放大标注 → 光标点「开始派生」→ 结果卡滚动。"""
    img = shot("demo_derive.png")
    ent = ease_out(span(t, 11.0, 0.9))
    scale = lerp(0.90, 1.00, ent)
    lay = window_layer(img, scale=scale)
    dy = int(lerp(56, -6, ent))
    x, y, ww, wh = paste_centered(canvas, lay, dy)
    win = (x, y, ww, wh)
    d = ImageDraw.Draw(canvas)

    # ---- 档位组高亮（描边生长）----
    hi = span(t, 11.8, 0.5)
    if hi > 0:
        gx, gy = win_point(win, 0.026, 0.398)
        gw, gh = ww * 0.245, wh * 0.062
        a = int(220 * ease_out(hi))
        d.rounded_rectangle((gx, gy, gx + gw * ease_out(hi), gy + gh), radius=12,
                            outline=(30, 111, 217, a), width=4)

    # ---- 「128 px」药丸脉冲 ----
    pulse = span(t, 12.2, 0.45)
    if pulse > 0:
        px_, py_ = win_point(win, 0.0625, 0.427)
        r = 26 + 5 * math.sin((t - 12.2) * 9)
        ring = Image.new("RGBA", (int(r * 2 + 10), int(r * 2 + 10)), (0, 0, 0, 0))
        ImageDraw.Draw(ring).ellipse((5, 5, r * 2 + 4, r * 2 + 4),
                                     outline=(30, 111, 217, int(210 * clamp(pulse * 2))),
                                     width=3)
        paste_alpha(canvas, ring, (px_ - r - 5, py_ - r - 5))

    # ---- 放大标注卡：把「128 px」讲清楚 ----
    call = clamp(span(t, 12.6, 0.45) * 1.0 - span(t, 15.2, 0.4))
    if call > 0:
        cw, ch = 320, 118
        cx_, cy_ = win[0] + win[2] - cw - 26, win[1] + win[3] - ch - 24
        card = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        cd = ImageDraw.Draw(card)
        cd.rounded_rectangle((0, 0, cw - 1, ch - 1), radius=14,
                             fill=(255, 255, 255, int(250 * call)),
                             outline=(206, 214, 228, int(255 * call)), width=2)
        cd.text((24, 18), "目标分辨率", font=font(FONT_CN, 20), fill=(108, 120, 138, int(255 * call)))
        cd.text((24, 48), "128 px", font=font(FONT_CN_BOLD, 44), fill=(30, 111, 217, int(255 * call)))
        cd.text((188, 62), "1/8", font=font(FONT_CN, 26), fill=(108, 120, 138, int(255 * call)))
        a = clamp(call * 1.8)
        arr = np.array(card)
        arr[..., 3] = (arr[..., 3].astype(np.float32) * a).astype(np.uint8)
        paste_alpha(canvas, Image.fromarray(arr, "RGBA"), (cx_, cy_))
        # 引线
        sx, sy = win_point(win, 0.0645, 0.427)
        ex, ey = cx_, cy_ + ch / 2
        d.line((sx, sy, ex, ey), fill=(30, 111, 217, int(170 * a)), width=2)
        d.ellipse((sx - 4, sy - 4, sx + 4, sy + 4), fill=(30, 111, 217, int(220 * a)))

    # ---- 光标：移到「开始派生」并点击 ----
    cur = span(t, 13.4, 0.75)
    if cur > 0 and t < 16.0:
        bx, by = win_point(win, 0.0635, 0.928)
        sx, sy = bx + 520, by + 300
        cx = lerp(sx, bx, ease_in_out(cur))
        cy = lerp(sy, by, ease_in_out(cur))
        press = clamp(span(t, 14.32, 0.1) * (1 - span(t, 14.5, 0.18)))
        ripple(canvas, bx, by, span(t, 14.34, 0.7))
        glow = clamp(span(t, 14.34, 0.18) * (1 - span(t, 14.9, 0.5)))
        if glow > 0:
            layer = Image.new("RGBA", (320, 130), (0, 0, 0, 0))
            ImageDraw.Draw(layer).ellipse((30, 25, 290, 105),
                                          fill=(130, 185, 255, int(120 * glow)))
            layer = layer.filter(ImageFilter.GaussianBlur(18))
            paste_alpha(canvas, layer, (bx - 160, by - 65))
        draw_cursor(canvas, cx, cy, scale=1.6, press=press)

    # ---- 结果四卡：盖在软件自己的结果卡位上，数字滚动 ----
    roll = span(t, 14.6, 1.5)
    if roll > 0:
        cards = [("新 / 改", 2823, False), ("重采样", 2823, False),
                 ("原样保留", 423, False), ("耗时", 47.2, True)]
        for i, (label, target, is_time) in enumerate(cards):
            p_i = clamp(roll * 1.6 - i * 0.17)
            if p_i <= 0:
                continue
            cx0, cy0 = win_point(win, 0.4805 + i * 0.1208, 0.116)
            cw, ch = ww * 0.111, wh * 0.075
            card = Image.new("RGBA", (int(cw), int(ch)), (0, 0, 0, 0))
            cd = ImageDraw.Draw(card)
            cd.rounded_rectangle((0, 0, cw - 1, ch - 1), radius=9,
                                 fill=(255, 255, 255, int(253 * p_i)),
                                 outline=(219, 225, 236, int(255 * p_i)), width=2)
            val = target * ease_out(p_i)
            txt = f"{val:.1f} s" if is_time else f"{int(round(val)):,}"
            cd.text((12, 7), label, font=font(FONT_CN, 15), fill=(108, 120, 138, int(255 * p_i)))
            cd.text((12, int(ch * 0.42)), txt, font=font(FONT_CN_BOLD, 25),
                    fill=(23, 32, 48, int(255 * p_i)))
            paste_alpha(canvas, card, (cx0, cy0))

    subtitle(canvas, "1024 → 128，逐通道重采样",
             alpha=clamp(span(t, 11.6, 0.5) * 2 - span(t, 18.2, 0.6) * 2))


# ── 场景：版本转化 ──────────────────────────────────────────────────────
def scene_migrate(canvas: Image.Image, t: float) -> None:
    """19.0–24.0s：版本转化页，整窗进入 + 版本行高亮。"""
    ent = ease_out(span(t, 19.0, 0.8))
    scale = lerp(0.98, 1.06, ent)
    lay = window_layer(shot("demo_migrate.png"), scale=scale)
    x, y, ww, wh = paste_centered(canvas, lay, int(lerp(50, -6, ent)))

    hi = span(t, 19.9, 0.5)
    if hi > 0:
        gx, gy = win_point((x, y, ww, wh), 0.020, 0.213)
        gw, gh = ww * 0.958, wh * 0.062
        ImageDraw.Draw(canvas).rounded_rectangle(
            (gx, gy, gx + gw * ease_out(hi), gy + gh), radius=12,
            outline=(30, 111, 217, int(210 * ease_out(hi))), width=4)

    subtitle(canvas, "母包不动，另出一份镜像",
             alpha=clamp(span(t, 19.5, 0.6) * 2 - span(t, 23.6, 0.5) * 2))


# ── 场景：基岩转换（技术高光） ───────────────────────────────────────────
def scene_bedrock(canvas: Image.Image, t: float) -> None:
    """24.0–32.5s：MERS 四通道拆条 → 法线球随坡度变陡 → 收束。"""
    img = shot("bedrock_page_adv.png")
    lay = window_layer(img, scale=1.05)
    # 轻微慢推
    push = ease_out(span(t, 24.0, 8.5))
    paste_alpha(canvas, lay, ((W - lay.width) / 2 - 30 * push, (H - lay.height) / 2 - 4))

    # ---- ① 通道拆分（24.2–26.6，末尾淡出给球让位）----
    p1 = span(t, 24.2, 1.4)
    fade1 = 1.0 - span(t, 26.6, 0.5)
    if p1 > 0 and fade1 > 0.01:
        panel = Image.new("RGBA", (780, 320), (0, 0, 0, 0))
        pd = ImageDraw.Draw(panel)
        pd.rounded_rectangle((0, 0, 779, 319), radius=18, fill=(10, 18, 30, int(218 * fade1)))
        pd.text((36, 26), "LabPBR  ·  _s 通道", font=font(FONT_CN, 26),
                fill=(140, 175, 220, int(255 * fade1)))
        chans = [("R", "金属", (232, 96, 96)), ("G", "自发光", (96, 208, 128)),
                 ("B", "粗糙度", (96, 150, 232)), ("A", "次表面", (222, 222, 230))]
        for i, (ch, name, col) in enumerate(chans):
            p_i = clamp(p1 * 1.8 - i * 0.28)
            if p_i <= 0:
                continue
            yy = 86 + i * 54 + (1 - ease_out(p_i)) * (96 - i * 8)
            bar_w = int(300 * ease_out(p_i))
            a = int(255 * p_i * fade1)
            pd.rounded_rectangle((36, yy, 36 + max(8, bar_w), yy + 30), radius=8,
                                 fill=(col[0], col[1], col[2], a))
            pd.text((36 + bar_w + 20, yy + 2), f"{ch} · {name}",
                    font=font(FONT_CN, 26), fill=(226, 232, 240, a))
        paste_alpha(canvas, panel, (140, 200))

    # ---- ② 法线球（26.4–31.4）----
    p2 = span(t, 26.4, 0.7)
    if p2 > 0 and t < 31.8:
        strength = ease_in_out(span(t, 27.0, 2.6))
        ball = normal_sphere(strength, 400)
        PW, PH = 900, 540
        panel = Image.new("RGBA", (PW, PH), (0, 0, 0, 0))
        pd = ImageDraw.Draw(panel)
        pd.rounded_rectangle((0, 0, PW - 1, PH - 1), radius=20, fill=(10, 18, 30, int(244 * p2)))
        pd.text((36, 28), "A 通道高度 → 等高线 → 烘焙进法线", font=font(FONT_CN, 26),
                fill=(150, 185, 232, int(255 * p2)))
        panel.alpha_composite(ball, (32, 88))
        # 右列
        bx, by, bw = 470, 176, 380
        pd.text((bx, by - 46), "坡度", font=font(FONT_CN, 26), fill=(190, 205, 225, int(255 * p2)))
        pd.rounded_rectangle((bx, by, bx + bw, by + 14), radius=7, fill=(46, 58, 78, 255))
        pd.rounded_rectangle((bx, by, bx + int(bw * strength), by + 14), radius=7,
                             fill=(30, 111, 217, 255))
        knob = bx + int(bw * strength)
        pd.ellipse((knob - 13, by - 6, knob + 13, by + 20), fill=(255, 255, 255, 255))
        angle = 10.0 + 42.0 * strength
        pd.text((bx, by + 44), f"{angle:0.1f}°", font=font(FONT_MONO, 54),
                fill=(255, 255, 255, 255))
        pd.text((bx, by + 112), "平均表面倾角", font=font(FONT_CN, 22), fill=(140, 160, 190, 255))
        pd.text((bx, by + 176), "基岩没有视差，", font=font(FONT_CN, 25),
                fill=(196, 210, 228, int(255 * p2)))
        pd.text((bx, by + 214), "就用坡度代替层次。", font=font(FONT_CN, 25),
                fill=(196, 210, 228, int(255 * p2)))
        a = clamp(p2 * 1.5)
        arr = np.array(panel)
        arr[..., 3] = (arr[..., 3].astype(np.float32) * a).astype(np.uint8)
        paste_alpha(canvas, Image.fromarray(arr, "RGBA"), (W - PW - 90, 220))

    subtitle(canvas, "基岩里也有凹凸了", alpha=clamp(span(t, 28.4, 0.6) * 2 - span(t, 32.0, 0.5) * 2))


# ── 场景：四连切 ────────────────────────────────────────────────────────
def scene_quad(canvas: Image.Image, t: float) -> None:
    """32.5–35.5s：四张页面缩略图从四角飞入拼成 2×2。"""
    p = span(t, 32.5, 1.4)
    shots = [("demo_projects.png", "项目"), ("demo_derive.png", "尺寸"),
             ("demo_migrate.png", "版本"), ("bedrock_page_adv.png", "基岩")]
    tw, th = 680, 428
    gap = 30
    centers = [(W / 2 - tw / 2 - gap / 2, H / 2 - th / 2 - gap / 2 + 6),
               (W / 2 + tw / 2 + gap / 2, H / 2 - th / 2 - gap / 2 + 6),
               (W / 2 - tw / 2 - gap / 2, H / 2 + th / 2 + gap / 2 + 6),
               (W / 2 + tw / 2 + gap / 2, H / 2 + th / 2 + gap / 2 + 6)]
    origins = [(-tw, -th), (W + tw, -th), (-tw, H + th), (W + tw, H + th)]
    for i, ((name, label), ctr, org) in enumerate(zip(shots, centers, origins)):
        p_i = clamp(p * 1.7 - i * 0.16)
        if p_i <= 0:
            continue
        e = ease_out_back(p_i, 1.2)
        x = lerp(org[0], ctr[0] - tw / 2, e)
        y = lerp(org[1], ctr[1] - th / 2, e)
        thumb = shot(name, (tw, th))
        lay = with_shadow(thumb, radius=12, blur=22, alpha=70, offset=(0, 12))
        a = clamp(p_i * 2)
        arr = np.array(lay)
        arr[..., 3] = (arr[..., 3].astype(np.float32) * a).astype(np.uint8)
        paste_alpha(canvas, Image.fromarray(arr, "RGBA"), (x - 44, y - 44))
        # 标签：图底部中央的深色胶囊
        if p_i > 0.55:
            ta = clamp((p_i - 0.55) * 2.2)
            f = font(FONT_CN_BOLD, 26)
            twid = text_width(label, f) + 44
            chip = Image.new("RGBA", (int(twid), 52), (0, 0, 0, 0))
            cd = ImageDraw.Draw(chip)
            cd.rounded_rectangle((0, 0, twid - 1, 51), radius=26,
                                 fill=(15, 26, 43, int(214 * ta)))
            cd.text((twid / 2, 26), label, font=f, anchor="mm",
                    fill=(255, 255, 255, int(255 * ta)))
            paste_alpha(canvas, chip, (x + tw / 2 - twid / 2, y + th - 70))

    subtitle(canvas, "四件事，一个母包", alpha=clamp(span(t, 33.2, 0.5) * 2 - span(t, 35.2, 0.4) * 2))


# ── 场景：落版 ──────────────────────────────────────────────────────────
def scene_end(canvas: Image.Image, t: float) -> None:
    """35.5–38.0s：图标 + 名称 + 官网。"""
    p = ease_out(span(t, 35.5, 0.8))
    size = int(lerp(250, 230, p))
    ic = icon_img(size)
    canvas.alpha_composite(ic, (W // 2 - size // 2, int(H / 2 - size / 2 - 100)))

    a1 = clamp(p * 1.6)
    draw_text(ImageDraw.Draw(canvas), (W // 2, H // 2 + 80), "MatogeDerive",
              font(FONT_CN_BOLD, 76), (255, 255, 255), anchor="ma", alpha=int(255 * a1))
    a2 = clamp((p - 0.2) * 1.8)
    draw_text(ImageDraw.Draw(canvas), (W // 2, H // 2 + 176), "Minecraft 资源包多分辨率工作台",
              font(FONT_CN, 34), (150, 190, 240), anchor="ma", alpha=int(255 * a2))
    a3 = clamp((p - 0.4) * 2.0)
    draw_text(ImageDraw.Draw(canvas), (W // 2, H // 2 + 250), "texnavi.com/matoge",
              font(FONT_MONO, 30), (120, 160, 210), anchor="ma", alpha=int(255 * a3))


# ── 时间线 ──────────────────────────────────────────────────────────────
DARK_SCENES = {scene_intro, scene_pack, scene_end}
LIGHT_SCENES = {scene_hub, scene_derive, scene_migrate, scene_bedrock, scene_quad}


def render_frame(t: float) -> Image.Image:
    dark = t < 7.0 or t >= 35.5     # 开场与落版用深色底
    if dark:
        canvas = vgrad((W, H), (16, 40, 86), (8, 26, 58)).convert("RGBA")
    else:
        canvas = vgrad((W, H), BG_LIGHT, BG_LIGHT2).convert("RGBA")

    if t < 3.2:
        scene_intro(canvas, t)
    elif t < 7.0:
        scene_pack(canvas, t)
    elif t < 11.0:
        scene_hub(canvas, t)
    elif t < 19.0:
        scene_derive(canvas, t)
    elif t < 24.0:
        scene_migrate(canvas, t)
    elif t < 32.5:
        scene_bedrock(canvas, t)
    elif t < 35.5:
        scene_quad(canvas, t)
    else:
        scene_end(canvas, t)

    # 末尾淡出
    out = span(t, 37.4, 0.6)
    if out > 0:
        black = Image.new("RGBA", (W, H), (6, 14, 30, int(255 * out)))
        canvas.alpha_composite(black)

    brand(canvas, alpha=0.55 if t < 35.5 else 0.0)
    return canvas.convert("RGB")


def stills() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    marks = [0.8, 2.6, 5.6, 9.0, 12.6, 15.4, 20.5, 25.2, 29.0, 34.2, 37.0]
    for t in marks:
        img = render_frame(t)
        path = os.path.join(OUT_DIR, f"still_{t:05.1f}s.png")
        img.save(path)
        print("still", path)
    # 拼一张总览
    cols, rows = 3, math.ceil(len(marks) / 3)
    tw, th = 640, 360
    sheet = Image.new("RGB", (cols * tw, rows * th), (18, 18, 20))
    for i, t in enumerate(marks):
        img = render_frame(t).resize((tw, th), Image.LANCZOS)
        sheet.paste(img, ((i % cols) * tw, (i // cols) * th))
    path = os.path.join(OUT_DIR, "storyboard.png")
    sheet.save(path)
    print("sheet", path)


def movie() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    import imageio_ffmpeg

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    out = os.path.join(OUT_DIR, "MatogeDerive_demo_1080p.mp4")
    total = int(DURATION * FPS)
    cmd = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
        "-i", "-",
        "-c:v", "libx264", "-preset", "medium", "-crf", "18",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        out,
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        for i in range(total):
            frame = render_frame(i / FPS)
            proc.stdin.write(frame.tobytes())
            if i % 60 == 0:
                print(f"  {i}/{total} 帧", flush=True)
    finally:
        proc.stdin.close()
        proc.wait()
    print("done", out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--stills", action="store_true", help="只出关键帧")
    args = ap.parse_args()
    if args.stills:
        stills()
    else:
        movie()
