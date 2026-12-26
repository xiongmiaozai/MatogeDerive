# -*- coding: utf-8 -*-
"""基岩烘焙调参预览：拿一张 `_n`，拖动层数/坡度，实时看「原法线 vs 合并后」。

四格并排（原法线 / 合并法线 / 原斜光 / 合并斜光），所见即所得：
预览走的就是 bedrock_convert.bake_normal_from_height，参数也就是面板上那两个。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

import core.bedrock_convert as bc
SIDE_FALLBACK = 256  # 不知道目标尺寸时按 256 算
CELL = 252           # 显示边长

_SMOOTH = True       # 放大显示默认走平滑：数据还是真实档位，只是别放大成马赛克


def _pixmap(rgb: np.ndarray) -> QPixmap:
    arr = np.ascontiguousarray(rgb, dtype=np.uint8)
    h, w = arr.shape[:2]
    if _SMOOTH:
        # 显示用 LANCZOS + 轻锐化：数据本来就是 128 档，放大看的是它的样子，
        # 双线性放大太软会把「坡」也糊掉，这里只补清晰度，不改数据。
        im = Image.fromarray(arr, "RGB").resize((CELL, CELL), Image.Resampling.LANCZOS)
        im = im.filter(ImageFilter.UnsharpMask(radius=1.2, percent=50, threshold=2))
        buf = np.ascontiguousarray(np.asarray(im, dtype=np.uint8))
        img = QImage(buf.data, CELL, CELL, 3 * CELL, QImage.Format_RGB888).copy()
        return QPixmap.fromImage(img)
    img = QImage(arr.data, w, h, 3 * w, QImage.Format_RGB888).copy()
    return QPixmap.fromImage(img).scaled(CELL, CELL, Qt.IgnoreAspectRatio,
                                         Qt.FastTransformation)


def _shade(rgba: np.ndarray) -> np.ndarray:
    """按一束斜光把法线打成灰度：坡的朝向和幅度直接看得出来。"""
    n = rgba[..., :3].astype(np.float64) / 255.0 * 2.0 - 1.0
    n /= np.maximum(np.linalg.norm(n, axis=-1, keepdims=True), 1e-6)
    light = np.array([-0.55, 0.55, 0.62])
    light = light / np.linalg.norm(light)
    d = np.clip((n * light).sum(axis=-1), 0.0, 1.0)
    v = (0.14 + 0.86 * d) * 255.0
    return np.repeat(v.round().astype(np.uint8)[..., None], 3, axis=2)


def _tilt(rgba: np.ndarray) -> float:
    n = rgba[..., :3].astype(np.float64) / 255.0 * 2.0 - 1.0
    n /= np.maximum(np.linalg.norm(n, axis=-1, keepdims=True), 1e-6)
    return float(np.degrees(np.arccos(np.clip(n[..., 2], 0.0, 1.0))).mean())


class BakePreviewDialog(QDialog):
    """烘焙参数试玩：调完点「用这组参数」把层数与坡度带回去。"""

    def __init__(self, parent=None, pack_dir: str = "", levels: int = 5,
                 soft: float = 0.6, strength: int = 30, blend: float = 1.0,
                 side: int = 0, mode: str = "smooth",
                 operator: str = "scharr", blend_mode: str = "add"):
        super().__init__(parent)
        self.setWindowTitle("烘焙预览 · 拖动看高度")
        self.setMinimumSize(852, 604)
        # 对话框是独立顶层窗口，吃不到主窗的 QSS，手动接一份才跟主题一致
        host = parent.window() if parent is not None else None
        if host is not None and host.styleSheet():
            self.setStyleSheet(host.styleSheet())
        self._soft = float(soft)
        self._blend = float(blend)
        self._mode = str(mode or "smooth")
        self._operator = str(operator or "scharr")
        self._blend_mode = str(blend_mode or "add")
        # side 就是面板上「输出尺寸」的边长；0 = 跟随源（不缩）
        self._panel_side = max(0, int(side or 0))
        self._side = self._panel_side
        self._real = 0          # 这张图实际参与计算的边长，_load 里填
        self._raw = 1024        # 源贴图边长
        self._src: np.ndarray | None = None
        self._files: list[Path] = self._collect(pack_dir)
        self._idx = 0

        root = QHBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(14)

        # ---- 左：四格 ----
        left = QVBoxLayout()
        left.setSpacing(8)
        grid = QHBoxLayout()
        grid.setSpacing(8)
        col1 = QVBoxLayout()
        col1.setSpacing(6)
        col1.addWidget(self._cap("原法线 RGB"))
        self.lab_n0 = QLabel()
        col1.addWidget(self.lab_n0)
        col1.addWidget(QLabel("原 · 斜光"))
        self.lab_s0 = QLabel()
        col1.addWidget(self.lab_s0)
        col2 = QVBoxLayout()
        col2.setSpacing(6)
        col2.addWidget(self._cap("合并后 RGB"))
        self.lab_n1 = QLabel()
        col2.addWidget(self.lab_n1)
        col2.addWidget(QLabel("合并后 · 斜光"))
        self.lab_s1 = QLabel()
        col2.addWidget(self.lab_s1)
        grid.addLayout(col1)
        grid.addLayout(col2)
        left.addLayout(grid)
        self.lbl_stat = QLabel("")
        self.lbl_stat.setObjectName("pageSubtitle")
        self.lbl_stat.setWordWrap(True)
        left.addWidget(self.lbl_stat)
        left.addStretch(1)
        root.addLayout(left)

        # ---- 右：选图 + 滑块 ----
        right = QVBoxLayout()
        right.setSpacing(10)
        right.addWidget(self._cap("贴图"))
        self.combo = QComboBox()
        self.combo.setMinimumWidth(240)
        for path in self._files:
            self.combo.addItem(path.stem.replace("_n", ""), str(path))
        self.combo.currentIndexChanged.connect(self._on_pick)
        right.addWidget(self.combo)
        pick = QHBoxLayout()
        pick.setSpacing(6)
        self.btn_prev = QPushButton("上一张")
        self.btn_prev.clicked.connect(lambda: self._step(-1))
        self.btn_next = QPushButton("下一张")
        self.btn_next.clicked.connect(lambda: self._step(1))
        btn_file = QPushButton("选文件…")
        btn_file.clicked.connect(self._pick_file)
        pick.addWidget(self.btn_prev)
        pick.addWidget(self.btn_next)
        pick.addWidget(btn_file)
        right.addLayout(pick)
        if not self._files:
            tip = QLabel("这个源包里没找到带高度的 _n。用「选文件…」直接挑一张。")
            tip.setWordWrap(True)
            right.addWidget(tip)

        # 尺寸档：默认跟随面板，但允许临时换档对比「缩到 256 还剩多少细节」
        right.addWidget(self._cap("预览尺寸"))
        self.combo_side = QComboBox()
        self.combo_side.addItem("跟随面板（实转口径）", -1)
        for _v in (128, 256, 512, 1024):
            self.combo_side.addItem(f"{_v}x", _v)
        self.combo_side.addItem("源尺寸（不缩）", 0)
        base = self._panel_side or 0
        idx = self.combo_side.findData(base) if base else 0
        self.combo_side.setCurrentIndex(max(0, idx))
        self.combo_side.currentIndexChanged.connect(self._on_side)
        right.addWidget(self.combo_side)
        self.chk_pixel = QCheckBox("像素级放大（看真实颗粒）")
        self.chk_pixel.toggled.connect(self._on_pixel_mode)
        right.addWidget(self.chk_pixel)

        right.addWidget(self._cap("高度处理"))
        self.combo_mode = QComboBox()
        self.combo_mode.addItem("连续高度（推荐）", "smooth")
        self.combo_mode.addItem("台阶化（分层素材才用）", "stair")
        idx = self.combo_mode.findData(self._mode)
        self.combo_mode.setCurrentIndex(max(0, idx))
        self.combo_mode.currentIndexChanged.connect(self._on_mode)
        right.addWidget(self.combo_mode)
        self.chk_pixel.setToolTip(
            "关掉平滑放大、按最近邻放大，看的是真实像素颗粒（写实判断用）")

        right.addWidget(self._cap("梯度算子"))
        self.combo_op = QComboBox()
        self.combo_op.addItem("scharr（默认）", "scharr")
        self.combo_op.addItem("sobel", "sobel")
        self.combo_op.addItem("simple（四邻域）", "simple")
        self.combo_op.setCurrentIndex(max(0, self.combo_op.findData(self._operator)))
        self.combo_op.currentIndexChanged.connect(self._on_op)
        right.addWidget(self.combo_op)

        right.addWidget(self._cap("合成方式"))
        self.combo_blend = QComboBox()
        self.combo_blend.addItem("叠加（默认）", "add")
        self.combo_blend.addItem("overlay", "overlay")
        self.combo_blend.setCurrentIndex(max(0, self.combo_blend.findData(self._blend_mode)))
        self.combo_blend.currentIndexChanged.connect(self._on_blend)
        right.addWidget(self.combo_blend)

        self.sl_levels, self.lab_levels = self._slider(right, "层数", 2, 16, int(levels),
                                                       "只对台阶化有效：少=台阶落差大，多=碎")
        self.sl_strength, self.lab_strength = self._slider(right, "坡度", 0, 100, int(strength),
                                                           "40≈倾角 26–40°，80≈35–45°，160 之后趋饱和")
        right.addStretch(1)

        self.lbl_hint = QLabel("")
        self.lbl_hint.setObjectName("pageSubtitle")
        self.lbl_hint.setWordWrap(True)
        right.addWidget(self.lbl_hint)

        row = QHBoxLayout()
        row.setSpacing(8)
        btn_apply = QPushButton("用这组参数")
        btn_apply.setObjectName("primaryButton")
        btn_apply.clicked.connect(self.accept)
        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(self.reject)
        row.addWidget(btn_apply)
        row.addWidget(btn_close)
        right.addLayout(row)
        holder = QWidget()
        holder.setLayout(right)
        holder.setFixedWidth(268)
        root.addWidget(holder)

        if self._files:
            self._load(0)
        self.sl_levels.setEnabled(self._mode == "stair")

    # ------------------------------------------------------------------ 内部
    def _cap(self, text: str) -> QLabel:
        lab = QLabel(text)
        lab.setObjectName("fieldLabel")
        return lab

    def _slider(self, parent: QVBoxLayout, title: str, lo: int, hi: int, value: int,
                tip: str) -> tuple[QSlider, QLabel]:
        head = QHBoxLayout()
        name = QLabel(title)
        name.setObjectName("fieldLabel")
        head.addWidget(name)
        head.addStretch(1)
        val = QLabel(str(value))
        val.setMinimumWidth(34)
        val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        head.addWidget(val)
        parent.addLayout(head)
        sl = QSlider(Qt.Horizontal)
        sl.setRange(lo, hi)
        sl.setValue(value)
        sl.setToolTip(tip)
        sl.valueChanged.connect(self._refresh)
        sl.valueChanged.connect(lambda v, lab=val: lab.setText(str(v)))
        parent.addWidget(sl)
        return sl, val

    @staticmethod
    def _collect(pack_dir: str) -> list[Path]:
        """挑几张值得看的 `_n`：优先常见石/砖/木，再顺序补几张有高度的。

        全包 1000+ 张逐张开解码要几十秒，不能每次开对话框都这么干；
        想要别的贴图走下面的「选文件…」。
        """
        if not pack_dir:
            return []
        root = Path(pack_dir)
        if not root.is_dir():
            return []
        out: list[Path] = []
        seen: set[Path] = set()

        def _usable(path: Path) -> bool:
            try:
                with Image.open(path) as im:
                    a = np.asarray(im.convert("RGBA"), dtype=np.uint8)[..., 3]
            except Exception:  # noqa: BLE001 — 坏图跳过，别让预览打不开
                return False
            return a.size > 0 and np.unique(a).size > 3

        preferred = ("stone_bricks", "cobblestone", "stone", "bricks", "deepslate_tiles",
                     "polished_andesite", "smooth_stone", "sandstone", "nether_bricks",
                     "oak_planks", "mossy_cobblestone", "quartz_block")
        index: dict[str, Path] = {}
        for path in root.rglob("*_n.png"):
            index.setdefault(path.stem[:-2], path)
        for name in preferred:
            path = index.get(name)
            if path and path not in seen and _usable(path):
                out.append(path)
                seen.add(path)
            if len(out) >= 6:
                return out
        if out:
            return out
        for path in sorted(root.rglob("*_n.png"))[:60]:
            if path in seen:
                continue
            if _usable(path):
                out.append(path)
                seen.add(path)
            if len(out) >= 6:
                break
        return out

    def _on_pick(self, index: int) -> None:
        if 0 <= index < len(self._files):
            self._load(index)

    def _step(self, delta: int) -> None:
        if not self._files:
            return
        self._load((self._idx + delta) % len(self._files))

    def _pick_file(self) -> None:
        """任意挑一张 `_n`（不在源包里也行），直接加进列表并显示。"""
        path, _ = QFileDialog.getOpenFileName(
            self, "选一张 _n", str(self._files[0].parent) if self._files else "",
            "法线贴图 (*_n.png);;PNG (*.png)")
        if not path:
            return
        target = Path(path)
        if target not in self._files:
            self._files.append(target)
            self.combo.blockSignals(True)
            self.combo.addItem(target.stem.replace("_n", ""), str(target))
            self.combo.blockSignals(False)
        self._load(self._files.index(target))

    def _fit(self, im: Image.Image) -> Image.Image:
        """和实际转换同一条路：只缩不放，法线走向量面积平均（不是最近邻抽点）。"""
        target = self._side or min(SIDE_FALLBACK, max(im.size))
        if max(im.size) <= target:
            return im
        w, h = im.size
        ratio = target / max(w, h)
        tw, th = max(1, round(w * ratio)), max(1, round(h * ratio))
        return bc.resize_normal(im, tw, th, "vec")

    def _on_side(self, index: int) -> None:
        """换预览尺寸档：-1 = 跟随面板，0 = 不缩。"""
        val = self.combo_side.itemData(index)
        if val is None:
            return
        self._side = self._panel_side if int(val) == -1 else int(val)
        if self._files:
            self._load(self._idx)

    def _on_mode(self, index: int) -> None:
        self._mode = str(self.combo_mode.itemData(index) or "smooth")
        self.sl_levels.setEnabled(self._mode == "stair")
        self._refresh()

    def _on_op(self, index: int) -> None:
        self._operator = str(self.combo_op.itemData(index) or "scharr")
        self._refresh()

    def _on_blend(self, index: int) -> None:
        self._blend_mode = str(self.combo_blend.itemData(index) or "add")
        self._refresh()

    def _on_pixel_mode(self, on: bool) -> None:
        global _SMOOTH
        _SMOOTH = not bool(on)
        self._refresh()

    def _load(self, index: int) -> None:
        self._idx = index
        path = self._files[index]
        try:
            with Image.open(path) as im:
                self._raw = max(im.size)
                im = self._fit(im.convert("RGBA"))
                self._real = im.size[0]
                self._src = np.asarray(im, dtype=np.uint8).copy()
        except Exception as exc:  # noqa: BLE001
            self.lbl_stat.setText(f"读不出来：{type(exc).__name__}: {exc}")
            return
        if self.combo.currentIndex() != index:
            self.combo.blockSignals(True)
            self.combo.setCurrentIndex(index)
            self.combo.blockSignals(False)
        self._refresh()

    def params(self) -> dict:
        return {
            "levels": int(self.sl_levels.value()),
            "soft": self._soft,
            "strength": float(self.sl_strength.value()),
            "blend": self._blend,
            "mode": self._mode,
            "auto_range": True,
            "operator": self._operator,
            "blend_mode": self._blend_mode,
        }

    def values(self) -> tuple[int, int]:
        return int(self.sl_levels.value()), int(self.sl_strength.value())

    def _refresh(self, *_args) -> None:
        if self._src is None:
            return
        out = bc.bake_normal_from_height(self._src, quant_height=True, **self.params())
        self.lab_n0.setPixmap(_pixmap(self._src[..., :3]))
        self.lab_s0.setPixmap(_pixmap(_shade(self._src)))
        self.lab_n1.setPixmap(_pixmap(out[..., :3]))
        self.lab_s1.setPixmap(_pixmap(_shade(out)))
        d0, d1 = _tilt(self._src), _tilt(out)
        lv0 = np.unique(self._src[..., 3]).size
        lv1 = np.unique(out[..., 3]).size
        where = (f"缩到 {self._real}x 算" if self._side and self._real < self._side
                 else f"按源尺寸 {self._real}x 算")
        zoom = f"，显示放大 {CELL / max(self._real, 1):.1f}×{'（像素级）' if not _SMOOTH else '（平滑）'}"
        tail = "" if lv0 > 2 else "（这张 _n 的 A 几乎没有高度，烘焙对它无效，换一张看）"
        self.lbl_stat.setText(
            f"{where}：平均倾角 {d0:.1f}° → {d1:.1f}°（+{d1 - d0:.1f}°）；"
            f"高度档位 {lv0} → {lv1}{zoom}｜{self._operator} / {self._blend_mode}。{tail}")
        how = ("overlay 合成：原法线当基底，明暗中线决定坡度被压还是提，细部留得更多"
               if self._blend_mode == "overlay"
               else "坡度是叠加在原法线上的（不是插值），所以原法线的细部不会被冲掉")
        self.lbl_hint.setText(
            f"{how}；把层数减小、坡度加大，台阶会更「高」。\n"
            "预览的尺寸跟面板「输出尺寸」一致、降采样也跟实转同一条路（向量面积平均），"
            "128x 下看着碎就是实转会碎。")
