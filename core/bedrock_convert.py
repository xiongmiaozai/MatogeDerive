# -*- coding: utf-8 -*-
"""Java LabPBR 材质包 → 基岩版「灵动视效」(Vibrant Visuals) 资源包。

换算规则全部来自 LabPBR2VV 工具（作者对着官方 bedrock-samples 逐项核对过），
映射表抽在 bedrock_data.json 里，本文件只管算，不改表。

三件套的产出：
  textures/<基岩名>.png|.tga     基色
  textures/<基岩名>_mers.tga     R 金属度 / G 自发光 / B 粗糙度 / A 次表面
  textures/<基岩名>_normal.tga   法线（DirectX Y-，Z 由 XY 重建）
  textures/<基岩名>.texture_set.json
另外 manifest.json（capabilities:["pbr"]）、pack_icon.png、texts/*.lang。

关键口径（照抄原工具，都有实机依据）：
  · `_s` 的 R 是平滑度 → 粗糙度要平方反演；G≥230 才算金属；A=255 是保留值不算发光
  · `_mers.tga` 必须 32-bit BGRA、左下原点、非预乘：alpha=0 的像素 RGB 有语义
  · 通道图尺寸必须与基色一致，不一致就最近邻放大到基色尺寸（否则 UV 采样错位）
  · 草侧（grass_side / grass_side_snowed）的 SSS 强制 0，官方就是 0
"""
from __future__ import annotations

import hashlib
import json
import math
import shutil
import zipfile
from pathlib import Path

from PIL import Image, ImageFilter

import numpy as np
if __package__ in (None, ""):  # 直接以脚本方式跑（python core/xxx.py）时先把根补进 sys.path
    import sys as _sys0
    from pathlib import Path as _p0
    _sys0.path.insert(0, str(_p0(__file__).resolve().parent.parent))

from paths import ROOT  # noqa: E402  包化后统一用根锚点

HERE = ROOT
DATA_FILE = HERE / "bedrock_data.json"

PACK_FORMAT = "1.21.30"
# manifest 的版本基线。patch 位每次转换自增（见 _next_version）：基岩只认
# 「uuid 相同、version 更高」才更新包，恒定 1.0.0 会让改完重打的包装不上
MANIFEST_VERSION = [1, 0, 0]
# 逐张转换的默认线程数。解码/缩放/编码大部分时间在 PIL 与 numpy 的 C 层（不持
# GIL），8 线程实测比单线程快 1.8 倍左右；再往上收益被磁盘与内存带宽吃掉
DEFAULT_WORKERS = 8
SKIP_DIR_PREFIXES = ("map", "ui", "font", "gui", "painting", "colormap")

# LabPBR 的通道后缀
SPEC_SUFFIX = "_s"
NORMAL_SUFFIX = "_n"


# ---------------------------------------------------------------- 数据
_DATA: dict | None = None


def data() -> dict:
    global _DATA
    if _DATA is None:
        _DATA = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    return _DATA


def name_map() -> dict:
    return data()["name_map"]


def is_pbr_dir(dirname: str) -> bool:
    """基岩只在这些目录下有 texture_set；其余（地图/界面/字体/画）转过去是无效文件。"""
    pbr = set(data()["pbr_dirs"])
    return dirname in pbr or dirname.startswith("entity/") or dirname.startswith("blocks/")


# ---------------------------------------------------------------- 图像
def load_rgba(path: Path) -> tuple[Image.Image, bool]:
    """读成 RGBA8。返回 (图, 是否 16 位源)。

    Pillow 读 PNG 是逐字节非预乘的，alpha=0 的像素 RGB 原样保留——
    LabPBR 的 `_s` 全靠这一点（平滑度/F0/SSS 都写在 alpha=0 的像素里）。
    """
    with Image.open(path) as im:
        bit16 = im.mode in ("I;16", "I;16B", "I", "I;16L") or getattr(im, "bits", 8) > 8
        return im.convert("RGBA"), bool(bit16)


def resize_nearest(im: Image.Image, w: int, h: int) -> Image.Image:
    """把通道图对齐到基色尺寸，一律最近邻。

    这里不能用 LANCZOS：金属/SSS 是硬边掩码，插值会在边界糊出中间值，
    阈值判定之后变成 1px 腐蚀（金属块边上出现一圈非金属），原工具也是最近邻。
    """
    return im.resize((w, h), Image.Resampling.NEAREST)


def resize_normal(im: Image.Image, w: int, h: int, mode: str = "vec") -> Image.Image:
    """法线降采样：按「单位向量面积平均」重算，而不是最近邻抽点。

    法线跟 `_s` 的硬边掩码不是一类东西，不能套用最近邻：1024 → 128 是每 8×8
    只取 1 个点，整块 8×8 的朝向由抽中的那一点决定，斜坡被抽成锯齿、曲面被抽成
    麻点，烘焙叠上去的台阶也跟着带噪——这就是「缩到 128 细节全没了」的主因。

    也不能直接对 RGB 做 LANCZOS：法线是向量，插值完要重新归一化，且两极附近的
    RGB 插值会朝中心塌陷。正解是转成向量 → 面积平均（BOX）→ 归一化。
    A（视差高度）是标量场，跟着一起做面积平均，比抽点保留的高差更完整。
    mode="nearest" 可退回老口径，仅供对照与回归。
    """
    if im.size == (w, h):
        return im
    if mode == "nearest":
        return im.resize((w, h), Image.Resampling.NEAREST)
    rgba = im.convert("RGBA")
    a = np.asarray(rgba, dtype=np.float64) / 255.0
    planes = []
    for i in range(3):
        v = a[..., i] * 2.0 - 1.0                       # 0..1 → -1..1
        fin = Image.fromarray(v.astype(np.float32), "F")
        planes.append(np.asarray(fin.resize((w, h), Image.Resampling.BOX), np.float64))
    v = np.dstack(planes)
    v /= np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-6)
    rgb = np.clip((v + 1.0) * 0.5 * 255.0 + 0.5, 0, 255).astype(np.uint8)
    alpha = np.asarray(rgba.getchannel("A").resize((w, h), Image.Resampling.BOX), np.uint8)
    return Image.fromarray(np.dstack([rgb, alpha]), "RGBA")


def labpbr_to_mers(r: int, g: int, b: int, a: int, opt: dict | None = None) -> tuple[int, int, int, int]:
    """LabPBR `_s` 一个像素 → MERS 四通道（metal, emissive, roughness, subsurface）。

    roughness = (1 - 平滑度)^2：LabPBR 存的是平滑度，基岩要的是粗糙度，
    线性取反在实机上手感偏亮，原工具用平方反演并注明了出处。
    """
    opt = opt or {}
    defaults = data()["mers_defaults"]
    smooth = r / 255.0
    rough = (1.0 - smooth) ** 2

    metal_mode = opt.get("metal", "cut")
    if metal_mode == "none":
        metal = 0.0
    elif metal_mode == "f0":
        metal = min(1.0, g / 229.0)
    else:
        metal = 1.0 if g >= defaults["metal_cut"] else 0.0

    escale = opt.get("emissive_scale", defaults["emissive_scale"])
    emis = 0.0 if a == 255 else (a / 254.0) * escale   # 255 是保留值，不发光

    gate = defaults["sss_gate"]
    sss = (b - gate) / (255.0 - gate) if b >= gate else 0.0
    if not opt.get("sss", True):
        sss = 0.0

    # 金属与 SSS 互斥：谁大留谁，相等时保 SSS
    if metal > sss:
        sss = 0.0
    elif sss > metal:
        metal = 0.0

    # 与 mers_array 同一套后处理，顺序也必须一致（单像素版只做逐像素能判的部分：
    # emissive_mode 的「铺满」要整图统计，这里不参与）
    mcap = opt.get("metal_max")
    if mcap is not None:
        metal = min(metal, max(0.0, min(255.0, float(mcap))) / 255.0)
    if opt.get("emissive_not_metal", True) and 0 < a < 255:
        metal = 0.0

    def q(v: float) -> int:
        # 用 floor(v+0.5) 而不是 Python 的 round()：后者是银行家舍入，
        # 在 76.5 这种半值上会给出 76，和原工具的 Math.round 差一级。
        return int(math.floor(max(0.0, min(1.0, v)) * 255.0 + 0.5))

    return q(metal), q(emis), q(rough), q(sss)


def split_normal(r: int, g: int, b: int, a: int, flip_y: bool = False) -> tuple[int, int, int, int]:
    """LabPBR `_n`：B 存的是 AO，Z 要由 XY 重建；A 原样带过去（存高度）。"""
    ng = 255 - g if flip_y else g
    x = r / 255.0 * 2 - 1
    y = ng / 255.0 * 2 - 1
    z = max(0.0, 1.0 - x * x - y * y) ** 0.5
    return r, ng, int(math.floor((z * 0.5 + 0.5) * 255.0 + 0.5)), a


def mers_array(rgba: np.ndarray, opt: dict | None = None, bed_base: str = "") -> np.ndarray:
    """整张 `_s` 的 MERS 换算（向量化）。

    逐像素 Python 循环在 1024² 上要一秒一张、三千张就是一小时，
    所以正式路径走 numpy；labpbr_to_mers() 保留成单像素定义，测试拿它对表。

    bed_base 传基岩贴图名，用于「金属族兜底」：有些包把金属的 G 写成真实 F0
    （下界合金块 G=88），按 G≥230 严格判定就会漏成非金属。
    """
    opt = opt or {}
    defaults = data()["mers_defaults"]
    r = rgba[..., 0].astype(np.float64)
    g = rgba[..., 1].astype(np.float64)
    b = rgba[..., 2].astype(np.float64)
    a = rgba[..., 3].astype(np.float64)

    rough = (1.0 - r / 255.0) ** 2

    mode = opt.get("metal", "cut")
    if mode == "none":
        metal = np.zeros_like(g)
    elif mode == "f0":
        metal = np.clip(g / 229.0, 0.0, 1.0)
    else:
        metal = (g >= defaults["metal_cut"]).astype(np.float64)

    # 金属族兜底：名字命中且 G 中位数不像「非金属 F0」（>32）时整图判金属。
    # 只补漏，不改规范路径——G≥230 的像素本来就已判金属。
    if bed_base and opt.get("metal_family", True):
        if _is_metal_family(bed_base) and float(np.median(g)) > 32.0:
            metal = np.ones_like(metal)

    escale = float(opt.get("emissive_scale", defaults["emissive_scale"]))
    emis_mode = str(opt.get("emissive_mode") or "pixel")
    if emis_mode == "fill":
        # 基岩的自发光是「这个材质整体发光」，LabPBR 是逐像素；只按像素转会
        # 让火把只剩火苗亮、木棍全黑。fill = 有足够多发光像素时整图按 P90 铺满
        lit = (a > 0.0) & (a < 255.0)
        frac = float(lit.mean())
        if frac >= 0.02:
            level = float(np.percentile(a[lit], 90)) / 254.0
            emis = np.full_like(a, level * escale)
        else:
            emis = np.where(a == 255.0, 0.0, (a / 254.0) * escale)
    else:
        emis = np.where(a == 255.0, 0.0, (a / 254.0) * escale)

    gate = float(defaults["sss_gate"])
    sss = np.where(b >= gate, (b - gate) / (255.0 - gate), 0.0)
    if not opt.get("sss", True):
        sss = np.zeros_like(sss)

    # 金属与 SSS 互斥：取大值，相等时保 SSS（用原值判两个 mask，顺序无关）
    metal_wins = metal > sss
    sss_wins = (~metal_wins) & (sss > metal)
    sss = np.where(metal_wins, 0.0, sss)
    metal = np.where(sss_wins, 0.0, metal)

    # 金属度上限：基岩的 1.0 是彻底镜面，全给 255 时整包会「处处金属反光」；
    # 留一道上限让金属保有色、别糊成铬。
    mcap = opt.get("metal_max")
    if mcap is not None:
        metal = np.minimum(metal, float(np.clip(float(mcap), 0.0, 255.0)) / 255.0)

    # 会发光的像素不当金属：不少包把自发光图（信标、红石火把、末影水晶、
    # 釉陶）的 G 写成 255，严格阈值下整块变成镜面黑玻璃；而发光体的本体
    # 反射本来就该弱。基岩里金属度是「整材质」量级，宁可判错成非金属。
    if opt.get("emissive_not_metal", True):
        lit_mask = (a > 0.0) & (a < 255.0)
        if emis_mode == "fill" and bool(lit_mask.mean() >= 0.02):
            lit_mask = np.ones_like(lit_mask)        # 铺满模式下整张图就是发光材质
        metal = np.where(lit_mask, 0.0, metal)

    out = np.empty(rgba.shape, dtype=np.uint8)
    for index, plane in enumerate((metal, emis, rough, sss)):
        out[..., index] = np.floor(np.clip(plane, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)
    return out


# 名字里带这些词的贴图按金属处理（只用来补漏，命中后仍受 metal_max 约束）
METAL_NAME_HINTS = (
    "iron", "gold", "copper", "netherite", "anvil", "cauldron", "hopper", "dropper",
    "piston", "chain", "bell_", "lantern", "rail", "blast_furnace", "grindstone",
    "smithing_table", "lodestone", "vault", "lightning_rod", "shears", "bucket",
    "tripwire_hook",
)


def _is_metal_family(bed_base: str) -> bool:
    name = bed_base.lower()
    if name.endswith("_top") or name.endswith("_side") or name.endswith("_bottom"):
        pass
    return any(hint in name for hint in METAL_NAME_HINTS)


def normal_array(rgba: np.ndarray, flip_y: bool = False) -> np.ndarray:
    """整张 `_n` 的 Z 重建（B 是 AO，必须重算）。"""
    r = rgba[..., 0].astype(np.float32)
    g = rgba[..., 1].astype(np.float32)
    a = rgba[..., 3]
    ng = (255.0 - g) if flip_y else g
    x = r / 255.0 * 2.0 - 1.0
    y = ng / 255.0 * 2.0 - 1.0
    z = np.sqrt(np.maximum(0.0, 1.0 - x * x - y * y))
    out = np.empty(rgba.shape, dtype=np.uint8)
    out[..., 0] = rgba[..., 0]
    out[..., 1] = ng.astype(np.uint8)
    out[..., 2] = np.floor((z * 0.5 + 0.5) * 255.0 + 0.5).astype(np.uint8)
    out[..., 3] = a
    return out


NORMAL_OPERATORS = ("scharr", "sobel", "simple")
BLEND_MODES = ("add", "overlay")


def wrap_gradients(height: np.ndarray, operator: str = "scharr") -> tuple[np.ndarray, np.ndarray]:
    """周期环绕取样的梯度（dx 朝右为正、dy 朝下为正），内核归一到「真实数学梯度」。

    三种算子对同一个 strength 给出同样量级的坡度，换算子不换手感；差别只在
    邻域大小与旋转对称性：

      simple : (f(x+1) - f(x-1)) / 2     4 邻域，最省、最脆（单像素噪声直接进法线）
      sobel  : 3x3 核 / 8                折中
      scharr : 3x3 核 / 32               默认，旋转对称性最好

    注意 Paramal（Paramal.py）的 simple 没除 2，量级是本函数的两倍；要复刻它的
    观感把 strength 乘 2 即可，别改这里的归一化——这里一改，坡度的历史口径就全变了。
    """
    op = str(operator or "scharr").lower()
    if op not in NORMAL_OPERATORS:
        op = "scharr"
    # 周期环绕：可平铺贴图用 edge padding 会在四条边各长出一道假坡（实测边界一圈
    # 与环绕口径差 12 倍），所以这里不接受别的 pad 方式。
    p = np.pad(height, 1, mode="wrap")
    tl, tp, tr = p[:-2, :-2], p[:-2, 1:-1], p[:-2, 2:]
    ml, mr = p[1:-1, :-2], p[1:-1, 2:]
    bl, bp, br = p[2:, :-2], p[2:, 1:-1], p[2:, 2:]
    if op == "simple":
        dx = (mr - ml) * 0.5
        dy = (bp - tp) * 0.5
    elif op == "sobel":
        dx = (-tl + tr - 2.0 * ml + 2.0 * mr - bl + br) / 8.0
        dy = (tl + 2.0 * tp + tr - bl - 2.0 * bp - br) / 8.0
    else:
        dx = (-3.0 * tl + 3.0 * tr - 10.0 * ml + 10.0 * mr - 3.0 * bl + 3.0 * br) / 32.0
        dy = (3.0 * tl + 10.0 * tp + 3.0 * tr - 3.0 * bl - 10.0 * bp - 3.0 * br) / 32.0
    return dx, dy


def overlay_blend(base: np.ndarray, blend: np.ndarray, amount: float = 1.0) -> np.ndarray:
    """overlay 混合（0..1 编码空间，逐通道）：参数为正、其他一律不动。

    base < 0.5 走 2ab（压暗），base ≥ 0.5 走 1-2(1-a)(1-b)（提亮），所以「基底
    的明暗中线」决定这一笔是压是提——法线编码里 0.5 正好是平，中低起伏会被
    拉开对比、极端值被夹住。amount 是整体参与度（0=原样，1=全混合）。
    """
    a = np.clip(base, 0.0, 1.0).astype(np.float64)
    b = np.clip(blend, 0.0, 1.0).astype(np.float64)
    ov = np.where(a < 0.5, 2.0 * a * b, 1.0 - 2.0 * (1.0 - a) * (1.0 - b))
    k = float(np.clip(amount, 0.0, 1.0))
    return a * (1.0 - k) + ov * k


def bake_normal_from_height(rgba: np.ndarray, levels: int = 5, soft: float = 0.6,
                            strength: float = 40.0, blend: float = 1.0,
                            quant_height: bool = True, mode: str = "smooth",
                            auto_range: bool = True, edge: float = 2.0,
                            operator: str = "scharr", blend_mode: str = "add") -> np.ndarray:
    """把 `_n` 的 A（视差高度）做成坡度，混合回 RGB 法线。

    基岩的 heightmap 视差基本吃不上，同一套材质过去会「贴平」；这里把高度场求成
    坡度写进法线，让漫反射/高光自己去交代高差，算是用光照假冒视差。
    代价：轮廓不随视角位移，斜着走不会挡住后面的东西，所以 strength 别拉满。

    mode="smooth"（默认）：直接拿连续高度求梯度。素材里的 A 大多是平滑曲面
    （石材的凹凸、木纹的沟槽），台阶化只会在这类曲面上切出一圈圈等高线闭环，
    缩到 128 更是碎成麻点——所以默认不做台阶。
    mode="stair"：先量化成 levels 级台阶再求梯度，适合 A 本身就是分层结构的图
    （每级一个平面，比如设计成阶梯的金属件），quant_height 同时把 A 也台阶化。
    levels 台阶数；soft 求梯度前的高斯倒角（像素）；strength 坡度增益（与
    tools/height_to_normal.py 同一 scharr 口径）；blend 与原法线的混合比例。

    operator（"scharr" 默认 / "sobel" / "simple"）：求坡度的梯度算子，内核都归一到
    真实数学梯度，换算子不换坡度手感。simple 就是 Paramal 的四邻域（它没除 2，
    所以同 strength 下 Paramal 的坡是本实现的两倍）。

    blend_mode（"add" 默认 / "overlay"）：坡度与原法线的合成方式。
    add = 坡度直接叠加到法线切平面（保留细部、倾角天花板高，见下面注释）；
    overlay = 先叠加出「满坡度法线」，再按 overlay 公式把原法线与之混合——原法线
    的明暗中线决定这一笔是压还是提，适合原法线本身已有强细节、只想要一点层高。
    """
    if rgba.ndim != 3 or rgba.shape[2] != 4:
        return rgba
    h = rgba[..., 3].astype(np.float64) / 255.0
    stair = str(mode or "smooth").lower() == "stair"
    if auto_range:
        # 不少包的 A 只用了量程的一小段（例：砖块 A 全落在 222–255，等于只把
        # 12% 的高低差当高度），直接拿绝对值求坡就是「几乎没坡」。按 1%/99%
        # 分位重标定到整段，坡才等于素材真实的高低差；量程本来就极小（<8 级）
        # 的图不动，免得把噪声放大成假坡。
        lo, hi = np.percentile(h, 1.0), np.percentile(h, 99.0)
        if hi - lo >= 8.0 / 255.0:
            h = np.clip((h - lo) / (hi - lo), 0.0, 1.0)
    if stair:
        step = 1.0 / max(int(levels), 2)
        q = np.clip(np.floor(h / step + 0.5) * step, 0.0, 1.0)
    else:
        q = h
    if soft > 0:
        im = Image.fromarray((q * 255.0).round().astype(np.uint8), "L")
        im = im.filter(ImageFilter.GaussianBlur(float(soft)))
        q = np.asarray(im, np.float64) / 255.0

    # 周期环绕取样的梯度：可平铺贴图用 edge padding 会在四条边长出假坡
    dx, dy = wrap_gradients(q, operator)

    if edge and float(edge) > 1.0:
        # 陡壁增强：把坡度按梯度幅值做幂次重分配，弱坡（砖面中部的小起伏）被压平、
        # 强坡（砖缝壁）几乎原样留下。连续求梯度时坡是均匀摊在整张图上的，
        # 看着「起伏」但不「深」；深来自边缘对比，不是平均倾角。
        mag = np.hypot(dx, dy)
        ref = float(np.percentile(mag, 97.0)) if mag.size else 0.0
        if ref > 1e-9:
            w = np.clip(mag / ref, 0.0, 1.0) ** (float(edge) - 1.0)
            dx = dx * w
            dy = dy * w

    # 坡度分量直接叠加到原法线，不先归一化：一旦把 (-dx·s, dy·s, 1) 归一化，
    # x/y 分量就被硬压到 ≤1，叠加后总倾角天花板只有 atan(2)≈63°，再拉参数也上不去
    # ——这就是「怎么调都只有 40 来度」的数学原因。直接在切平面上加，才能到 70–85°。
    n0 = rgba[..., :3].astype(np.float64) / 255.0 * 2.0 - 1.0
    n0 /= np.maximum(np.linalg.norm(n0, axis=-1, keepdims=True), 1e-6)
    # 坡度要「叠加」到原法线上，不能按权重插值：插值会把原法线的细部（鹅卵石那种
    # 曲面）一起冲掉，台阶反而成了唯一信息；叠加则是保留细部、再往上加层高。
    b = float(np.clip(blend, 0.0, 1.0))
    nm = np.dstack([n0[..., 0] - dx * strength * b,
                    n0[..., 1] + dy * strength * b,
                    n0[..., 2]])
    nm /= np.maximum(np.linalg.norm(nm, axis=-1, keepdims=True), 1e-6)

    if str(blend_mode or "add").lower() == "overlay":
        # overlay 口径：拿「满坡度法线」nm 当混合层、把原法线 n0 当基底。
        # 法线编码里 0.5 就是平，所以坡度朝哪边都能被基底的明暗中线决定压/提，
        # 差一点被拉开的对比正好落在坡度那一侧，细部则留在基底上。
        e = overlay_blend(n0 * 0.5 + 0.5, nm * 0.5 + 0.5, b)
        nm = e * 2.0 - 1.0
        nm /= np.maximum(np.linalg.norm(nm, axis=-1, keepdims=True), 1e-6)

    out = np.empty(rgba.shape, dtype=np.uint8)
    out[..., :3] = np.clip((nm * 0.5 + 0.5) * 255.0, 0, 255).round().astype(np.uint8)
    # 连续模式不动 A：原高度是视差/自检的底稿，台账台阶化反而丢了信息
    out[..., 3] = (q * 255.0).round().astype(np.uint8) if (stair and quant_height) else rgba[..., 3]
    return out


def height_ao(h: np.ndarray, radius: float = 2.0, strength: float = 0.45,
              ref_pct: float = 96.0) -> np.ndarray:
    """从高度场算一张 AO（0..1）：凹处压暗、凸处保持。

    基岩没有独立 AO 通道，法线又只改光照方向——「看着深」靠的就是缝隙里的暗部。
    做法：高度与自身模糊相减，取「比周围低」的部分（凹）再按分位归一化。
    """
    if h.ndim != 2 or h.size == 0:
        return np.ones((1, 1), np.float64)
    im = Image.fromarray((np.clip(h, 0, 1) * 255).round().astype(np.uint8), "L")
    local = np.asarray(im.filter(ImageFilter.GaussianBlur(max(0.5, float(radius)))), np.float64) / 255.0
    cav = np.clip(local - h, 0.0, None)                 # 比周围低的地方
    ref = float(np.percentile(cav, ref_pct))
    if ref <= 1e-6:
        return np.ones_like(h)
    return np.clip(1.0 - float(strength) * np.clip(cav / ref, 0.0, 1.0), 0.0, 1.0)


def apply_ao(color: Image.Image, ao: np.ndarray) -> Image.Image:
    """把 AO 乘进色图 RGB（alpha 不动）。"""
    arr = np.asarray(color.convert("RGBA"), dtype=np.float64)
    if ao.shape[:2] != arr.shape[:2]:
        ao = np.asarray(Image.fromarray((ao * 255).astype(np.uint8), "L").resize(
            (arr.shape[1], arr.shape[0]), Image.Resampling.BILINEAR), np.float64) / 255.0
    arr[..., :3] = np.clip(arr[..., :3] * ao[..., None], 0, 255)
    return Image.fromarray(arr.round().astype(np.uint8), "RGBA")


BAKE_DEFAULTS = {
    "on": False,
    "mode": "smooth",     # smooth=连续高度求坡度（默认）｜stair=先量化成台阶
    "levels": 5,          # 只对 stair 有效
    "soft": 0.6,
    "strength": 30.0,
    "blend": 1.0,
    "quant_height": True,
    "auto_range": True,   # 按 1%/99% 分位把 A 重标定到整段（只用了小段量程的包全靠它）
    "edge": 2.0,          # 陡壁增强：>1 时把坡集中到边缘，面内小起伏压平（看着「深」）
    "ao": 0.45,           # 把高度场的 AO 乘进色图（0=关）。基岩没有独立 AO 通道，缝隙暗部全靠它
    "ao_radius": 2.0,
    "operator": "scharr", # 梯度算子：scharr（默认）/ sobel / simple（Paramal 同款四邻域）
    "blend_mode": "add",  # 坡度与原法线合成：add（叠加，默认）/ overlay
}


def bake_options(opt: dict | None) -> dict:
    """从转换选项里取烘焙口径，缺省即关闭。"""
    raw = (opt or {}).get("bake") or {}
    cfg = dict(BAKE_DEFAULTS)
    if isinstance(raw, dict):
        for key in cfg:
            if key in raw and raw[key] is not None:
                cfg[key] = raw[key]
    cfg["on"] = bool(cfg["on"])
    cfg["levels"] = max(2, int(cfg["levels"] or 6))
    cfg["soft"] = max(0.0, float(cfg["soft"] or 0.0))
    cfg["strength"] = float(cfg["strength"] or 0.0)
    cfg["blend"] = float(np.clip(float(cfg["blend"] or 0.0), 0.0, 1.0))
    cfg["quant_height"] = bool(cfg["quant_height"])
    cfg["auto_range"] = bool(cfg["auto_range"])
    cfg["edge"] = max(1.0, float(cfg["edge"] or 1.0))
    cfg["ao"] = float(np.clip(float(cfg["ao"] if cfg["ao"] is not None else 0.0), 0.0, 1.0))
    cfg["ao_radius"] = max(0.5, float(cfg["ao_radius"] or 2.0))
    op = str(cfg.get("operator") or "scharr").lower()
    cfg["operator"] = op if op in NORMAL_OPERATORS else "scharr"
    bm = str(cfg.get("blend_mode") or "add").lower()
    cfg["blend_mode"] = bm if bm in BLEND_MODES else "add"
    return cfg


def encode_tga(im: Image.Image | np.ndarray) -> bytes:
    """32-bit BGRA、左下原点、未压缩 true-color。
    不用 Pillow 的 TGA 写入：它的通道顺序与原点控制不保证 BGRA + 左下，
    而基岩读 `_mers` / `_normal` 只认这一种。
    """
    arr = im if isinstance(im, np.ndarray) else np.asarray(im.convert("RGBA"))
    h, w = arr.shape[:2]
    head = bytearray(18)
    head[2] = 2                      # uncompressed true-color
    head[12:14] = w.to_bytes(2, "little")
    head[14:16] = h.to_bytes(2, "little")
    head[16] = 32                    # bpp
    head[17] = 8                     # alpha bits（bit 5 置 0 = 左下原点）
    body = arr[..., [2, 1, 0, 3]][::-1]   # RGBA → BGRA，再翻转行序
    return bytes(head) + np.ascontiguousarray(body).tobytes()


def decode_tga(raw: bytes) -> Image.Image:
    """只为自检/测试：把本模块写出的 TGA 读回 RGBA。"""
    w = int.from_bytes(raw[12:14], "little")
    h = int.from_bytes(raw[14:16], "little")
    bpp = raw[16]
    if bpp != 32:
        raise ValueError(f"只支持 32-bit TGA，这个是 {bpp}")
    body = np.frombuffer(raw[18:], dtype=np.uint8).reshape(h, w, 4)
    rgba = body[::-1][..., [2, 1, 0, 3]]
    return Image.fromarray(np.ascontiguousarray(rgba), "RGBA")


# ---------------------------------------------------------------- 路径与命名
def java_to_bedrock_dir(dirname: str) -> str:
    """Java 的 textures 子目录名 → 基岩的。

    Java 1.21 之后 block/ 底下还分了 block/leaves、block/grass 这类子目录，
    基岩那边一律是扁平的 blocks/——只改首段，子目录名丢掉（文件名自己带树种）。
    """
    parts = str(dirname or "").replace("\\", "/").split("/")
    head = parts[0]
    if head == "block":
        head = "blocks"
    elif head == "item":
        head = "items"
    return "/".join([head] + parts[1:]) if len(parts) > 1 else head


# 床：Java 与基岩都是 textures/entity/bed/{颜色} 单张贴图靠 UV 取面，不用改名，
# 只有浅灰的叫法不同（Java 1.12 起 light_gray，基岩沿用 silver）
BED_DIR = "entity/bed"
BED_RENAME = {"light_gray": "silver"}


def bedrock_name(java_base: str, java_dir: str = "") -> str:
    """Java 基名 → 基岩基名。表里只收「需要改名」的，没命中就同名。"""
    if java_dir == BED_DIR and java_base in BED_RENAME:
        return BED_RENAME[java_base]
    return name_map().get(java_base, java_base)


def target_dir(java_dir: str, java_base: str) -> str:
    """基岩目标目录（相对 textures/）。少数贴图在基岩落在 blocks/ 子目录里。"""
    redirect = data()["dir_redirect"].get(java_base)
    if redirect:
        return redirect
    return java_to_bedrock_dir(java_dir)


def group_textures(textures_root: Path) -> dict[str, dict]:
    """把 assets/minecraft/textures 下的文件按「基色」分组。

    返回 {java 相对路径基名: {color/spec/normal/...}}，键是相对 textures 的路径
    （不含扩展名与通道后缀），用于日志与清单定位。
    """
    groups: dict[str, dict] = {}
    for path in sorted(textures_root.rglob("*.png")):
        rel = path.relative_to(textures_root)
        if any(part.lower() in ("__macosx",) for part in rel.parts):
            continue
        stem = path.stem
        channel = ""
        base = stem
        for suffix, kind in ((SPEC_SUFFIX, "spec"), (NORMAL_SUFFIX, "normal")):
            if stem.endswith(suffix) and len(stem) > len(suffix):
                base = stem[: -len(suffix)]
                channel = kind
                break
        # Java 1.21 之后 block/ 下面还分了 block/leaves、block/grass 这类子目录，
        # 基岩是扁平的 blocks/。分组时就把子目录折掉，否则整批叶子/草会被判
        # 「基岩没有这个目录」全丢掉。
        parts = tuple(rel.parent.parts)
        if len(parts) > 1 and parts[0] in ("block", "item"):
            dirname = parts[0]
        else:
            dirname = str(rel.parent).replace("\\", "/")
        key = f"{dirname}/{base}" if dirname not in ("", ".") else base
        slot = groups.setdefault(key, {"dir": dirname, "base": base})
        if channel:
            slot[channel] = path
        else:
            slot["color"] = path
    return groups


def should_skip(group: dict) -> str:
    """返回跳过原因，空串表示要转。"""
    base = group["base"]
    if base in set(data()["junk_base"]):
        return "作者留的废稿（junk）"
    if base in set(data()["shadowed_by_overlay"]):
        return "基岩该名字已被草边占用"
    dirname = group["dir"]
    top = dirname.split("/")[0]
    if top in SKIP_DIR_PREFIXES:
        return f"基岩没有 {top} 的 texture_set"
    # 判「基岩有没有 texture_set」要用基岩目录名（block→blocks、item→items），
    # 不能拿 Java 的目录名去比基岩的白名单。
    bed_dir = target_dir(dirname, base)
    if not is_pbr_dir(bed_dir):
        return f"基岩在 {bed_dir} 下没有 texture_set"
    if "color" not in group:
        return "只有通道图，没有基色"
    return ""


def color_ext(bed_base: str) -> str:
    """官方有些方块基色只有 .tga，写 png 会被官方自带的 tga 压过去。"""
    return ".tga" if bed_base in set(data()["tga_base"]) else ".png"


def source_fingerprint(group: dict) -> list:
    """源文件的「大小 + mtime_ns」指纹，增量判定的快路径（不读文件内容）。"""
    marks = []
    for slot in ("color", "spec", "normal"):
        path = group.get(slot)
        try:
            st = Path(path).stat()
            marks.append([int(st.st_size), int(st.st_mtime_ns)])
        except (OSError, TypeError):
            marks.append([0, 0])
    return marks


def content_hash(group: dict) -> list:
    """三槽文件的内容指纹 [[大小, sha1], ...]，只给 mtime 变了的情况兜底用。"""
    out = []
    for slot in ("color", "spec", "normal"):
        path = group.get(slot)
        try:
            digest = hashlib.sha1()
            with open(path, "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    digest.update(chunk)
            out.append([int(Path(path).stat().st_size), digest.hexdigest()])
        except (OSError, TypeError):
            out.append([0, ""])
    return out


def _already_done(prev: dict | None, key: str, group: dict, out_tex: Path) -> dict | None:
    """上一轮转好的组：源没动、三个产物都还在 → 直接复用。"""
    if not prev:
        return None
    old = prev.get(key)
    if not old:
        return None
    fp = source_fingerprint(group)
    if old.get("src") != fp:
        # mtime 变了不代表内容变了：源包重新解压 zip、从别处拷进来、清理工具改过
        # 时间戳都会走到这里。大小一致才值得读一遍算 sha1，命中就仍然复用
        #（老清单没有 src_hash，按「变了」处理；重转一次之后就有了）
        same_size = [m[0] for m in (old.get("src") or [])] == [m[0] for m in fp]
        old_hash = old.get("src_hash")
        if not (same_size and old_hash and content_hash(group) == old_hash):
            return None
        old = dict(old)
        old["src"] = fp
    rel = str(old.get("bed") or "")
    dest = (out_tex / Path(rel).parent) if rel else out_tex
    for name in (old.get("color"), old.get("mers"), old.get("normal")):
        if name and not (dest / str(name)).is_file():
            return None
    return old


# ---------------------------------------------------------------- 转换
def convert_pack(
    source: Path | str,
    out_dir: Path | str,
    pack_name: str = "",
    description: str = "",
    options: dict | None = None,
    manifest: dict | None = None,
    progress=None,
    should_stop=None,
) -> dict:
    """把一个 Java 资源包目录转成基岩包目录（out_dir 里就是包根）。

    options：metal（cut/f0/none）、emissive_scale、sss（bool）、flip_y（bool）、
             downscale_to（int，可选：基色与通道一起缩到该边长，保证同尺寸）
    manifest：增量清单 dict。传进来时它既是「上一轮的记录」也是这一轮的输出：
              options 变了（影响像素）就整包重转，没变就只转变过的组。
    """
    source = Path(source)
    out_dir = Path(out_dir)
    textures_root = source / "assets" / "minecraft" / "textures"
    opt = dict(options or {})
    result = {
        "ok": False,
        "out_dir": out_dir,
        "converted": 0,
        "with_normal": 0,
        "no_spec": 0,
        "skipped": 0,
        "unchanged": 0,
        "failures": [],
        "up_scaled": 0,
        "bit16": 0,
        "baked_normal": 0,
        "cancelled": False,
        "skip_detail": {},
        "incremental": False,
        "orphans": 0,
    }
    if not textures_root.is_dir():
        result["failures"].append(f"不是 Java 资源包：找不到 {textures_root}")
        return result

    # options 一变，像素口径就变了，旧产物不能复用
    prev_groups: dict = {}
    if manifest is not None and manifest.get("option") == _manifest_opt(opt):
        prev_groups = manifest.get("groups") or {}
        result["incremental"] = bool(prev_groups)

    groups = group_textures(textures_root)
    total = len(groups)
    out_tex = out_dir / "textures"
    out_tex.mkdir(parents=True, exist_ok=True)

    written: dict[str, dict] = {}
    taken: set[str] = set()
    todo: list[tuple[str, dict]] = []
    for index, (key, group) in enumerate(sorted(groups.items()), 1):
        if should_stop is not None and should_stop():
            result["cancelled"] = True
            break
        reason = should_skip(group)
        if reason:
            result["skipped"] += 1
            result["skip_detail"][reason] = result["skip_detail"].get(reason, 0) + 1
            continue
        # 折掉 Java 子目录之后可能撞名（block/oak_leaves 与 block/leaves/oak_leaves），
        # 先到先得，后来的记一笔跳过，别让两张图互相覆盖
        expect = (f"{target_dir(group['dir'], group['base'])}/"
                  f"{bedrock_name(group['base'], group['dir'])}")
        if expect in taken:
            result["skipped"] += 1
            reason = "输出路径重名（同名贴图先到先得）"
            result["skip_detail"][reason] = result["skip_detail"].get(reason, 0) + 1
            continue
        taken.add(expect)
        old = _already_done(prev_groups, key, group, out_tex)
        if old is not None:
            written[key] = old
            result["unchanged"] += 1
            result["converted"] += 1
            if old.get("normal"):
                result["with_normal"] += 1
            if not old.get("mers"):
                result["no_spec"] += 1
            if progress is not None:
                progress(index, total, f"{key}（未变，跳过）")
            continue
        todo.append((key, group))

    # 逐张转换：解码 + 缩放 + 编码都在 PIL/numpy 里，能放 GIL，线程池有实际收益
    done = 0
    base = total - len(todo)
    workers = max(1, int(opt.get("workers") or DEFAULT_WORKERS))
    workers = min(workers, len(todo) or 1)
    if workers == 1:
        for key, group in todo:
            if should_stop is not None and should_stop():
                result["cancelled"] = True
                break
            done += 1
            if progress is not None:
                progress(base + done, total, key)
            entry, delta, err = _run_one(key, group, out_dir, out_tex, opt)[1:]
            _absorb(result, written, key, entry, delta, err)
    elif todo:
        import concurrent.futures as cf

        with cf.ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_run_one, key, group, out_dir, out_tex, opt) for key, group in todo]
            for fut in cf.as_completed(futures):
                key, entry, delta, err = fut.result()
                done += 1
                if progress is not None:
                    progress(base + done, total, key)
                _absorb(result, written, key, entry, delta, err)
                if should_stop is not None and should_stop():
                    result["cancelled"] = True
                    for other in futures:
                        other.cancel()
                    break

    _write_pack_files(source, out_dir, pack_name or source.name, description)
    # 全量重转时清掉「本轮没登记」的旧产物：改名（床 light_gray→silver）、
    # 输出目录或分组规则一变，旧文件就会一直躺在包里没人管
    if not result["cancelled"] and result["unchanged"] == 0:
        result["orphans"] = _drop_orphans(out_tex, written)
    if manifest is not None:
        manifest["groups"] = written
        manifest["option"] = _manifest_opt(opt)
    result["ok"] = not result["failures"] or result["converted"] > 0
    result["total_groups"] = total
    return result


def _drop_orphans(out_tex: Path, written: dict) -> int:
    """删掉本轮没写过的贴图产物，返回删除数量。只在全量重转时调用。"""
    keep: set[Path] = set()
    for entry in written.values():
        rel = str(entry.get("bed") or "")
        sub = Path(rel).parent if rel else Path("")
        for name in (entry.get("color"), entry.get("mers"), entry.get("normal")):
            if name:
                keep.add((out_tex / sub / str(name)).resolve())
        if rel:
            keep.add((out_tex / sub / f"{Path(rel).name}.texture_set.json").resolve())
    removed = 0
    for path in out_tex.rglob("*"):
        if not path.is_file():
            continue
        low = path.name.lower()
        if not low.endswith((".tga", ".png", ".texture_set.json")):
            continue
        if path.resolve() in keep:
            continue
        try:
            path.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def _run_one(key: str, group: dict, out_dir: Path, out_tex: Path, opt: dict):
    """线程池里跑的一张：计数先记在自己身上，回主线程再合并，别并发改同一个 dict。"""
    delta = {"bit16": 0, "no_spec": 0, "up_scaled": 0, "with_normal": 0}
    try:
        entry = _convert_one(group, out_dir, out_tex, opt, delta)
        return key, entry, delta, None
    except Exception as exc:  # noqa: BLE001 — 一张错不能拖垮整包
        return key, None, delta, f"{key}: {type(exc).__name__}: {exc}"


def _absorb(result: dict, written: dict, key: str, entry, delta: dict, err) -> None:
    for name, value in (delta or {}).items():
        result[name] = result.get(name, 0) + int(value or 0)
    if err:
        result["failures"].append(err)
        return
    if entry:
        written[key] = entry
        result["converted"] += 1


# 引擎口径版本：转换算法本身改了（不是选项改了）也要让旧产物失效，否则增量会
# 一直复用按老规则转出来的图。2 = 锯片 3 帧重排 + 床 light_gray→silver 改名；
# 3 = 3 帧条带宽度规整成 2 的幂（否则帧宽 85.33 会错位）
PIPELINE_VERSION = 3


def _manifest_opt(opt: dict) -> dict:
    """只记影响像素结果的选项，换选项要重转。"""
    bake = bake_options(opt)
    # 梯度算子 / 合成方式只在非默认时才进签名：默认档（scharr/add）的像素与加开关
    # 之前逐字节一致，不该因此让所有老清单失效、整包重转一次。
    bake_sig: list = [bake["on"], bake["mode"], bake["levels"], bake["soft"],
                      bake["strength"], bake["blend"], bake["quant_height"],
                      bake["auto_range"], bake["edge"]]
    if bake["operator"] != "scharr":
        bake_sig.append(["operator", bake["operator"]])
    if bake["blend_mode"] != "add":
        bake_sig.append(["blend_mode", bake["blend_mode"]])
    if opt.get("normal_png"):
        # 只在开了 png 时进签名：默认 TGA 的产物与加开关前逐字节一致，不该让老清单失效
        bake_sig.append(["normal_png", True])
    return {
        "pipeline": PIPELINE_VERSION,
        "metal": opt.get("metal", "cut"),
        "emissive_scale": opt.get("emissive_scale"),
        "sss": bool(opt.get("sss", True)),
        "flip_y": bool(opt.get("flip_y", False)),
        "downscale_to": opt.get("downscale_to") or 0,
        "normal_resample": str(opt.get("normal_resample") or "vec"),
        "emissive_mode": str(opt.get("emissive_mode") or "fill"),
        "metal_max": opt.get("metal_max"),
        "metal_family": bool(opt.get("metal_family", True)),
        "emissive_not_metal": bool(opt.get("emissive_not_metal", True)),
        "bake": bake_sig,
    }


def _file_key(*paths: Path) -> str:
    h = hashlib.sha1()
    for path in paths:
        if path is None or not Path(path).is_file():
            h.update(b"-")
            continue
        h.update(hashlib.sha1(Path(path).read_bytes()).digest())
    return h.hexdigest()[:16]


# 基岩按「高/宽」自动分帧；这几个目标官方固定 3 帧，Java 侧帧数不同就得重排
FRAME3_TARGETS = {"stonecutter2_saw"}


def strip_to_3_frames(im: Image.Image) -> Image.Image:
    """纵向动画条带 → 基岩要的 3 帧。

    官方基岩 `stonecutter2_saw` 是 16×48（3 帧锯片滑动）。Java 的
    `stonecutter_saw` 有 2 帧（128×256）也有 4 帧（256×1024）的版本，帧数不符
    时引擎按 高/宽 取帧会错位甚至不动。做法：2 帧复用成 [f0,f1,f0]（照原工具，
    不凭空造帧）；>3 帧则等分取 3 帧，保留整轮动画相位。
    """
    w, h = im.size
    if w <= 0 or h % w:
        return im
    frames = h // w
    if frames == 3:
        return im
    if frames < 2:
        return im
    arr = np.asarray(im.convert("RGBA"))
    blocks = [arr[i * w:(i + 1) * w] for i in range(frames)]
    if frames == 2:
        picks = [blocks[0], blocks[1], blocks[0]]
    else:
        picks = [blocks[0], blocks[frames // 3], blocks[(2 * frames) // 3]]
    return Image.fromarray(np.concatenate(picks, axis=0), "RGBA")


def fit_strip_frames(im: Image.Image, cap: int = 0) -> Image.Image:
    """3 帧条带的帧宽收到 2 的幂，并保证「宽 × 3 == 高」。

    基岩按「高 / 宽」切帧，宽 85 会切出 85.33 像素，逐帧取图就错位。cap 是
    「最长边」上限，条带的高是宽的 3 倍，所以帧宽上限是 cap // 3；再往下取 2 的幂。
    """
    w, h = im.size
    if w <= 0 or h != w * 3:
        return im
    limit = w if not cap else min(w, max(8, int(cap) // 3))
    target = 1 << max(0, int(math.log2(max(limit, 1))))
    if target >= w:
        return im
    return im.resize((target, target * 3), Image.Resampling.LANCZOS)


def _convert_one(group: dict, out_dir: Path, out_tex: Path, opt: dict, result: dict) -> dict | None:
    bed_base = bedrock_name(group["base"], group["dir"])
    rel_dir = target_dir(group["dir"], group["base"])
    dest_dir = out_tex / rel_dir
    dest_dir.mkdir(parents=True, exist_ok=True)

    color, bit16 = load_rgba(group["color"])
    if bit16:
        result["bit16"] += 1
    cap = int(opt.get("downscale_to") or 0)
    if bed_base in FRAME3_TARGETS:
        # 条带要按「整帧」缩放：先并成 3 帧，再按帧宽收 2 的幂，别让最长边缩放算出 85.33
        color = fit_strip_frames(strip_to_3_frames(color), cap)
    elif cap and max(color.size) > cap:
        ratio = cap / max(color.size)
        color = color.resize((max(1, round(color.width * ratio)), max(1, round(color.height * ratio))),
                             Image.Resampling.LANCZOS)
    cw, ch = color.size

    ext = color_ext(bed_base)
    color_path = dest_dir / f"{bed_base}{ext}"

    def _write_color() -> None:
        if ext == ".tga":
            color_path.write_bytes(encode_tga(color))
        else:
            color.convert("RGBA").save(color_path, format="PNG")

    has_spec = group.get("spec") is not None
    if not has_spec:
        _write_color()
        result["no_spec"] += 1
        return {
            "bed": f"{rel_dir}/{bed_base}",
            "color": color_path.name,
            "hash": _file_key(group["color"]),
            "mers": "",
            "normal": "",
            "src": source_fingerprint(group),
            "src_hash": content_hash(group),
        }

    spec, _ = load_rgba(group["spec"])
    if bed_base in FRAME3_TARGETS:
        spec = strip_to_3_frames(spec)
    if spec.size != (cw, ch):
        spec = resize_nearest(spec, cw, ch)
        result["up_scaled"] += 1

    force_sss0 = bed_base in ("grass_side", "grass_side_snowed")
    mers = mers_array(np.asarray(spec, dtype=np.uint8), opt, bed_base)
    if force_sss0:
        mers[..., 3] = 0            # 官方 grass_side_mers 的 SSS 恒 0

    mers_path = dest_dir / f"{bed_base}_mers.tga"
    mers_path.write_bytes(encode_tga(mers))

    normal_name = ""
    normal_path: Path | None = None
    if opt.get("normal", True) and group.get("normal") is not None:
        nrm, _ = load_rgba(group["normal"])
        if bed_base in FRAME3_TARGETS:
            nrm = strip_to_3_frames(nrm)
        if nrm.size != (cw, ch):
            nrm = resize_normal(nrm, cw, ch, str(opt.get("normal_resample") or "vec"))
        nrm_arr = np.asarray(nrm, dtype=np.uint8)
        bake = bake_options(opt)
        if bake["on"] and bake["ao"] > 0:
            # AO 用烘焙前的原始 A（台阶化会把凹槽拍平成一块平台，算不出暗边）
            h_norm = nrm_arr[..., 3].astype(np.float64) / 255.0
            lo, hi = np.percentile(h_norm, 1.0), np.percentile(h_norm, 99.0)
            if hi - lo >= 8.0 / 255.0:
                h_norm = np.clip((h_norm - lo) / (hi - lo), 0.0, 1.0)
                color = apply_ao(color, height_ao(h_norm, bake["ao_radius"], bake["ao"]))
                result["ao_baked"] = result.get("ao_baked", 0) + 1
        if bake["on"]:
            # 烘焙在 LabPBR 口径（OpenGL 绿朝上）里做，之后再交给 normal_array 翻 G
            nrm_arr = bake_normal_from_height(
                nrm_arr, bake["levels"], bake["soft"], bake["strength"],
                bake["blend"], bake["quant_height"], mode=bake["mode"],
                auto_range=bake["auto_range"], edge=bake["edge"],
                operator=bake["operator"], blend_mode=bake["blend_mode"])
            result["baked_normal"] = result.get("baked_normal", 0) + 1
        nout = normal_array(nrm_arr, bool(opt.get("flip_y", False)))
        # 法线输出格式可选：默认仍是自写 32bpp TGA（历史口径），勾「法线用 PNG」
        # 就写 PNG。基岩按 texture_set 里不带扩展名的名字找文件，两种都认。
        n_ext = ".png" if opt.get("normal_png") else ".tga"
        normal_path = dest_dir / f"{bed_base}_normal{n_ext}"
        if n_ext == ".png":
            Image.fromarray(nout, "RGBA").save(normal_path, format="PNG")
        else:
            normal_path.write_bytes(encode_tga(nout))
        normal_name = f"{bed_base}_normal"
        result["with_normal"] += 1

    _write_color()
    ts = {
        "format_version": PACK_FORMAT,
        "minecraft:texture_set": {
            "color": bed_base,
            "metalness_emissive_roughness_subsurface": f"{bed_base}_mers",
        },
    }
    if normal_name:
        ts["minecraft:texture_set"]["normal"] = normal_name
    (dest_dir / f"{bed_base}.texture_set.json").write_text(
        json.dumps(ts, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    return {
        "bed": f"{rel_dir}/{bed_base}",
        "color": color_path.name,
        "hash": _file_key(group["color"], group.get("spec"), group.get("normal")),
        "mers": mers_path.name,
        "normal": normal_path.name if normal_name else "",
        "size": [cw, ch],
        "src": source_fingerprint(group),
        "src_hash": content_hash(group),
    }


def _next_version(out_dir: Path) -> list[int]:
    """本轮要写进 manifest 的版本号：patch 位在上一轮基础上 +1。

    基岩判断「要不要替换已装好的包」只看 uuid + version：uuid 稳定（按输出路径
    生成）而 version 恒为 1.0.0 时，改完贴图重打的包会被当成同一个旧包，玩家
    端不提示更新也换不掉。这里只动 patch 位，major/minor 留给人工在需要时改。
    """
    try:
        old = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
        ver = list((old.get("header") or {}).get("version") or [])
        if len(ver) >= 3 and all(isinstance(x, int) and x >= 0 for x in ver[:3]):
            return [int(ver[0]), int(ver[1]), int(ver[2]) + 1]
    except (OSError, ValueError):
        pass
    return list(MANIFEST_VERSION)


def _uuid4_shape(hex32: str) -> str:
    """把任意 32 位十六进制串变成「合法形状」的 UUID 字符串。

    基岩解析 manifest 的 uuid 时会校验 RFC 4122 的版本位与变体位，不合规就
    直接判成 `new UUID(0,0)`，界面上表现为一整套「未知资源包名称 / 未知资源包
    描述 / 未知资源包 ID / 未知资源包版本」，导入等于失败。
    （真实报错案例里能看到原句：Provided element is not a valid UUID in pack manifest.）

    以前这里是 `uuid.UUID(sha1[:32])`，把哈希直接当 hex——版本位等于 sha1 第 7
    字节高 4 位，只有 1/16 的概率恰好是合法值，于是同一份代码有时能导入、有时
    不能。这里只把第 7 字节高 4 位钉成 4（version 4）、第 9 字节高 2 位钉成 10
    （RFC 4122 variant），其余 122 位仍是哈希，所以**同一个输出目录的 uuid 依旧
    稳定**，已有的「同名同 uuid、版本号自增才更新」逻辑不受影响。
    """
    import uuid as _uuid

    raw = bytearray(_uuid.UUID(hex=hex32).bytes)
    raw[6] = (raw[6] & 0x0F) | 0x40
    raw[8] = (raw[8] & 0x3F) | 0x80
    return str(_uuid.UUID(bytes=bytes(raw)))


def _write_pack_files(source: Path, out_dir: Path, pack_name: str, description: str) -> None:
    """manifest.json / pack_icon.png / texts/*.lang。

    manifest 必须带 capabilities:["pbr"]，否则基岩不会启用 PBR 管线。
    """
    # 游戏内显示的包名：调用方传进来的名字可能是「源包名」也可能是「输出目录名」
    # （后者自带 [Bedrock] 256x 这样的尺寸档尾巴）。已经带了 [Bedrock] 就不再追加，
    # 否则同一档会出现 "... [Bedrock] 256x [Bedrock]"。
    label = str(pack_name or source.name)
    if "[Bedrock]" not in label:
        label = f"{label} [Bedrock]"

    # 同一路径每次转换的 uuid 要稳定：基岩按 uuid+version 判断更新
    seed = hashlib.sha1(str(out_dir).encode("utf-8")).hexdigest()
    version = _next_version(out_dir)
    manifest = {
        "format_version": 2,
        "header": {
            "name": label,
            "description": description or "由 MatogeDerive 从 Java LabPBR 包转换",
            "uuid": _uuid4_shape(seed[:32]),
            "version": version,
            "min_engine_version": [1, 21, 30],
        },
        "modules": [
            {
                "type": "resources",
                "uuid": _uuid4_shape(hashlib.sha1((seed + "mod").encode()).hexdigest()[:32]),
                "version": version,
            }
        ],
        "capabilities": ["pbr"],
    }
    # 换行固定成 \n：Windows 上 write_text 会把 \n 翻成 \r\n，虽然 JSON 允许，
    # 但基岩内部解析器对 CRLF 的容忍度没必要去赌
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    icon = source / "pack.png"
    if icon.is_file():
        shutil.copyfile(icon, out_dir / "pack_icon.png")
    texts = out_dir / "texts"
    texts.mkdir(exist_ok=True)
    lang = f"pack.name={label}\npack.description={description or 'Java LabPBR → Bedrock VV'}\n"
    for name in ("en_US.lang", "zh_CN.lang"):
        (texts / name).write_text(lang, encoding="utf-8", newline="\n")


def make_mcpack(pack_dir: Path | str, mcpack_path: Path | str | None = None) -> dict:
    """包目录 → .mcpack（就是 zip，先写 .part 再改名）。"""
    pack_dir = Path(pack_dir)
    mcpack_path = Path(mcpack_path) if mcpack_path else pack_dir.with_suffix(".mcpack")
    tmp = mcpack_path.with_name(mcpack_path.name + ".part")
    files = 0
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as zf:
            for path in sorted(pack_dir.rglob("*")):
                if not path.is_file():
                    continue
                zf.write(path, arcname=path.relative_to(pack_dir).as_posix())
                files += 1
        tmp.replace(mcpack_path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    return {"ok": True, "path": mcpack_path, "files": files, "bytes": mcpack_path.stat().st_size}


if __name__ == "__main__":  # 手动核对：python bedrock_convert.py <Java包目录> <输出目录>
    import sys

    if len(sys.argv) < 3:
        print("用法：python bedrock_convert.py <Java包目录> <输出目录>")
        raise SystemExit(2)
    info = convert_pack(sys.argv[1], sys.argv[2], pack_name=Path(sys.argv[1]).name)
    print(json.dumps({k: v for k, v in info.items() if k != "skip_detail"}, ensure_ascii=False, indent=2))
    print("跳过明细：", info["skip_detail"])
