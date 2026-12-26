# -*- coding: utf-8 -*-
"""「无缝修补」页：一张包扫一遍接缝比，勾选后按 v5 窄带嫁接修边界。

跟「尺寸转化」「版本转化」「基岩转换」并列的第四个窗口，但性质不同：
前面三条是**派生**（母版 → 另一份包），这一条是**原位修补**（改母版本身）。
所以默认走「镜像输出」不碰源包；要写回母版必须显式切到「原地写回」，
并且每张都会先留一份 `.bak_seam` 备份。

口径全部来自 seam_core.py，界面只负责收集参数、跑线程、报统计：
- band 是 1024x 下的绝对像素，其它边长自动等比；<256 的图直接禁勾（那是派生包）；
- 顺序固定 albedo → _n（重归一化）→ alpha 高度；
- `_s` 的 A 是发光掩码，只 wrap RGB，A 不动。
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from PIL import Image as PILImage

import legacy.seam_core as sc
COLS = ["", "贴图", "尺寸", "横向缝", "纵向缝", "边缘细节", "状态"]
GRADE_TEXT = {"ok": "正常", "warn": "建议修", "bad": "肉眼可见", "skip": "派生包·禁修"}
GRADE_COLOR = {"ok": "#39a05a", "warn": "#c98a1b", "bad": "#c0433a", "skip": "#8a8a8a"}


def default_out_for(src_root: Path) -> Path:
    """默认输出：放在包**外面**、跟包同级，名字带上包名。

    源包是只读母版，产物绝不写进 `assets\\minecraft` 里面；
    同级命名带包名，是为了同一个发布目录下多个包不互相覆盖。
    """
    p = Path(src_root)
    pack = p
    if p.name == "textures" and p.parent.name == "minecraft" and p.parent.parent.name == "assets":
        pack = p.parent.parent.parent
    return pack.parent / f"{pack.name} 无缝修补"


def _np_to_qimage(arr: np.ndarray) -> QImage:
    arr = np.ascontiguousarray(arr)
    h, w = arr.shape[:2]
    fmt = QImage.Format_RGBA8888 if arr.shape[-1] == 4 else QImage.Format_RGB888
    img = QImage(arr.data, w, h, arr.strides[0], fmt)
    return img.copy()


class ScanWorker(QObject):
    progress = Signal(int, int, str)
    done = Signal(list)

    def __init__(self, root: Path):
        super().__init__()
        self.root = root

    @Slot()
    def run(self) -> None:
        try:
            items = sc.scan(self.root)
        except Exception as exc:  # noqa: BLE001 — 线程里抛异常会静默死掉
            print(f"[seam] 扫描失败：{exc}", flush=True)
            items = []
        for i, it in enumerate(items):
            self.progress.emit(i + 1, len(items), it.get("group", ""))
        self.done.emit(items)


class FixWorker(QObject):
    progress = Signal(int, int, str)
    done = Signal(dict)

    def __init__(self, items, band, seed, opts, out_root, src_root, inplace):
        super().__init__()
        self.items = items
        self.band = band
        self.seed = seed
        self.opts = opts
        self.out_root = out_root
        self.src_root = src_root
        self.inplace = inplace
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    @Slot()
    def run(self) -> None:
        try:
            info = sc.fix_many(
                self.items, self.band, self.seed, self.opts,
                self.out_root, self.src_root, self.inplace,
                progress=lambda i, t, k: self.progress.emit(i, t, k),
                should_stop=lambda: self._stop,
            )
        except Exception as exc:  # noqa: BLE001
            info = {"ok": False, "done": [], "failed": [{"group": "-", "error": str(exc)}],
                    "total": len(self.items), "elapsed": 0.0,
                    "out_root": str(self.out_root or ""), "inplace": self.inplace}
        self.done.emit(info)


class SeamPanel(QWidget):
    """一屏完成：选源包 → 扫描 → 勾选 → 修补 → 看修前修后平铺。"""

    finished = Signal(dict)   # 主窗拿去做项目记录 / 卡片摘要 / 审计

    def __init__(self, parent: QWidget | None = None, app_settings=None):
        super().__init__(parent)
        self.app_settings = app_settings
        self._items: list[dict] = []
        self._thread: QThread | None = None
        self._scan_thread: QThread | None = None
        self._worker = None
        self._scan_worker = None
        self._src_root: Path | None = None
        self._out_root: Path | None = None
        self._last_result: dict | None = None
        self._preview_paths: dict[str, Path] = {}
        self._preview_pix: QPixmap | None = None
        self._view_mode = "pair"
        # 调参实时预览：防抖 350ms，避免拖一次 spinbox 触发十几次重算
        self._tune_timer = QTimer(self)
        self._tune_timer.setSingleShot(True)
        self._tune_timer.setInterval(350)
        self._tune_timer.timeout.connect(self._refresh_preview)
        # 拖进去就用：整包目录 → 扫描；一组 png → 当临时包导入
        self.setAcceptDrops(True)
        self._build()

    # ------------------------------------------------------------ 构建
    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(10)

        outer.addWidget(self._build_source_card())

        self.metric_row = QHBoxLayout()
        self.metric_row.setSpacing(10)
        self.m_values: dict[str, QLabel] = {}
        for key, title in (("scanned", "已扫描"), ("todo", "待修"), ("worst", "最差缝比"),
                           ("fixed", "已修通道")):
            card = QFrame()
            card.setObjectName("metricCard")
            lay = QVBoxLayout(card)
            lay.setContentsMargins(12, 8, 12, 8)
            lay.setSpacing(2)
            val = QLabel("—")
            val.setObjectName("metricValue")
            val.setProperty("empty", True)
            cap = QLabel(title)
            cap.setObjectName("metricTitle")
            lay.addWidget(val)
            lay.addWidget(cap)
            self.m_values[key] = val
            self.metric_row.addWidget(card, 1)
        outer.addLayout(self.metric_row)

        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        split.addWidget(self._build_table_card())
        split.addWidget(self._build_preview_card())
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setSizes([640, 420])
        outer.addWidget(split, 1)

        # 调带宽 / 开关 = 直接改预览，不落盘；用户看满意了再点「应用选中组」
        self.spin_band.valueChanged.connect(self._queue_preview)
        self.chk_height.toggled.connect(self._queue_preview)
        self.chk_renorm.toggled.connect(self._queue_preview)

        outer.addWidget(self._build_action_row())

    def _build_source_card(self) -> QWidget:
        card = QWidget()
        card.setObjectName("cardPanel")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        row1 = QHBoxLayout()
        row1.setSpacing(8)
        lab = QLabel("源包")
        lab.setObjectName("fieldLabel")
        row1.addWidget(lab)
        self.edit_src = QLineEdit()
        self.edit_src.setPlaceholderText("选一个 1024x 母包目录，或直接「导入图片组」（拖 png 进来也行）")
        row1.addWidget(self.edit_src, 1)
        self.btn_browse = QPushButton("浏览…")
        self.btn_browse.setObjectName("ghostButton")
        self.btn_browse.clicked.connect(self._pick_source)
        row1.addWidget(self.btn_browse)
        self.btn_import = QPushButton("导入图片组…")
        self.btn_import.setObjectName("ghostButton")
        self.btn_import.setToolTip(
            "直接选一组 png：按 基色 / _n / _s 自动成组，不用先有整包。也可以把文件拖到这一页")
        self.btn_import.clicked.connect(self._pick_files)
        row1.addWidget(self.btn_import)
        self.btn_scan = QPushButton("扫描接缝")
        self.btn_scan.setObjectName("ghostButton")
        self.btn_scan.clicked.connect(self.start_scan)
        row1.addWidget(self.btn_scan)
        lay.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(8)
        lab2 = QLabel("带宽")
        lab2.setObjectName("fieldLabel")
        row2.addWidget(lab2)
        self.spin_band = QSpinBox()
        self.spin_band.setRange(12, 256)
        self.spin_band.setValue(sc.BASE_BAND)
        self.spin_band.setSuffix(" px@1024")
        self.spin_band.setToolTip("v5 只改边界这么宽的窄带；其它分辨率的图按 边长/1024 等比换算")
        row2.addWidget(self.spin_band)

        self.chk_height = QCheckBox("修 _n 高度")
        self.chk_height.setChecked(True)
        self.chk_height.setToolTip("_n 的 alpha 是 POM 高度，无缝后必须单独 wrap，否则视差会把缝放大")
        row2.addWidget(self.chk_height)

        self.chk_renorm = QCheckBox("法线重归一化")
        self.chk_renorm.setChecked(True)
        self.chk_renorm.setToolTip("wrap 后法线长度会漂移，不归一化光照会发灰")
        row2.addWidget(self.chk_renorm)

        row2.addStretch(1)

        self.btn_mode_copy = QPushButton("镜像输出")
        self.btn_mode_copy.setObjectName("segButton")
        self.btn_mode_copy.setCheckable(True)
        self.btn_mode_copy.setChecked(True)
        self.btn_mode_copy.setToolTip("修好的图拷到输出目录，源包一个字节都不动")
        self.btn_mode_copy.clicked.connect(lambda: self._set_mode(False))
        row2.addWidget(self.btn_mode_copy)

        self.btn_mode_inplace = QPushButton("原地写回")
        self.btn_mode_inplace.setObjectName("segButton")
        self.btn_mode_inplace.setCheckable(True)
        self.btn_mode_inplace.setToolTip("直接写回源包，每张先留 .bak_seam 备份")
        self.btn_mode_inplace.clicked.connect(lambda: self._set_mode(True))
        row2.addWidget(self.btn_mode_inplace)
        lay.addLayout(row2)

        row3 = QHBoxLayout()
        row3.setSpacing(8)
        lab3 = QLabel("输出")
        lab3.setObjectName("fieldLabel")
        row3.addWidget(lab3)
        self.edit_out = QLineEdit()
        self.edit_out.setPlaceholderText("默认：<项目文件夹>\\无缝修补")
        row3.addWidget(self.edit_out, 1)
        self.btn_out = QPushButton("浏览…")
        self.btn_out.setObjectName("ghostButton")
        self.btn_out.clicked.connect(self._pick_out)
        row3.addWidget(self.btn_out)
        lay.addLayout(row3)
        return card

    def _build_table_card(self) -> QWidget:
        card = QWidget()
        card.setObjectName("cardPanel")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel("贴图")
        title.setObjectName("fieldLabel")
        head.addWidget(title)
        self.edit_filter = QLineEdit()
        self.edit_filter.setPlaceholderText("筛选：名字包含…（如 planks、glass、wool）")
        self.edit_filter.setClearButtonEnabled(True)
        self.edit_filter.textChanged.connect(self._apply_filter)
        head.addWidget(self.edit_filter, 1)
        self.btn_filter_check = QPushButton("勾选筛选结果")
        self.btn_filter_check.setObjectName("ghostButton")
        self.btn_filter_check.clicked.connect(self._check_visible)
        head.addWidget(self.btn_filter_check)
        self.btn_none = QPushButton("全不选")
        self.btn_none.setObjectName("ghostButton")
        self.btn_none.clicked.connect(lambda: self._check_by_grade(set()))
        head.addWidget(self.btn_none)
        lay.addLayout(head)

        hint = QLabel("Ctrl/Shift 多选一组 → 右侧直接看修前/修后；调带宽会实时重算（不落盘）")
        hint.setObjectName("pageSubtitle")
        lay.addWidget(hint)

        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        # 多选：用户自己挑一组贴图调参数看效果，是这个页面的主要用法
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Fixed)
        self.table.setColumnWidth(0, 30)
        hh.setSectionResizeMode(1, QHeaderView.Stretch)
        for c in range(2, len(COLS)):
            hh.setSectionResizeMode(c, QHeaderView.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.table.itemChanged.connect(self._on_item_changed)
        lay.addWidget(self.table, 1)
        return card

    def _build_preview_card(self) -> QWidget:
        card = QWidget()
        card.setObjectName("cardPanel")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel("2×2 平铺 · 修前 / 修后")
        title.setObjectName("fieldLabel")
        head.addWidget(title)
        head.addStretch(1)
        self.btn_pair = QPushButton("并排")
        self.btn_pair.setObjectName("segButton")
        self.btn_pair.setCheckable(True)
        self.btn_pair.setChecked(True)
        self.btn_pair.clicked.connect(lambda: self._set_view("pair"))
        head.addWidget(self.btn_pair)
        self.btn_before = QPushButton("只看修前")
        self.btn_before.setObjectName("segButton")
        self.btn_before.setCheckable(True)
        self.btn_before.clicked.connect(lambda: self._set_view("before"))
        head.addWidget(self.btn_before)
        self.btn_after = QPushButton("只看修后")
        self.btn_after.setObjectName("segButton")
        self.btn_after.setCheckable(True)
        self.btn_after.clicked.connect(lambda: self._set_view("after"))
        head.addWidget(self.btn_after)
        lay.addLayout(head)

        self.lbl_preview = QLabel("Ctrl/Shift 选一组贴图，这里出「修前 → 修后」")
        self.lbl_preview.setObjectName("imageWell")
        self.lbl_preview.setAlignment(Qt.AlignCenter)
        self.lbl_preview.setMinimumSize(280, 280)
        lay.addWidget(self.lbl_preview, 1)

        self.lbl_preview_cap = QLabel("")
        self.lbl_preview_cap.setObjectName("pageSubtitle")
        self.lbl_preview_cap.setWordWrap(True)
        lay.addWidget(self.lbl_preview_cap)
        return card

    def _build_action_row(self) -> QWidget:
        row = QWidget()
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(8)
        lay.addWidget(self.progress, 1)

        self.lbl_state = QLabel("就绪")
        self.lbl_state.setObjectName("pageSubtitle")
        lay.addWidget(self.lbl_state)

        self.btn_open = QPushButton("打开输出")
        self.btn_open.setObjectName("ghostButton")
        self.btn_open.clicked.connect(self._open_out)
        lay.addWidget(self.btn_open)

        self.btn_stop = QPushButton("停止")
        self.btn_stop.setObjectName("ghostButton")
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self.stop)
        lay.addWidget(self.btn_stop)

        self.btn_run = QPushButton("应用选中组")
        self.btn_run.setObjectName("primaryButton")
        self.btn_run.setToolTip("把当前选中的这一组写盘（镜像输出或原地写回，按上面的模式）")
        self.btn_run.clicked.connect(lambda: self.apply_selection())
        lay.addWidget(self.btn_run)

        self.btn_run_checked = QPushButton("应用勾选")
        self.btn_run_checked.setObjectName("ghostButton")
        self.btn_run_checked.setToolTip("按勾选框批量应用（「勾选筛选结果」勾出来的那一批）")
        self.btn_run_checked.clicked.connect(lambda: self.start_fix())
        lay.addWidget(self.btn_run_checked)
        return row

    # ------------------------------------------------------------ 参数
    def _inplace(self) -> bool:
        return self.btn_mode_inplace.isChecked()

    def _set_mode(self, inplace: bool) -> None:
        self.btn_mode_inplace.setChecked(inplace)
        self.btn_mode_copy.setChecked(not inplace)
        self.edit_out.setEnabled(not inplace)
        self.btn_out.setEnabled(not inplace)

    def options(self) -> dict:
        return {
            "band": int(self.spin_band.value()),
            "seed": 3,
            "fix_height": bool(self.chk_height.isChecked()),
            "renorm": bool(self.chk_renorm.isChecked()),
            "inplace": self._inplace(),
        }

    def set_source(self, path: str) -> None:
        """主窗把当前项目的源包塞进来；同一个包不重复重置输出目录。"""
        text = str(path or "")
        if not text:
            return
        changed = text != self.edit_src.text().strip()
        self.edit_src.setText(text)
        if changed:
            self._items = []
            self.table.setRowCount(0)
            self.edit_filter.clear()
            self._preview_pix = None
            self.lbl_preview.clear()
            self.lbl_preview.setText("扫描后 Ctrl/Shift 选一组贴图，这里出「修前 → 修后」")
            self.lbl_preview_cap.setText("")
            self._set_metrics(scanned=0, todo=0, worst=None, fixed=0)
        self._src_root = self._resolve_src_root(Path(text))
        if not self.edit_out.text().strip() and self._src_root is not None:
            self.edit_out.setText(str(default_out_for(self._src_root)))

    def set_out_dir(self, path: str) -> None:
        if str(path or "").strip():
            self.edit_out.setText(str(path))

    def _resolve_src_root(self, path: Path) -> Path:
        """用户可能选包根、也可能选到 textures 里；统一回到 textures 这一层。"""
        p = Path(path)
        if (p / "assets" / "minecraft" / "textures").is_dir():
            return p / "assets" / "minecraft" / "textures"
        if p.name == "textures":
            return p
        if (p / "minecraft" / "textures").is_dir():
            return p / "minecraft" / "textures"
        return p

    # ------------------------------------------------------------ 选目录
    def _pick_source(self) -> None:
        start = self.edit_src.text().strip() or ""
        d = QFileDialog.getExistingDirectory(self, "选源包（1024x 母包）", start)
        if d:
            self.set_source(d)

    def _pick_files(self) -> None:
        """直接选一组 png（同一张贴图的 基色/_n/_s 一起选）。"""
        start = self.edit_src.text().strip()
        files, _ = QFileDialog.getOpenFileNames(
            self, "选一组贴图（基色 + _n + _s 一起选）",
            start if Path(start).is_dir() else "", "PNG 图片 (*.png)")
        if files:
            self.import_files(files)

    def import_files(self, paths) -> None:
        """把一组散图当「一个临时包」用：按 基色/_n/_s 归组，直接进表调参。

        这是最轻的入口——用户手上一张沙子的三件套（sand / sand_n / sand_s），
        不想为了看效果先摆一套包目录结构，拖进来就应该能调。
        """
        files = [Path(p) for p in paths if str(p).lower().endswith(".png")]
        if not files:
            return
        groups: dict[str, dict[str, Path]] = {}
        for p in files:
            groups.setdefault(sc.group_key(p.stem), {})[sc.channel_of(p.stem)] = p

        items: list[dict] = []
        skipped: list[str] = []
        for key, chans in groups.items():
            base = chans.get("base")
            if base is None:
                skipped.append(key)
                continue
            m = sc.measure_path(base, 256)
            if m is None:
                skipped.append(key)
                continue
            items.append({
                "group": base.stem,
                "albedo": str(base),
                "channels": sorted(chans.keys()),
                "lr": round(m["lr"], 3),
                "tb": round(m["tb"], 3),
                "band": round(m["band"], 3),
                "size": m["size"],
                "grade": sc.grade(m),
            })
        if not items:
            QMessageBox.information(
                self, "没认出成组的图",
                "每一组里要有「不带后缀」的基色图（如 sand.png），\n"
                "_n / _s 用同名后缀（sand_n.png / sand_s.png）才会被归到同一组。")
            return
        items.sort(key=lambda it: -max(it["lr"], it["tb"]))
        self._items = items
        try:
            self._src_root = Path(os.path.commonpath([str(p.parent) for p in files]))
        except ValueError:
            self._src_root = files[0].parent
        self.edit_src.setText(str(self._src_root))
        if not self.edit_out.text().strip():
            self.edit_out.setText(str(default_out_for(self._src_root)))
        self._fill_table()
        self.table.blockSignals(True)
        for r in range(self.table.rowCount()):
            self.table.selectRow(r)
        self.table.blockSignals(False)
        self._preview_pix = None
        self._refresh_preview()
        bad = sum(1 for it in items if it["grade"] == "bad")
        warn = sum(1 for it in items if it["grade"] == "warn")
        self._set_metrics(scanned=len(items), todo=bad + warn,
                          worst=max((max(it["lr"], it["tb"]) for it in items), default=None), fixed=0)
        note = f"导入了 {len(items)} 组"
        if skipped:
            note += f"（跳过 {len(skipped)} 个没有基色的：{', '.join(skipped[:3])}）"
        self.lbl_state.setText(note)
        self.btn_run.setEnabled(True)
        self.btn_run_checked.setEnabled(True)

    # ------------------------------------------------------------ 拖拽
    def dragEnterEvent(self, event):  # noqa: N802 — Qt 命名
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):  # noqa: N802 — Qt 命名
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        dirs = [p for p in paths if Path(p).is_dir()]
        files = [p for p in paths if Path(p).is_file() and p.lower().endswith(".png")]
        if dirs:
            self.set_source(dirs[0])
            self.start_scan()
        elif files:
            self.import_files(files)
        event.acceptProposedAction()

    def _pick_out(self) -> None:
        start = self.edit_out.text().strip() or ""
        d = QFileDialog.getExistingDirectory(self, "选输出目录", start)
        if d:
            self.edit_out.setText(d)

    # ------------------------------------------------------------ 扫描
    def start_scan(self) -> None:
        src_text = self.edit_src.text().strip()
        if not src_text:
            QMessageBox.information(self, "先选源包", "点「浏览…」选一个 1024x 母包目录。")
            return
        root = self._resolve_src_root(Path(src_text))
        if not root.is_dir():
            QMessageBox.warning(self, "目录不存在", str(root))
            return
        self._src_root = root
        self.btn_scan.setEnabled(False)
        self.btn_run.setEnabled(False)
        self.btn_run_checked.setEnabled(False)
        self.lbl_state.setText("扫描中…")
        self.progress.setRange(0, 0)

        self._scan_thread = QThread(self)
        self._scan_worker = ScanWorker(root)
        self._scan_worker.moveToThread(self._scan_thread)
        self._scan_thread.started.connect(self._scan_worker.run)
        self._scan_worker.done.connect(self._on_scanned)
        self._scan_thread.start()

    @Slot(list)
    def _on_scanned(self, items: list) -> None:
        self._items = items or []
        self._fill_table()
        self.progress.setRange(0, 100)
        self.progress.setValue(100)
        self.btn_scan.setEnabled(True)
        self.btn_run.setEnabled(bool(self._items))
        self.btn_run_checked.setEnabled(bool(self._items))
        self.lbl_state.setText(f"扫描完成 · {len(self._items)} 张带基色")
        bad = sum(1 for it in self._items if it["grade"] == "bad")
        warn = sum(1 for it in self._items if it["grade"] == "warn")
        worst = max((max(it["lr"], it["tb"]) for it in self._items), default=None)
        self._set_metrics(scanned=len(self._items), todo=bad + warn, worst=worst, fixed=0)
        if self._scan_thread is not None:
            self._scan_thread.quit()
            self._scan_thread.deleteLater()
            self._scan_thread = None
        self._scan_worker = None
        # 不自动勾选：这一页的主用法是「自己挑一组看效果」，
        # 一上来把几百张全勾上反而挡路；要批量就用「勾选筛选结果」
        if self.table.rowCount():
            self.table.blockSignals(True)
            self.table.selectRow(0)
            self.table.blockSignals(False)
            self._refresh_preview()
            self.lbl_state.setText(f"扫描完成 · {len(self._items)} 张带基色")

    def _fill_table(self) -> None:
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        for it in self._items:
            r = self.table.rowCount()
            self.table.insertRow(r)
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            chk.setCheckState(Qt.Unchecked)
            size = it.get("size") or [0, 0]
            if size and size[0] < sc.HARD_MIN_SIDE:
                it["grade"] = "skip"
                chk.setFlags(Qt.ItemIsEnabled)
            self.table.setItem(r, 0, chk)
            self.table.setItem(r, 1, QTableWidgetItem(it["group"]))
            self.table.setItem(r, 2, QTableWidgetItem(f"{size[0]}×{size[1]}"))
            for c, key in ((3, "lr"), (4, "tb"), (5, "band")):
                cell = QTableWidgetItem(f"{it[key]:.3f}")
                if key in ("lr", "tb") and it[key] >= sc.SEAM_FIX:
                    cell.setForeground(QColor(GRADE_COLOR["bad" if it[key] >= sc.SEAM_VISIBLE else "warn"]))
                if key == "band" and it[key] < sc.BAND_SOFT:
                    cell.setForeground(QColor(GRADE_COLOR["warn"]))
                self.table.setItem(r, c, cell)
            st = QTableWidgetItem(GRADE_TEXT.get(it["grade"], it["grade"]))
            st.setForeground(QColor(GRADE_COLOR.get(it["grade"], "#888")))
            self.table.setItem(r, 6, st)
        self.table.blockSignals(False)
        # 重排后把筛选条件再套一遍，否则筛过的族会被新表格「刷回来」
        self._apply_filter(self.edit_filter.text())

    def _check_by_grade(self, grades: set) -> None:
        self.table.blockSignals(True)
        for r, it in enumerate(self._items):
            cell = self.table.item(r, 0)
            if cell is None or not (cell.flags() & Qt.ItemIsUserCheckable):
                continue
            cell.setCheckState(Qt.Checked if it["grade"] in grades else Qt.Unchecked)
        self.table.blockSignals(False)
        self._sync_todo()

    def _checked_items(self) -> list[dict]:
        out = []
        for r, it in enumerate(self._items):
            cell = self.table.item(r, 0)
            if cell is not None and cell.checkState() == Qt.Checked:
                out.append(it)
        return out

    def _sync_todo(self) -> None:
        n = len(self._checked_items())
        self.lbl_state.setText(f"已勾 {n} 张 / 共 {len(self._items)} 张")
        val = self.m_values["todo"]
        val.setText(str(n) if n else "—")
        val.setProperty("empty", not n)

    # ------------------------------------------------------------ 表格事件
    def _on_selection_changed(self) -> None:
        self._refresh_preview()

    def _on_item_changed(self, _item) -> None:
        self._sync_todo()

    def _apply_filter(self, text: str) -> None:
        """名字筛选：只隐藏行，不改勾选状态；勾选/预览仍只认当前可见行。"""
        key = (text or "").strip().lower()
        for r, it in enumerate(self._items):
            self.table.setRowHidden(r, bool(key) and key not in it["group"].lower())

    def _visible_rows(self) -> list[int]:
        return [r for r in range(self.table.rowCount()) if not self.table.isRowHidden(r)]

    def _check_visible(self) -> None:
        """把当前筛选结果整组勾上——「我挑一族来修」最常用的一步。"""
        self.table.blockSignals(True)
        for r in self._visible_rows():
            cell = self.table.item(r, 0)
            if cell is not None and (cell.flags() & Qt.ItemIsUserCheckable):
                cell.setCheckState(Qt.Checked)
        self.table.blockSignals(False)
        self._sync_todo()

    def _resolve_out_root(self) -> Path | None:
        if self._inplace():
            return None
        text = self.edit_out.text().strip()
        if text:
            return Path(text)
        if self._src_root is not None:
            return default_out_for(self._src_root)
        src = Path(self.edit_src.text().strip() or ".")
        return src.parent / "无缝修补"

    def _selected_items(self) -> list[dict]:
        rows = sorted({idx.row() for idx in self.table.selectionModel().selectedRows()})
        return [self._items[r] for r in rows if 0 <= r < len(self._items)]

    # ------------------------------------------------------------ 预览
    def _set_view(self, mode: str) -> None:
        self._view_mode = mode
        self.btn_pair.setChecked(mode == "pair")
        self.btn_before.setChecked(mode == "before")
        self.btn_after.setChecked(mode == "after")
        self._refresh_preview()

    def _queue_preview(self, *_args) -> None:
        """调带宽/开关时防抖重算：连点滑块只算最后一次。"""
        self._tune_timer.start()

    def _tile_of(self, arr: np.ndarray, px: int = 168) -> np.ndarray:
        h, w = arr.shape[:2]
        tile = np.concatenate([np.concatenate([arr, arr], 1)] * 2, 0)
        img = PILImage.fromarray(tile, "RGBA").resize((px, px), sc.LANCZOS if w >= px else sc.BOX)
        return np.asarray(img)

    def _refresh_preview(self) -> None:
        """把选中的一组贴图做成「修前 → 修后」拼版。

        修后那张是**内存里现场算的**：改带宽、开关就重算，不写任何文件。
        真正落盘由「应用选中组」负责。
        """
        items = self._selected_items()
        if not items:
            self.lbl_preview.setPixmap(QPixmap())
            self.lbl_preview.setText("Ctrl/Shift 选一组贴图，这里出「修前 → 修后」")
            self.lbl_preview_cap.setText("")
            return
        if len(items) > 4:
            items = items[:4]
        band = int(self.spin_band.value())
        opts = self.options()
        cells = []
        caps = []
        for it in items:
            path = Path(it["albedo"])
            try:
                before_full = sc.tile_preview(path, 512)
                after_arr = sc.preview_wrap(path, "base", band, opts["seed"], opts, max_side=512)
                after_full = self._tile_of(after_arr, 512)
                mb = sc.seam_metrics(before_full[..., :3])
                ma = sc.seam_metrics(after_full[..., :3])
            except Exception as exc:  # noqa: BLE001 — 单张坏图不毁整版预览
                caps.append(f"{it['group']}：预览失败（{exc}）")
                continue
            cells.append((self._tile_of(before_full), self._tile_of(after_full)))
            unsafe = max(mb["lr"], mb["tb"]) < sc.SEAM_FIX
            caps.append(f"{it['group']}　修前 {max(mb['lr'], mb['tb']):.2f} → "
                        f"修后 {max(ma['lr'], ma['tb']):.2f}"
                        + ("　（已达标，v5 只会引入新接缝）" if unsafe else ""))
        if not cells:
            self.lbl_preview.setText("预览失败")
            self.lbl_preview_cap.setText("；".join(caps))
            return
        sheet = self._compose(cells)
        pix = QPixmap.fromImage(_np_to_qimage(sheet))
        self._preview_pix = pix
        self.lbl_preview.setText("")
        self.lbl_preview.setPixmap(pix.scaled(
            self.lbl_preview.size() * 0.97, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        head = f"带宽 {band}px@1024（＝{max(sc.MIN_BAND, round(band * 512 / 1024))}px@512 预览）"
        if len(self._selected_items()) > 4:
            head += f"　只显示前 4 / 共 {len(self._selected_items())} 张"
        self.lbl_preview_cap.setText(head + "\n" + "\n".join(caps))

    def _compose(self, cells: list[tuple[np.ndarray, np.ndarray]]) -> np.ndarray:
        """按当前视图模式拼版：并排 / 只看修前 / 只看修后，两列一屏、按行扩展。"""
        mode = getattr(self, "_view_mode", "pair")
        px = 168
        gap = 6
        per_row = 2

        def row_img(pair):
            b, a = pair
            if mode == "before":
                return b
            if mode == "after":
                return a
            return np.concatenate([b, np.full((b.shape[0], gap, 4), 40, np.uint8), a], 1)

        rows = [row_img(c) for c in cells]
        w = max(r.shape[1] for r in rows)
        canvases = []
        for i in range(0, len(rows), per_row):
            chunk = rows[i:i + per_row]
            line = chunk[0]
            for r in chunk[1:]:
                line = np.concatenate([line, np.full((line.shape[0], gap * 2, 4), 40, np.uint8), r], 1)
            canvases.append(line)
        out = canvases[0]
        for c in canvases[1:]:
            out = np.concatenate([out, np.full((gap * 2, out.shape[1], 4), 40, np.uint8)], 0)
            pad = out.shape[1] - c.shape[1]
            if pad > 0:
                c = np.concatenate([c, np.full((c.shape[0], pad, 4), 40, np.uint8)], 1)
            out = np.concatenate([out, c], 0)
        return out

    def resizeEvent(self, event):  # noqa: N802 — Qt 命名
        super().resizeEvent(event)
        pix = getattr(self, "_preview_pix", None)
        if pix is not None and not pix.isNull():
            self.lbl_preview.setPixmap(pix.scaled(
                self.lbl_preview.size() * 0.97, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    # ------------------------------------------------------------ 修补
    def apply_selection(self) -> None:
        """把当前选中的一组写盘：这就是「我挑一组看完效果就落它」。"""
        items = self._selected_items()
        if not items:
            QMessageBox.information(self, "没选中", "先在表里 Ctrl/Shift 选一组贴图。")
            return
        self._start_fix_with(items)

    def start_fix(self) -> None:
        """按勾选框批量应用（配合「勾选筛选结果」用）。"""
        items = self._checked_items()
        if not items:
            QMessageBox.information(
                self, "没勾选",
                "先勾要修的贴图：右侧「勾选筛选结果」按名字筛选整组勾上，再点这里。")
            return
        self._start_fix_with(items)

    def _start_fix_with(self, items: list[dict]) -> None:
        src_text = self.edit_src.text().strip()
        if not src_text:
            return
        # 护栏：本来就达标的图，v5 只会引入新接缝（DP 割线自己就是一条新边界）。
        # 沙类这种程序化生成、天生周期的贴图最常撞上这条，先说清楚再让他决定。
        weak = [it for it in items if max(it["lr"], it["tb"]) < sc.SEAM_FIX]
        if weak and len(weak) == len(items):
            ans = QMessageBox.question(
                self, "这组本来就无缝",
                f"这 {len(items)} 张的缝比都在 {sc.SEAM_FIX} 以下（最差 "
                f"{max(max(it['lr'], it['tb']) for it in items):.2f}），"
                "本来就无缝合得上。\nv5 会在边界重接一条割线，对它们通常是**变差**，"
                "预览里的「修后」数字也会涨。\n\n仍要写盘？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if ans != QMessageBox.Yes:
                self.lbl_state.setText("已跳过：这组本来就无缝")
                return
        elif weak:
            ans = QMessageBox.question(
                self, f"其中 {len(weak)} 张已达标",
                f"选中的 {len(items)} 张里有 {len(weak)} 张缝比已低于 {sc.SEAM_FIX}，"
                "修它们大概率变差。\n要连它们一起写盘吗？（「否」= 只修没达标的）",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel, QMessageBox.No)
            if ans == QMessageBox.Cancel:
                return
            if ans == QMessageBox.No:
                items = [it for it in items if max(it["lr"], it["tb"]) >= sc.SEAM_FIX]
                if not items:
                    return
        self._src_root = self._resolve_src_root(Path(src_text))
        inplace = self._inplace()
        out = None
        if not inplace:
            out = self._resolve_out_root()
            if out is None:
                return
            try:
                out.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                QMessageBox.warning(self, "建不了输出目录", f"{out}\n{exc}")
                return
        else:
            ok = QMessageBox.question(
                self, "原地写回源包",
                "会把修好的图直接写回源包（每张先存一份 .bak_seam 备份）。\n"
                "派生包请勿走这条路——它们应该从母包重采样继承无缝性。\n\n继续？")
            if ok != QMessageBox.Yes:
                return

        opt = self.options()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.btn_run.setEnabled(False)
        self.btn_run_checked.setEnabled(False)
        self.btn_scan.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.lbl_state.setText("修补中…")

        self._thread = QThread(self)
        self._worker = FixWorker(items, opt["band"], opt["seed"], opt, out,
                                 self._src_root, inplace)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.progress.connect(self._on_progress)
        self._worker.done.connect(self._on_done)
        self._thread.start()

    def stop(self) -> None:
        if self._worker is not None:
            self._worker.stop()
            self.lbl_state.setText("正在中止…")

    @Slot(int, int, str)
    def _on_progress(self, index: int, total: int, key: str) -> None:
        if total:
            self.progress.setValue(min(100, round(index * 100 / total)))
        self.lbl_state.setText(f"修补中 {index}/{total} · {key}")

    @Slot(dict)
    def _on_done(self, info: dict) -> None:
        self._last_result = info
        self.progress.setValue(100)
        self.btn_run.setEnabled(True)
        self.btn_run_checked.setEnabled(True)
        self.btn_scan.setEnabled(True)
        self.btn_stop.setEnabled(False)
        if self._thread is not None:
            self._thread.quit()
            self._thread.deleteLater()
            self._thread = None
        self._worker = None

        fixed = sum(len(g.get("channels") or []) for g in info.get("done") or [])
        # 先把表里的数字刷新掉（_refresh 内部会重写状态文字），再落最终状态
        self._refresh_after_fix(info)
        if info.get("failed"):
            self.lbl_state.setText(f"完成但有失败 · 修了 {fixed} 个通道")
        else:
            self.lbl_state.setText(f"完成 · {len(info.get('done') or [])} 组 / {fixed} 个通道 · "
                                   f"{info.get('elapsed')}s")
        self._set_metrics(fixed=fixed)
        self.finished.emit(info)
        self._refresh_preview()

    @staticmethod
    def _measure_quick(path: Path) -> dict:
        """回读用：256 边长 BOX 降采样后量比值，跟扫描口径一致。"""
        try:
            with PILImage.open(path) as im:
                small = im.convert("RGB").resize((256, 256), sc.BOX)
            return sc.seam_metrics(np.asarray(small, dtype=np.uint8))
        except Exception:  # noqa: BLE001 — 量不出来不该让界面报错
            return {"lr": 0.0, "tb": 0.0, "band": 0.0}

    def _refresh_after_fix(self, info: dict) -> None:
        """修完把表里的数字刷新成真实结果：修过的组重新量一遍。"""
        keep = self.table.currentRow()
        out = None if info.get("inplace") else Path(info.get("out_root") or "")
        touched = {str(g.get("group")) for g in info.get("done") or []}
        for it in self._items:
            if it["group"] not in touched:
                continue
            base = Path(it["albedo"])
            target = base
            if out is not None and str(out) and self._src_root is not None:
                try:
                    target = out / base.relative_to(self._src_root)
                except ValueError:
                    target = out / base.name
            if not target.is_file():
                continue
            m = self._measure_quick(target)
            it["lr"], it["tb"], it["band"] = round(m["lr"], 3), round(m["tb"], 3), round(m["band"], 3)
            it["grade"] = sc.grade(m)
        self._fill_table()
        if 0 <= keep < self.table.rowCount():
            self.table.blockSignals(True)
            self.table.selectRow(keep)
            self.table.blockSignals(False)

    def _set_metrics(self, **kw) -> None:
        for key, value in kw.items():
            lbl = self.m_values.get(key)
            if lbl is None:
                continue
            if value is None:
                lbl.setText("—")
                lbl.setProperty("empty", True)
            else:
                text = f"{value:.3f}" if isinstance(value, float) else str(value)
                lbl.setText(text)
                lbl.setProperty("empty", False)
            lbl.style().unpolish(lbl)
            lbl.style().polish(lbl)

    def _open_out(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        out = self._resolve_out_root()
        if out is not None and out.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(out)))
        elif self._src_root is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._src_root)))

    def write_report(self) -> tuple[Path, Path] | None:
        if not self._last_result:
            return None
        out = self._resolve_out_root()
        if out is None:
            out = (self._src_root or Path(".")) / "_无缝报告"
        return sc.write_report(self._last_result, out, self._items)

    # ------------------------------------------------------------ 收尾
    def is_busy(self) -> bool:
        for th in (self._thread, self._scan_thread):
            try:
                if th is not None and th.isRunning():
                    return True
            except RuntimeError:  # 底层对象已销毁
                continue
        return False

    def can_close(self) -> bool:
        """关窗口前问一句：正在修/正在扫就先确认，别手滑掐掉跑了一半的活。"""
        if not self.is_busy():
            return True
        ans = QMessageBox.question(
            self, "还在跑",
            "无缝修补（或扫描）还没跑完。\n\n现在关窗口会中止本轮：已写完的图保留，"
            "报告不会落盘。\n\n仍要关闭？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        return ans == QMessageBox.Yes

    def shutdown(self) -> None:
        """停线程并等它退，避免解释器退出阶段崩。"""
        for worker in (self._worker, self._scan_worker):
            try:
                if worker is not None and hasattr(worker, "stop"):
                    worker.stop()
            except RuntimeError:
                pass
        for th in (self._thread, self._scan_thread):
            try:
                if th is not None and th.isRunning():
                    th.quit()
                    th.wait(4000)
            except RuntimeError:
                pass
        self._thread = None
        self._scan_thread = None
