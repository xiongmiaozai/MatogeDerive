# -*- coding: utf-8 -*-
"""MatogeDerive 视觉层：设计令牌 + 双主题样式表。

只做"长什么样"，不含任何业务逻辑。derive_app.py 从这里取 qss(theme)，
深浅两套共用同一份模板，换色只换令牌，不会两套样式越改越不像。

设计口径（改样式前先读）
- 间距：4 的倍数。页面外边距 24/14，区块间距 12，控件间距 8。
- 圆角：控件 8，卡片/分组 10~12，胶囊 999。
- 字号：页面标题 22 / 区块标题 15 / 正文 13 / 辅助 12 / 指标数字 24。
- 一个强调色（accent），只用在上：主按钮、选中态、聚焦边框、进度条。
- 不引入图片资源、不用 emoji 符号（中文系统字体下会渲染成豆腐块）。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from string import Template
if __package__ in (None, ""):  # 直接以脚本方式跑（python core/xxx.py）时先把根补进 sys.path
    import sys as _sys0
    from pathlib import Path as _p0
    _sys0.path.insert(0, str(_p0(__file__).resolve().parent.parent))

from paths import ROOT  # noqa: E402  包化后统一用根锚点

HERE = ROOT


def grain_url() -> str:
    """磨砂颗粒贴图（assets/grain.png，64×64 极淡噪点，平铺）。

    大片浅色画布光有纯色会显得像塑料板，一层 3–9/255 alpha 的噪点压上去
    就有纸张/磨砂的手感；颗粒只在页面底色上，卡片和顶栏是实色，不受影响。
    图不存在（比如打包漏了）就返回空串，样式退化成纯色，不报错。
    """
    png = HERE / "assets" / "grain.png"
    if not png.exists():
        return ""
    return f'background-image: url("{png.as_posix()}"); background-repeat: repeat;'

# ---------------------------------------------------------------- 令牌
# 同一套键，两套值。新增颜色时两边一起加，否则 Template 会报缺键。
LIGHT = {
    "bg": "#f2f4f7",
    "surface": "#ffffff",
    "surfaceSunken": "#f7f9fc",
    "surface2": "#f8fafc",
    "field": "#ffffff",
    "hover": "#f2f4f8",
    "press": "#e9edf3",
    "line": "#e5e8ee",
    "line2": "#d5dae2",
    "line3": "#c2c9d4",
    "text": "#15181e",
    "muted": "#667085",
    "faint": "#9aa3b2",
    "accent": "#2f6bff",
    "accentHover": "#1f57e0",
    "accentPress": "#1a49bf",
    "accentSoft": "#eaf0ff",
    "ok": "#12805c",
    "warn": "#b25e00",
    "danger": "#c62828",
    "dangerSoft": "#fdecec",
    "onAccent": "#ffffff",
    # PCL 式顶栏：深蓝色带 + 白字 + 半透明白按钮
    # 2026-12-24：纯色改成上亮下暗的极轻渐变，整窗一下子柔和了（headerTop 是顶端色）
    "header": "#0f5eaa",
    "headerTop": "#1a6cb8",
    "headerDeep": "#0a4479",
    "onHeader": "#ffffff",
    "onHeaderMuted": "#cddff5",
    "onHeaderSoft": "rgba(255, 255, 255, 0.16)",
    "onHeaderSoftHover": "rgba(255, 255, 255, 0.26)",
    # 主内容区从纯白换成浅蓝灰，白色卡片才浮得起来
    "canvas": "#e8eef7",
}

DARK = {
    "bg": "#101318",
    "surface": "#181c22",
    "surfaceSunken": "#151920",
    "surface2": "#1f242b",
    "field": "#20262e",
    "hover": "#232932",
    "press": "#2a313b",
    "line": "#282f38",
    "line2": "#364050",
    "line3": "#46525f",
    "text": "#e8ecf2",
    "muted": "#9aa4b2",
    "faint": "#6f7a88",
    "accent": "#5b93ff",
    "accentHover": "#77a6ff",
    "accentPress": "#4a83f0",
    "accentSoft": "#1b2740",
    "ok": "#3ddc97",
    "warn": "#f0b34a",
    "danger": "#ff7b72",
    "dangerSoft": "#2a1d1f",
    "onAccent": "#0b1220",
    # 深色主题的顶栏不能还是亮蓝，压成带蓝调的近黑，白字对比仍够
    "header": "#12243c",
    "headerTop": "#18293f",
    "headerDeep": "#0b1726",
    "onHeader": "#e8f1ff",
    "onHeaderMuted": "#8aa3c0",
    "onHeaderSoft": "rgba(255, 255, 255, 0.10)",
    "onHeaderSoftHover": "rgba(255, 255, 255, 0.18)",
    "canvas": "#0d1117",
}

TOKENS = {"light": LIGHT, "dark": DARK}

# ---------------------------------------------------------------- 几何令牌
# 圆角按 Fluent 2 / Win11 的「顶级容器 > 页内控件」分级，收敛成五档。
# QSS 里一律写 $radiusXxx，不要再出现裸数字——以前 4/6/8/10/12/14/15 六种混着用，
# 同一层级的卡片圆角都不一样，看起来就是没设计过。
# 档位表见下方 RADIUS_SCALES（设置里可切 小 / 标准 / 大）。
# 间距只许取这些值（4 的倍数 + 2 的例外），布局代码里按档引用
SPACE = (2, 4, 8, 12, 16, 24, 32)

# ------------------------------------------------------------ Radix Slate 12 阶
# 角色划分（Radix 官方口径）：
#   1-2  页面背景 / 卡片背景        3-5  组件背景（常态 / 悬停 / 选中）
#   6    非交互细边框（卡片、分隔线）  7   交互组件边框   8   强边框 / 焦点环
#   9    实心底（最纯，配白字）       10  实心底 hover   11  低对比文字  12  高对比文字
# light 用 Radix 官方 slate 原值；dark 沿用本项目已验收的暗色阶再补齐 12 档
# （没有套用官方 slateDark：整窗底色一换，观感就认不出来了）。
# 现在的 LIGHT / DARK 键值一个都没动，这里先把「阶」立起来，将来做深色主题、
# 或者要按角色统一换色，改映射即可，不用回 QSS 里逐个改。
SLATE_LIGHT = {
    1: "#fbfcfd", 2: "#f8f9fa", 3: "#f1f3f5", 4: "#eceef0", 5: "#e6e8eb", 6: "#dfe3e6",
    7: "#d7dbdf", 8: "#c1c8cd", 9: "#889096", 10: "#7e868c", 11: "#687076", 12: "#11181c",
}
SLATE_DARK = {
    1: "#101318", 2: "#181c22", 3: "#1f242b", 4: "#232932", 5: "#2a313b", 6: "#282f38",
    7: "#364050", 8: "#46525f", 9: "#5c6672", 10: "#6f7a88", 11: "#9aa4b2", 12: "#e8ecf2",
}
SLATE = {"light": SLATE_LIGHT, "dark": SLATE_DARK}

# ------------------------------------------------------------ 配色方案
# 只覆盖「界面灰阶」（底、卡、输入、边框、文字），顶栏品牌蓝和强调色一律不动：
# 换配色是换气质，不是换品牌。空 dict = 用 LIGHT / DARK 里的默认值（冷灰蓝）。
SCHEMES = {
    "cool": {"label": "冷灰", "light": {}, "dark": {}},
    "neutral": {
        "label": "中性灰",
        "light": {
            "bg": "#f4f4f5", "surface": "#ffffff", "surfaceSunken": "#f8f8f8",
            "surface2": "#fafafa", "field": "#ffffff", "hover": "#f0f0f1", "press": "#e7e7e9",
            "line": "#e5e5e7", "line2": "#d6d6d9", "line3": "#c2c2c6",
            "text": "#17171a", "muted": "#66666e", "faint": "#9c9ca4", "canvas": "#ededee",
        },
        "dark": {
            "bg": "#131314", "surface": "#1b1b1d", "surfaceSunken": "#181819",
            "surface2": "#202022", "field": "#232325", "hover": "#262628", "press": "#2d2d30",
            "line": "#2a2a2c", "line2": "#38383b", "line3": "#4a4a4e",
            "text": "#e9e9eb", "muted": "#9a9aa2", "faint": "#70707a", "canvas": "#101011",
        },
    },
    "warm": {
        "label": "暖米",
        "light": {
            "bg": "#f6f3ee", "surface": "#fffdf8", "surfaceSunken": "#faf7f1",
            "surface2": "#fcf9f4", "field": "#fffdf8", "hover": "#f2eee7", "press": "#ebe6dd",
            "line": "#e8e3da", "line2": "#dbd4c8", "line3": "#c9c0b1",
            "text": "#1b1815", "muted": "#6b6459", "faint": "#a29a8d", "canvas": "#f1ece2",
        },
        "dark": {
            "bg": "#14120f", "surface": "#1d1a16", "surfaceSunken": "#191713",
            "surface2": "#221e19", "field": "#252119", "hover": "#2a251e", "press": "#322c23",
            "line": "#2c2721", "line2": "#3b352c", "line3": "#4e463a",
            "text": "#ece7dd", "muted": "#a09889", "faint": "#776f61", "canvas": "#110f0c",
        },
    },
}
SCHEME_ORDER = ("cool", "neutral", "warm")

# ------------------------------------------------------------ 结构档位
# 圆角三档：小/标准/大，五级语义同步收放，不是等比缩放（小档的胶囊仍是胶囊）
RADIUS_SCALES = {
    "small": {"radiusPill": "999px", "radiusCard": "10px", "radiusPanel": "8px",
              "radiusControl": "6px", "radiusSmall": "4px"},
    "normal": {"radiusPill": "999px", "radiusCard": "14px", "radiusPanel": "10px",
               "radiusControl": "8px", "radiusSmall": "6px"},
    "large": {"radiusPill": "999px", "radiusCard": "18px", "radiusPanel": "14px",
              "radiusControl": "10px", "radiusSmall": "8px"},
}
RADIUS_ORDER = ("small", "normal", "large")
RADIUS_LABELS = {"small": "小", "normal": "标准", "large": "大"}

# 字号三档：整份 QSS 的 font-size 与 min-height 同步缩放（不动图片与图标尺寸）
FONT_SCALES = {"small": 0.92, "normal": 1.0, "large": 1.10}
FONT_ORDER = ("small", "normal", "large")
FONT_LABELS = {"small": "小", "normal": "标准", "large": "大"}

# 界面密度三档：只压/放内边距与最小高，行距和圆角保持——密度是「松紧」，不是「大小」
DENSITY_SCALES = {"compact": 0.82, "normal": 1.0, "roomy": 1.16}
DENSITY_ORDER = ("compact", "normal", "roomy")
DENSITY_LABELS = {"compact": "紧凑", "normal": "标准", "roomy": "宽松"}

# 默认档位，供外部直接引用（测试和 delegate 用的就是这套值）
RADIUS = RADIUS_SCALES["normal"]

# ---------------------------------------------------------------- 强调色
# 每套只给一个基色（浅色底一档、深色底一档），hover / press / soft 按基色算出来，
# 不手写：手写六套 × 两主题 × 四个键 = 48 个值，改一次底就得对齐 48 次。
ACCENTS = {
    # 蓝是默认那套，hover/press 沿用上一版手调过的值，别让已验收的观感变一点
    "blue": {
        "label": "蓝", "light": "#2f6bff", "dark": "#5b93ff",
        "light_hover": "#1f57e0", "light_press": "#1a49bf",
        "dark_hover": "#77a6ff", "dark_press": "#4a83f0",
    },
    # 浅色基色都压到「白字对比 ≥ 4.5」：13px 小字的主按钮，3.9 那种勉强能看但不合规
    "teal": {"label": "青", "light": "#0c8484", "dark": "#3fd6cf"},
    "cyan": {"label": "天青", "light": "#0d7ea8", "dark": "#4fd2f5"},
    "green": {"label": "绿", "light": "#188148", "dark": "#3ddc97"},
    "lime": {"label": "草绿", "light": "#5b7a05", "dark": "#b6e04a"},
    "amber": {"label": "橙", "light": "#a8670a", "dark": "#f0b34a"},
    "orange": {"label": "橘", "light": "#b64f11", "dark": "#ff9a5c"},
    "rose": {"label": "玫红", "light": "#c2326f", "dark": "#ff7bb0"},
    "red": {"label": "红", "light": "#c62828", "dark": "#ff7b72"},
    "violet": {"label": "紫", "light": "#6b4dff", "dark": "#9b86ff"},
    "indigo": {"label": "靛", "light": "#3b4fd0", "dark": "#8f9dff"},
    "slate": {"label": "灰蓝", "light": "#475569", "dark": "#a8b6c8"},
}
ACCENT_ORDER = ["blue", "teal", "cyan", "green", "lime", "amber",
                "orange", "rose", "red", "violet", "indigo", "slate"]


def _hex_to_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def _rgb_to_hex(rgb: tuple[float, float, float]) -> str:
    return "#%02x%02x%02x" % tuple(max(0, min(255, round(c))) for c in rgb)


def blend(a: str, b: str, t: float) -> str:
    """线性混色：t=0 全取 a，t=1 全取 b。"""
    ra, ga, ba = _hex_to_rgb(a)
    rb, gb, bb = _hex_to_rgb(b)
    return _rgb_to_hex((ra + (rb - ra) * t, ga + (gb - ga) * t, ba + (bb - ba) * t))


def is_hex_color(value: str) -> bool:
    """能不能当自定义强调色用：只认 #rrggbb。"""
    if not isinstance(value, str) or not value.startswith("#") or len(value) != 7:
        return False
    try:
        _hex_to_rgb(value)
    except (ValueError, IndexError):
        return False
    return True


def accent_base(theme: str, accent: str) -> str:
    """取强调色基色：预设走 ACCENTS，`#rrggbb` 直接用（用户自己挑的，不自作主张改）。

    自定义色进深色主题时如果太暗（主按钮上的字会糊），提一档亮度再上；
    浅色主题原样，宁可对比度差一点也不要改用户选的颜色。
    """
    if is_hex_color(accent):
        if theme == "dark":
            r, g, b = _hex_to_rgb(accent)
            if (0.299 * r + 0.587 * g + 0.114 * b) < 90:
                return blend(accent, "#ffffff", 0.42)
        return accent
    entry = ACCENTS.get(accent) or ACCENTS["blue"]
    return entry["dark"] if theme == "dark" else entry["light"]


def accent_label(accent: str) -> str:
    entry = ACCENTS.get(accent)
    return entry["label"] if entry else "自定义"


def accent_tokens(theme: str, accent: str = "blue") -> dict[str, str]:
    """按基色算出一套强调色令牌（accent / accentHover / accentPress / accentSoft）。"""
    entry = ACCENTS.get(accent) or {}
    base = accent_base(theme, accent)
    if theme == "dark":
        return {
            "accent": base,
            "accentHover": entry.get("dark_hover") or blend(base, "#ffffff", 0.14),
            "accentPress": entry.get("dark_press") or blend(base, "#000000", 0.12),
            # 深色底的浅色选区：基色混进底，不能混白否则整片发灰亮
            "accentSoft": blend(base, DARK["surface"], 0.84),
        }
    return {
        "accent": base,
        "accentHover": entry.get("light_hover") or blend(base, "#000000", 0.14),
        "accentPress": entry.get("light_press") or blend(base, "#000000", 0.26),
        # 浅色底的浅色选区：基色 10% 混白
        "accentSoft": blend(base, "#ffffff", 0.90),
    }


def tokens(theme: str = "light", accent: str = "blue", canvas_alpha: int = 255,
           scheme: str = "cool", radius: str = "normal") -> dict[str, str]:
    """整套令牌。返回副本，覆盖强调色/配色方案不会污染 LIGHT / DARK 本体。

    canvas_alpha < 255 时把内容区底色降成半透明，给「窗口半透明 / 系统磨砂」
    留出透出来的余地；卡片与文字一律不动，保证可读性不跟着掉。
    scheme 换的是界面灰阶（底色/卡面/边框/文字），顶栏品牌蓝与强调色不动。
    """
    theme = theme if theme in ("light", "dark") else "light"
    merged = dict(TOKENS[theme])
    # 配色方案只覆盖灰阶那一批键；方案里没写的键沿用默认（冷灰蓝）
    merged.update(SCHEMES.get(scheme, SCHEMES["cool"]).get(theme) or {})
    merged.update(RADIUS_SCALES.get(radius, RADIUS_SCALES["normal"]))
    # 12 阶灰也做成 $scale1..$scale12 供将来按角色引用；现在 QSS 还没用到，
    # 留着是为了深色主题和新控件不必再回来加令牌。
    merged.update({f"scale{n}": v for n, v in SLATE.get(theme, SLATE_LIGHT).items()})
    merged.update(accent_tokens(theme, accent))
    if canvas_alpha < 255:
        merged["canvas"] = rgba(merged["canvas"], canvas_alpha)
    return merged


def rgba(color: str, alpha: int) -> str:
    """#rrggbb → rgba(r, g, b, a/255)。已经是 rgba() 的原样返回。"""
    if color.startswith("rgba"):
        return color
    try:
        r, g, b = _hex_to_rgb(color)
    except (ValueError, IndexError):
        return color
    a = max(0, min(255, int(alpha))) / 255
    return f"rgba({r}, {g}, {b}, {a:.3f})"


def system_scheme() -> str:
    """读操作系统的浅色/深色偏好，返回 "light" / "dark"。

    Qt 6.5+ 的 `QStyleHints.colorScheme()` 在 Windows（跟着"应用模式"）和
    macOS（跟着外观设置）都能读到；读不到或返回 Unknown 就按浅色。
    这里延迟 import QtGui，好让 theme.py 在不建 QApplication 的脚本里也能被导入。
    """
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QGuiApplication

        hints = QGuiApplication.styleHints()
        if hints.colorScheme() == Qt.ColorScheme.Dark:
            return "dark"
    except Exception:  # noqa: BLE001 — 老 Qt / 无 GUI 环境就当浅色
        pass
    return "light"


def resolve(theme: str) -> str:
    """把偏好（light / dark / auto / 脏值）解析成实际生效的 light | dark。"""
    if theme == "auto":
        return system_scheme()
    return theme if theme in ("light", "dark") else "light"


def ui_font_family() -> str:
    """按平台给中文字体族：Windows 用雅黑，macOS 用苹方，其余交给 Qt 回退。"""
    if sys.platform == "darwin":
        return "PingFang SC"
    if sys.platform.startswith("win"):
        return "Microsoft YaHei UI"
    return "Noto Sans CJK SC"


# ---------------------------------------------------------------- 模板
_QSS = Template("""
QWidget {
    color: $text;
    font-size: 13px;
}
QMainWindow, QDialog { background: $bg; }
QWidget#centralRoot, QWidget#hubPage, QWidget#detailPage { background: $bg; }
QWidget#pageHeader {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 $headerTop, stop:0.55 $header, stop:1 $header);
    border-bottom: 1px solid $headerDeep;
}
/* 顶栏里的字一律走 header 令牌，深蓝底上不能再用正文黑 */
QLabel#headerTitle {
    font-size: 19px; font-weight: 700; color: $onHeader; background: transparent;
}
QLabel#headerSubtitle {
    font-size: 12px; color: $onHeaderMuted; background: transparent;
}
/* 顶栏按钮：透明底 + 白描边胶囊；主操作反过来做成白底蓝字 */
QPushButton#headerButton {
    background: transparent;
    border: 1px solid $onHeaderMuted;
    border-radius: $radiusPill;
    color: $onHeader;
    padding: 2px 15px;
    min-height: 26px;
}
QPushButton#headerButton:hover {
    background: $onHeaderSoft; border-color: $onHeader;
}
QPushButton#headerButton:pressed { background: $onHeaderSoftHover; }
QPushButton#headerButton:disabled {
    border-color: $onHeaderMuted; color: $onHeaderMuted; background: transparent;
}
QPushButton#headerPrimary {
    background: #ffffff;
    border: 1px solid #ffffff;
    border-radius: $radiusPill;
    color: $header;
    font-weight: 700;
    padding: 2px 17px;
    min-height: 26px;
}
QPushButton#headerPrimary:hover { background: #eaf2ff; border-color: #eaf2ff; }
QPushButton#headerPrimary:pressed { background: #d8e6fa; border-color: #d8e6fa; }
QPushButton#headerPrimary:disabled {
    background: $onHeaderSoft; border-color: transparent; color: $onHeaderMuted;
}
/* 顶栏右侧图标键（QQ NT 式）：无描边无文字，只有悬停底色 */
QPushButton#iconButton {
    background: transparent;
    border: none;
    border-radius: $radiusSmall;
}
QPushButton#iconButton:hover { background: $onHeaderSoft; }
QPushButton#iconButton:pressed { background: $onHeaderSoftHover; }
/* 右上角窗口按钮（无边框窗口自绘的最小化/最大化/关闭）：只放字，hover 才出底色 */
QPushButton#winButton {
    background: transparent;
    border: none;
    border-radius: $radiusSmall;
    color: $onHeader;
    font-size: 13px;
    padding: 0px;
}
QPushButton#winButton:hover { background: $onHeaderSoft; }
QPushButton#winButton:pressed { background: $onHeaderSoftHover; }
QPushButton#winButton[winRole="close"]:hover { background: #e81123; color: #ffffff; }
QPushButton#winButton[winRole="close"]:pressed { background: #c50f1f; color: #ffffff; }
/* PCL 式胶囊导航：未选中是半透明文字，选中反过来白底蓝字 */
QPushButton#navPill {
    background: transparent;
    border: 1px solid transparent;
    border-radius: $radiusPill;
    color: $onHeaderMuted;
    padding: 3px 18px;
    min-height: 26px;
    font-weight: 600;
}
QPushButton#navPill:hover { background: $onHeaderSoft; color: $onHeader; }
QPushButton#navPill:checked {
    background: #ffffff; border-color: #ffffff; color: $header;
}
QPushButton#navPill:checked:hover { background: #eaf2ff; border-color: #eaf2ff; }
QPushButton#navPill:disabled { color: $onHeaderMuted; background: transparent; }
/* 顶栏里两条竖分隔线（品牌 | 导航 | 右侧工具） */
QFrame#headerRule { background: rgba(255, 255, 255, 0.26); border: none; }
/* 顶栏里的搜索框：半透明白，聚焦时描边变纯白 */
QLineEdit#headerSearch {
    background: $onHeaderSoft;
    border: 1px solid $onHeaderMuted;
    border-radius: $radiusPill;
    color: $onHeader;
    padding: 3px 12px;
    min-height: 24px;
    placeholder-text-color: $onHeaderMuted;
    selection-background-color: #ffffff;
    selection-color: $header;
}
QLineEdit#headerSearch:hover { border-color: $onHeader; }
QLineEdit#headerSearch:focus { background: $onHeaderSoftHover; border-color: #ffffff; }
/* 主内容区：浅蓝灰底，白卡才浮得起来 */
QWidget#bodyCanvas { background: $canvas; }
/* 对话框没有整条顶栏，用一条圆角蓝色头部条代替，跟主窗口视觉接上 */
QWidget#dialogHeader {
    background: $header;
    border: 1px solid $headerDeep;
    border-radius: $radiusPanel;
}
QWidget#cardPanel {
    background: $surface;
    border: 1px solid $line;
    border-radius: $radiusCard;
}
QWidget#actionBar {
    background: $surface;
    border-top: 1px solid $line;
}

/* 项目页右侧上下文栏（Modrinth 式）：与卡片同底同圆角，靠内边距分层。
   未选中时是空态入口（虚线方块 + 一句说明 + 主按钮），选中后是摘要 + 动作列表 */
QFrame#hubSide {
    background: $surface;
    border: 1px solid $line;
    border-radius: $radiusCard;
}
QLabel#sideTitle { font-size: 15px; font-weight: 700; color: $text; }
QLabel#sideHint { font-size: 11px; color: $muted; }
QLabel#sideKey { font-size: 12px; color: $muted; }
QLabel#sideValue { font-size: 12px; color: $text; font-weight: 600; }
QFrame#sideRule { background: $line; border: none; }
QLabel#hubEmptyGlyph {
    background: $surfaceSunken;
    border: 1px dashed $line3;
    border-radius: $radiusPanel;
}

/* ---------------------------------------------------------- 文字 */
QLabel { background: transparent; }
QLabel#pageTitle { font-size: 22px; font-weight: 700; color: $text; }
QLabel#pageSubtitle { font-size: 12px; color: $muted; }
QLabel#projectTitle { font-size: 15px; font-weight: 700; color: $text; }
QLabel#hintLabel, QLabel#mutedLabel, QLabel#imageCaption {
    color: $muted; font-size: 12px;
}
QLabel#fieldLabel {
    color: $muted; font-size: 12px; font-weight: 600;
}
QLabel#emptyState { color: $faint; font-size: 13px; }
QLabel#okLabel { color: $ok; font-size: 12px; }
QLabel#imageWell {
    background: $surfaceSunken;
    border: 1px solid $line;
    border-radius: $radiusPanel;
}

/* ---------------------------------------------------------- 指标卡 */
QFrame#metricCard {
    background: $surface2;
    border: 1px solid $line;
    border-radius: $radiusCard;
}
QLabel#metricValue { font-size: 24px; font-weight: 700; color: $text; }
QLabel#metricValue[empty="true"] { font-size: 15px; font-weight: 500; color: $faint; }
QLabel#metricValue[bad="true"] { color: $danger; }
QLabel#metricTitle { font-size: 11px; color: $muted; }

/* ---------------------------------------------------------- 按钮 */
QPushButton {
    background: $surface;
    border: 1px solid $line2;
    border-radius: $radiusControl;
    padding: 4px 12px;
    min-height: 22px;
    color: $text;
}
QPushButton:hover { background: $hover; border-color: $line3; }
QPushButton:pressed { background: $press; }
QPushButton:disabled { background: $surface2; border-color: $line; color: $faint; }
QPushButton#primaryButton {
    background: $accent; border: 1px solid $accent;
    color: $onAccent; font-weight: 600; padding: 4px 20px;
}
QPushButton#primaryButton:hover { background: $accentHover; border-color: $accentHover; }
QPushButton#primaryButton:pressed { background: $accentPress; border-color: $accentPress; }
QPushButton#primaryButton:disabled {
    background: $accentSoft; border-color: transparent; color: $muted;
}
QPushButton#ghostButton {
    background: transparent; border: 1px solid transparent; color: $muted;
}
QPushButton#ghostButton:hover { background: $hover; color: $text; }
QPushButton#ghostButton:pressed { background: $press; }
QPushButton#segButton {
    background: transparent; border: 1px solid $line2; color: $muted;
    padding: 2px 10px; min-width: 30px;
}
QPushButton#segButton:hover { color: $text; border-color: $line3; background: $hover; }
QPushButton#segButton:checked {
    background: $accentSoft; border: 1px solid $accent; color: $accent; font-weight: 700;
}
QPushButton#segButton:checked:hover { background: $accentSoft; border-color: $accentHover; }
QPushButton#dangerButton { color: $danger; }
QPushButton#dangerButton:hover { background: $dangerSoft; border-color: $danger; }
QToolButton { background: transparent; border: none; }
QToolButton#sectionToggle {
    background: transparent; border: none; color: $text;
    font-weight: 700; padding: 8px 2px; text-align: left;
}
QToolButton#sectionToggle:hover { color: $accent; }

/* ---------------------------------------------------------- 输入 */
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {
    background: $field;
    border: 1px solid $line2;
    border-radius: $radiusControl;
    padding: 4px 8px;
    min-height: 22px;
    color: $text;
    selection-background-color: $accent;
    selection-color: $onAccent;
}
QLineEdit:hover, QSpinBox:hover, QComboBox:hover { border-color: $line3; }
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus,
QComboBox:focus, QPlainTextEdit:focus, QTextEdit:focus {
    border: 1px solid $accent;
}
QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled {
    background: $surface2; color: $faint; border-color: $line;
}
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView {
    background: $surface;
    border: 1px solid $line2;
    border-radius: $radiusControl;
    padding: 4px;
    selection-background-color: $accentSoft;
    selection-color: $text;
    outline: 0;
}
QSpinBox::up-button, QSpinBox::down-button {
    width: 16px; border: none; background: transparent;
}
QPlainTextEdit, QTextEdit { padding: 6px 8px; }

/* ---------------------------------------------------------- 分组 */
QGroupBox {
    background: $surface;
    border: 1px solid $line;
    border-radius: $radiusCard;
    margin-top: 0px;
    padding: 32px 14px 14px 14px;
    font-weight: 600;
    font-size: 12px;
}
/* 分组标题退成「小号灰标签」，不跟正文抢注意力（PCL 的分组标题就是这个量级） */
QGroupBox::title {
    subcontrol-origin: padding;
    subcontrol-position: top left;
    left: 15px;
    top: 11px;
    padding: 0;
    color: $muted;
    background: transparent;
}

/* ---------------------------------------------------------- Tab */
QTabWidget::pane {
    border: 1px solid $line;
    border-radius: $radiusPanel;
    background: $surface;
    top: -1px;
}
QTabBar::tab {
    background-color: transparent;
    border: none;
    color: $muted;
    padding: 7px 16px;
    margin-right: 4px;
    border-radius: $radiusControl;
    font-weight: 600;
}
QTabBar::tab:!selected { color: $muted; }
QTabBar::tab:hover { color: $text; background-color: $hover; }
QTabBar::tab:selected { color: $accent; background-color: $accentSoft; }
QTabWidget#innerTabs::pane {
    border: none; background: transparent; top: 0;
}
QTabWidget#innerTabs QTabBar::tab { padding: 5px 12px; font-size: 12px; }

/* ---------------------------------------------------------- 列表 */
QListWidget, QListView {
    background: $surface;
    border: 1px solid $line;
    border-radius: $radiusControl;
    outline: 0;
}
QListWidget::item { border-radius: $radiusSmall; padding: 3px 6px; }
QListWidget::item:hover { background: $hover; }
QListWidget::item:selected { background: $accentSoft; color: $text; }
QListWidget#projectGrid { background: transparent; border: none; }
QListWidget#gallery {
    background: $surfaceSunken;
    border: 1px solid $line;
    border-radius: $radiusPanel;
    padding: 6px;
}
QListWidget#gallery::item { border-radius: $radiusControl; padding: 4px; }
QListWidget#gallery::item:hover { background: $surface; }
QListWidget#gallery::item:selected { background: $surface; border: 1px solid $accent; }

/* ---------------------------------------------------------- 表格 */
QTableWidget, QTableView {
    background: $surface;
    alternate-background-color: $surface2;
    border: 1px solid $line;
    border-radius: $radiusControl;
    gridline-color: $line;
    outline: 0;
}
QTableWidget::item, QTableView::item { padding: 4px 8px; }
QTableWidget::item:selected, QTableView::item:selected {
    background: $accentSoft; color: $text;
}
QHeaderView::section {
    background: $surface2;
    color: $muted;
    border: none;
    border-bottom: 1px solid $line;
    padding: 6px 8px;
    font-weight: 600;
}
QTableCornerButton::section { background: $surface2; border: none; }

/* ---------------------------------------------------------- 勾选 */
QCheckBox { spacing: 8px; color: $text; background: transparent; }
QCheckBox::indicator {
    width: 16px; height: 16px;
    border: 1px solid $line3;
    border-radius: $radiusSmall;
    background: $surface;
}
QCheckBox::indicator:hover { border-color: $accent; }
QCheckBox::indicator:checked { background: $accent; border-color: $accent; }
QCheckBox::indicator:disabled { background: $surface2; border-color: $line; }

/* ---------------------------------------------------------- 进度 */
/* 条状元素（进度条、滚动条滑块）圆角 = 条高的一半，不套上面五档 */
QProgressBar {
    background: $surface2;
    border: none;
    border-radius: 4px;
    height: 8px;
    max-height: 8px;
}
QProgressBar::chunk { background: $accent; border-radius: 4px; }

/* ---------------------------------------------------------- 滚动条 */
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical {
    background: $line3; border-radius: 3px; min-height: 30px;
}
QScrollBar::handle:vertical:hover { background: $faint; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal {
    background: $line3; border-radius: 3px; min-width: 30px;
}
QScrollBar::handle:horizontal:hover { background: $faint; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; background: transparent; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

/* ---------------------------------------------------------- 容器杂项 */
QSplitter::handle { background: transparent; }
QSplitter::handle:hover { background: $accentSoft; }
QScrollArea { background: transparent; border: none; }
/* 滚动容器里那层 QWidget 默认用调色板底色，深色主题下会露一片白 */
QScrollArea > QWidget { background: transparent; }
QScrollArea > QWidget > QWidget { background: transparent; }
QScrollArea > QWidget > QScrollBar { background: transparent; }
/* 状态栏是整窗最后一条：跟顶栏同族的深色细条。
   旧版是白底 11px 灰字，无边框之后像个没内容的空带子，字也几乎看不见 */
QStatusBar {
    background: $headerDeep;
    border-top: none;
    color: $onHeaderMuted;
    padding: 2px 10px;
}
QStatusBar QLabel { color: $onHeaderMuted; font-size: 12px; }
QStatusBar::item { border: none; }
QMenu {
    background: $surface; border: 1px solid $line2;
    border-radius: $radiusControl; padding: 6px;
}
QMenu::item { padding: 6px 18px; border-radius: $radiusSmall; }
QMenu::item:selected { background: $accentSoft; color: $text; }
QMenu::separator { height: 1px; background: $line; margin: 4px 8px; }
QToolTip {
    background: $surface; color: $text;
    border: 1px solid $line2; border-radius: $radiusSmall; padding: 6px 8px;
}

/* ---------------------------------------------------------- 补的几处盲区 */
/* 鼠标停在表格行上的反馈：变更表动辄几百行，得能盯住当前行 */
QTableView::item:hover, QTableWidget::item:hover { background: $hover; }
/* 下拉列表的项以前只靠 view 的 padding 挤在一起，悬停也没反馈 */
QComboBox QAbstractItemView::item { padding: 5px 8px; border-radius: $radiusSmall; }
QComboBox QAbstractItemView::item:hover { background: $hover; }
/* 键盘 Tab 走查要有可见焦点：默认只有系统点线，深色下几乎看不见。
   勾选态的按钮不参与，否则「聚焦」和「已选中」看起来一样 */
QPushButton:focus:!checked { border-color: $accent; }
QCheckBox:focus { color: $accent; }
/* 占位符比正文淡一档（输出目录那句「多档派生：…」就是 placeholder） */
QLineEdit { placeholder-text-color: $faint; }
QPlainTextEdit { placeholder-text-color: $faint; }
/* 菜单里的禁用项 */
QMenu::item:disabled { color: $faint; }
/* 滚动条按下时给个强调色反馈 */
QScrollBar::handle:vertical:pressed,
QScrollBar::handle:horizontal:pressed { background: $accent; }
""")


# 自定义背景图模式：主窗自己画图（cover 缩放 + 遮罩），下面这几层要给一层
# 主题色的「纱」而不是全透明。
#
# 早期这里是 background: transparent，结果是卡片之间的缝、按钮行、进度槽、
# 滚动区、状态栏全把图漏出来，整页看着很花（2026-12-24 用户反馈）。
# 现在盖一层约 80% 不透明的主题底：图隐约可见（彩色背景才不白设），
# 但文字和控件始终落在同一块稳定的底色上。追加在末尾，同优先级后者生效。
def _image_override(theme: str) -> str:
    """背景图模式下各层的底。

    分两种页面，别一刀切：
    - 项目首页（hubPage）是「大片留白 + 卡片」，适合让图隐约透出来 → 盖半透明纱
    - 尺寸转化 / 版本转化这类操作页信息密集，图穿到按钮行、进度条、滚动区就变成
      「界面花了」（2026-12-24 用户反馈）→ 直接给实色 canvas，图完全不透

    早期这里全是 transparent，两头都不对，所以拆开。
    """
    entry = TOKENS.get(theme, LIGHT)
    canvas = entry.get("canvas", "#e8eef7")
    # 操作页已经改成实色了，项目首页这层纱可以松一点，让图更明显
    veil = rgba(canvas, 196 if theme == "dark" else 192)
    return f"""
QMainWindow {{ background: transparent; }}
QWidget#centralRoot, QWidget#hubPage {{ background: {veil}; }}
QWidget#detailPage, QWidget#migratePage {{ background: {canvas}; }}
QWidget#bodyCanvas {{ background: transparent; }}
QScrollArea, QStackedWidget {{ background: transparent; }}
"""


def qss(theme: str = "light", accent: str = "blue", canvas_alpha: int = 255,
        canvas_image: bool = False, scheme: str = "cool", radius: str = "normal",
        font: str = "normal", density: str = "normal") -> str:
    """生成整套样式表。theme 只接受 light / dark，未知值按 light；accent 未知按蓝。

    canvas_alpha 见 tokens()：255 = 实色（默认），更小 = 内容区半透明。
    canvas_image=True 时内容区改盖一层主题色半透明纱，让主窗自绘的背景图透出来。
    scheme / radius 直接进令牌；font / density 是对成稿做像素级缩放（见 _scale_metrics），
    所以 QSS 模板本身不用为字号密度写任何分支。
    """
    out = _QSS.substitute(tokens(theme, accent, canvas_alpha, scheme, radius))
    out = _scale_metrics(out, FONT_SCALES.get(font, 1.0), DENSITY_SCALES.get(density, 1.0))
    if canvas_image:
        out += _image_override(theme)
    return out


def _scale_metrics(css: str, font_scale: float, density_scale: float) -> str:
    """字号与密度缩放的唯一实现，只改三样东西，别的都不碰：

    - font-size：乘字号系数（整窗字一起变，不做「只放大标题」）
    - min-height：乘「字号 × 密度」，字大了框也得跟着高，否则文字会顶出边
    - padding：只乘密度系数（不再乘字号，否则大字号时内边距被双重放大）

    取整到整数像素、最小 1px；`0` / `0px` 保持 0（别把「无内边距」放成 1px 留缝）。
    图片、图标、窗口几何一律不动。
    """
    if abs(font_scale - 1.0) < 1e-6 and abs(density_scale - 1.0) < 1e-6:
        return css
    if abs(font_scale - 1.0) > 1e-6:
        css = re.sub(
            r"font-size:\s*(\d+)px",
            lambda m: f"font-size: {max(1, round(int(m.group(1)) * font_scale))}px",
            css)
    both = font_scale * density_scale
    if abs(both - 1.0) > 1e-6:
        css = re.sub(
            r"min-height:\s*(\d+)px",
            lambda m: f"min-height: {max(1, round(int(m.group(1)) * both))}px",
            css)
    if abs(density_scale - 1.0) > 1e-6:
        def _pad(match: "re.Match[str]") -> str:
            def _num(x: "re.Match[str]") -> str:
                value = int(x.group(1))
                return "0px" if value == 0 else f"{max(1, round(value * density_scale))}px"
            return f"padding: {re.sub(r'(\d+)px', _num, match.group(1))};"
        css = re.sub(r"padding:\s*([^;]+);", _pad, css)
    return css


def _grain_override() -> str:
    """（已停用）早期试过用 QSS `background-image` 铺颗粒，中文路径下整页都不铺。

    现在磨砂颗粒改由 `derive_app.GrainOverlay` 自绘平铺，这里保留空实现，
    免得有人再往 QSS 里塞同一张图导致两层叠一起。
    """
    return ""
