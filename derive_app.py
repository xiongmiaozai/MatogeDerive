# -*- coding: utf-8 -*-
"""MatogeDerive · 多分辨率转化（PySide6 桌面版，Windows / macOS 通用）。

界面只做三件事：选源与输出、发任务、呈结果。所有转换逻辑在
sync_pack_resolution.sync()，本文件不复制任何重采样规则。
"""

from __future__ import annotations

import gc
import hashlib
import json
import math
import os
import shutil
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from html import escape
from pathlib import Path

from PySide6.QtCore import (
    QEvent,
    QObject,
    QPointF,
    QRectF,
    QSettings,
    QSize,
    Qt,
    QThread,
    QTimer,
    QUrl,
    Signal,
    Slot,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QImage,
    QImageReader,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractSlider,
    QAbstractSpinBox,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QCompleter,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QListWidget,
    QListWidgetItem,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from paths import ROOT  # noqa: E402 — 包化后的根锚点

HERE = ROOT
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import core.sync_pack_resolution as spr  # noqa: E402
import store.texture_i18n as ti  # noqa: E402
import store.project_store as pstore  # noqa: E402
import store.settings_store as sset  # noqa: E402
import ui.theme as uitheme  # noqa: E402
import ui.backdrop as bgfx  # noqa: E402
import store.account_store as accstore  # noqa: E402
import store.account_api as accapi  # noqa: E402
import store.diagnostics as diag  # noqa: E402
import core.pack_compat as packc  # noqa: E402
import core.pack_import as packi  # noqa: E402
import core.pack_export as packo  # noqa: E402
from ui.zip_import_dialog import ZipImportDialog  # noqa: E402
import core.version_catalog as vcat  # noqa: E402
from ui.migrate_dialog import MigratePanel  # noqa: E402

from ui.bedrock_panel import BedrockPanel  # noqa: E402

DEFAULT_SOURCE = Path(
    r"D:\mc\光影开发\03_材质工作区\发布\1.20.1\Matoge_Hibiki 1024x Pre-alpha（Dev）1.2"
)
LOG_DIR = HERE / "logs"
# 发布根：诊断包里只看它的浅层结构（版本目录 → 包目录），用来发现层级错放
PUBLISH_ROOT = HERE.parent.parent / "03_材质工作区" / "发布"
KEEP_RULES_FILE = HERE / "keep_rules.json"
THUMB_CACHE_DIR = HERE / "thumb_cache"
CHANNELS = (("基色", ""), ("法线 _n", "_n"), ("光滑 _s", "_s"))
PREVIEW_MAX = QSize(330, 300)

# 样式表由 theme.py 生成：深浅两套同一个模板，换色只换令牌
STYLE_SHEET = uitheme.qss("light")
DARK_STYLE_SHEET = uitheme.qss("dark")

# 日志级别配色随主题走：浅色主题用深色字，深色主题用亮色字
LOG_COLORS = {
    "light": {"info": "#2b2b2b", "ok": "#17835a", "warn": "#a86800", "error": "#c0392b"},
    "dark": {"info": "#d7dde5", "ok": "#4ade80", "warn": "#fbbf24", "error": "#f87171"},
}


def put_path(edit: QLineEdit, text: str) -> None:
    """把长路径塞进单行框：光标回到开头，否则框里只看得见尾巴。"""
    edit.setText(text)
    edit.setCursorPosition(0)


def dir_usage(path: Path) -> tuple[int, int]:
    """(文件数, 字节数)。设置面板显示缓存/日志占用用，几千个小文件约 20–60ms。"""
    count = 0
    total = 0
    if not path.is_dir():
        return 0, 0
    for entry in path.rglob("*"):
        try:
            if entry.is_file():
                count += 1
                total += entry.stat().st_size
        except OSError:
            continue
    return count, total


def human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024:
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


# ---------------------------------------------------------------- workers
class DetectWorker(QObject):
    """识别源分辨率 + 文件清单（几千张图要 1–2 秒，不能卡 UI）。"""

    done = Signal(int, int, list)
    failed = Signal(str)

    def __init__(self, pack: Path, keep_rules=None) -> None:
        super().__init__()
        self.pack = pack
        self.keep_rules = list(keep_rules or [])

    @Slot()
    def run(self) -> None:
        try:
            resolution = spr.detect_source_resolution(self.pack, keep_rules=self.keep_rules)
            rels = []
            count = 0
            for rel, _path in spr.iter_pack_files(self.pack):
                count += 1
                if rel.suffix.lower() == ".png":
                    rels.append(str(rel).replace("\\", "/"))
            self.done.emit(resolution, count, sorted(rels))
        except Exception:  # noqa: BLE001
            self.failed.emit(traceback.format_exc())


class CompatScanWorker(QObject):
    """后台扫本机已装 MC 版本，给「包适配哪些版本」做判定（扫盘 0.5–1 秒）。"""

    done = Signal(list)

    @Slot()
    def run(self) -> None:
        try:
            self.done.emit(vcat.cached_scan())
        except Exception:  # noqa: BLE001 — 扫不到就当没有版本，不影响主流程
            self.done.emit([])


class SyncWorker(QObject):
    """在独立线程里跑派生，进度与日志通过信号回到 UI 线程。"""

    progress = Signal(int, int, str, int)
    log = Signal(str, str)
    finished = Signal(dict)
    failed = Signal(str)

    def __init__(self, params: dict) -> None:
        super().__init__()
        self.params = params

    @Slot()
    def run(self) -> None:
        try:
            params = dict(self.params)
            params["progress"] = lambda index, total, rel, new: self.progress.emit(index, total, rel, new)
            params["log"] = lambda message, level="info": self.log.emit(message, level)
            stats = spr.sync(**params)
            self.finished.emit(stats)
        except SystemExit as exc:
            self.failed.emit(str(exc))
        except Exception:  # noqa: BLE001
            self.failed.emit(traceback.format_exc())


class ZipPackWorker(QObject):
    """在后台把派生好的目录打成 zip（几千个文件，不能在 UI 线程里压）。"""

    progress = Signal(int, int, str)
    done = Signal(dict)

    def __init__(self, pack_dir: Path, zip_path: Path, level: int = 1) -> None:
        super().__init__()
        self.pack_dir = Path(pack_dir)
        self.zip_path = Path(zip_path)
        self.level = level

    @Slot()
    def run(self) -> None:
        try:
            self.done.emit(
                packo.export_zip(
                    self.pack_dir,
                    self.zip_path,
                    level=self.level,
                    on_progress=lambda i, t, rel: self.progress.emit(i, t, rel),
                )
            )
        except Exception:  # noqa: BLE001 — 线程里出错也要回报，别静默死掉
            self.done.emit(
                {
                    "ok": False,
                    "path": self.zip_path,
                    "files": 0,
                    "bytes": 0,
                    "seconds": 0.0,
                    "error": traceback.format_exc(limit=3),
                    "cancelled": False,
                }
            )


# ---------------------------------------------------------------- widgets
class SearchBox(QWidget):
    """中英检索：空格分词按 AND 命中「中文名 + 英文全路径」。

    对比页 / 看板 / 选贴图对话框共用这一份实现，改口径只改这里。
    """

    changed = Signal(str)

    def __init__(self, placeholder: str, parent=None) -> None:
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.edit_search = QLineEdit()
        self.edit_search.setPlaceholderText(placeholder)
        self.edit_search.setClearButtonEnabled(True)
        self.lbl_info = QLabel("—")
        self.lbl_info.setObjectName("hintLabel")
        self.lbl_info.setMinimumWidth(118)
        row.addWidget(self.edit_search, 1)
        row.addWidget(self.lbl_info)
        self.edit_search.textChanged.connect(self.changed.emit)

    def text(self) -> str:
        return self.edit_search.text().strip()

    def terms(self) -> list[str]:
        return [t for t in self.text().lower().split() if t]

    def accepts(self, rel: str) -> bool:
        terms = self.terms()
        if not terms:
            return True
        haystack = ti.search_text(rel).lower()
        return all(term in haystack for term in terms)

    def set_info(self, text: str) -> None:
        self.lbl_info.setText(text)

    def clear(self) -> None:
        self.edit_search.clear()


class CollapsibleBox(QWidget):
    """可折叠分组：低频配置默认收起，把高度让给常用项。"""

    def __init__(self, title: str, expanded: bool = False, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)

        self.btn_toggle = QToolButton()
        self.btn_toggle.setText(f"  {title}")
        self.btn_toggle.setCheckable(True)
        self.btn_toggle.setChecked(expanded)
        self.btn_toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.btn_toggle.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
        self.btn_toggle.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.btn_toggle.setObjectName("sectionToggle")
        layout.addWidget(self.btn_toggle)

        self.content = QWidget()
        self.content_layout = QVBoxLayout(self.content)
        self.content_layout.setContentsMargins(10, 2, 0, 2)
        self.content_layout.setSpacing(6)
        self.content.setVisible(expanded)
        layout.addWidget(self.content)

        self.btn_toggle.toggled.connect(self._on_toggled)

    def _on_toggled(self, checked: bool) -> None:
        self.content.setVisible(checked)
        self.btn_toggle.setArrowType(Qt.DownArrow if checked else Qt.RightArrow)

    def set_expanded(self, value: bool) -> None:
        self.btn_toggle.setChecked(value)


def metric_card(title: str) -> tuple[QFrame, QLabel]:
    """指标卡：小标题在上、大数字在下、左对齐（表格类界面里数字左对齐更好扫）。"""
    card = QFrame()
    card.setObjectName("metricCard")
    card.setFrameShape(QFrame.NoFrame)
    card.setMinimumHeight(86)
    card.setMinimumWidth(0)
    card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    column = QVBoxLayout(card)
    column.setContentsMargins(14, 12, 14, 12)
    column.setSpacing(2)
    caption = QLabel(title)
    caption.setObjectName("metricTitle")
    caption.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    value = QLabel("—")
    value.setObjectName("metricValue")
    value.setProperty("empty", "true")   # 没跑过时显示成浅色小字，不让长横线抢眼
    value.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    column.addWidget(caption)
    column.addWidget(value)
    column.addStretch(1)
    return card, value


# ---------------------------------------------------------------- dialogs
CHANNEL_SUFFIXES = ("_n.png", "_s.png", "_m.png")


def channel_family(rel: str) -> str:
    """贴图基名：`block/stone_s.png` → `block/stone`。"""
    base = rel[:-4] if rel.endswith(".png") else rel
    for suffix in ("_n", "_s", "_m"):
        if base.endswith(suffix):
            return base[: -len(suffix)]
    return base


class PickTextureDialog(QDialog):
    """选不缩放的贴图：带中英搜索、勾选跨搜索保留。

    默认只列基色贴图（`_n` / `_s` / `_m` 不单列），勾中一张时会由调用方带上
    同族通道——法线/光滑贴图和基色分辨率不一致会让 PBR 对不上位。
    """

    def __init__(self, parent, rels: list[str]) -> None:
        super().__init__(parent)
        self.setWindowTitle("选择不缩放的贴图（支持中英搜索）")
        self.resize(680, 600)
        self.all_rels = [r for r in rels if not r.endswith(CHANNEL_SUFFIXES)]
        self.checked: set[str] = set()
        self._loading = False

        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        self.search_box = SearchBox("中英皆可：石头 / stone / 附魔台 / 橡木木板顶部")
        self.edit_search = self.search_box.edit_search
        self.lbl_info = self.search_box.lbl_info
        layout.addWidget(self.search_box)

        self.list = QListWidget()
        self.list.setUniformItemSizes(True)
        layout.addWidget(self.list, 1)

        tool_row = QHBoxLayout()
        self.btn_check_all = QPushButton("勾选全部结果")
        self.btn_uncheck_all = QPushButton("取消勾选结果")
        self.btn_clear_checked = QPushButton("清空已勾选")
        for btn in (self.btn_check_all, self.btn_uncheck_all, self.btn_clear_checked):
            tool_row.addWidget(btn)
        tool_row.addStretch(1)
        self.lbl_checked = QLabel("已勾选 0 张")
        self.lbl_checked.setObjectName("okLabel")
        tool_row.addWidget(self.lbl_checked)
        layout.addLayout(tool_row)

        hint = QLabel("勾选基色贴图会自动带上同族 `_n` / `_s` / `_m`，保持 PBR 通道分辨率一致。")
        hint.setObjectName("mutedLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("加入不缩放")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.edit_search.textChanged.connect(lambda _t: self.filter_list())
        self.list.itemChanged.connect(self.on_item_changed)
        self.btn_check_all.clicked.connect(lambda: self.bulk_check(True))
        self.btn_uncheck_all.clicked.connect(lambda: self.bulk_check(False))
        self.btn_clear_checked.clicked.connect(self.clear_checked)

        self.filter_list()

    def matching(self) -> list[str]:
        return [rel for rel in self.all_rels if self.search_box.accepts(rel)]

    def filter_list(self) -> None:
        matches = self.matching()
        self._loading = True
        self.list.clear()
        for rel in matches:
            label = ti.display_label(rel) or rel.rsplit("/", 1)[-1]
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, rel)
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if rel in self.checked else Qt.Unchecked)
            self.list.addItem(item)
        self._loading = False
        self.search_box.set_info(f"匹配 {len(matches)} / {len(self.all_rels)} 张")
        self.update_checked_label()

    def on_item_changed(self, item: QListWidgetItem) -> None:
        if self._loading:
            return
        rel = item.data(Qt.UserRole)
        if not isinstance(rel, str):
            return
        if item.checkState() == Qt.Checked:
            self.checked.add(rel)
        else:
            self.checked.discard(rel)
        self.update_checked_label()

    def bulk_check(self, state: bool) -> None:
        self._loading = True
        for row in range(self.list.count()):
            item = self.list.item(row)
            rel = item.data(Qt.UserRole)
            item.setCheckState(Qt.Checked if state else Qt.Unchecked)
            if isinstance(rel, str):
                if state:
                    self.checked.add(rel)
                else:
                    self.checked.discard(rel)
        self._loading = False
        self.update_checked_label()

    def clear_checked(self) -> None:
        self.checked.clear()
        self.filter_list()

    def update_checked_label(self) -> None:
        self.lbl_checked.setText(f"已勾选 {len(self.checked)} 张")

    def selected_rels(self) -> list[str]:
        return sorted(self.checked)


# ---------------------------------------------------------------- gallery
THUMB_SIZE = 88
CATEGORY_LABELS = {
    "block": "方块",
    "item": "物品",
    "entity": "实体",
    "gui": "界面",
    "mob_effect": "状态效果",
    "particle": "粒子",
    "environment": "环境",
    "painting": "画作",
    "font": "字体",
    "colormap": "色图",
    "other": "其他",
}
CATEGORY_ORDER = tuple(CATEGORY_LABELS)


def texture_category(rel: str) -> str:
    marker = "textures/"
    index = rel.find(marker)
    if index < 0:
        return "other"
    rest = rel[index + len(marker) :]
    if "/" not in rest:
        return "other"
    category = rest.split("/", 1)[0]
    return category if category in CATEGORY_LABELS else "other"


def render_thumb(path: Path, size: int = THUMB_SIZE) -> QImage | None:
    """读缩略图，带磁盘缓存。

    PNG 没法局部解码，1024 原图每次都要整张解出来再缩——928 张约 10 秒。缓存按
    「文件名 + mtime_ns + 尺寸」做键，源图不变就一直命中，切分类/换搜索秒回；
    母包贴图改了 mtime 变了，自动重新生成。
    """
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        return None
    key = hashlib.sha1(f"{path.as_posix()}|{stamp}|{size}".encode("utf-8")).hexdigest()[:20]
    cache = THUMB_CACHE_DIR / f"{size}_{key}.png"
    if cache.exists():
        cached = QImage(str(cache))
        if not cached.isNull():
            return cached

    reader = QImageReader(str(path))
    frame = reader.size()
    if frame.isValid():
        reader.setScaledSize(frame.scaled(size, size, Qt.KeepAspectRatio))
    image = reader.read()
    if image.isNull():
        return None
    try:
        THUMB_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        image.save(str(cache), "PNG")
    except Exception:  # noqa: BLE001 — 缓存写不进去不影响显示
        pass
    return image


class ThumbnailLoader(QObject):
    """后台并行做缩略图。切分类/换搜索时用 generation 丢弃过期结果。"""

    loaded = Signal(int, str, QImage)

    def __init__(self, parent=None, workers: int = 12) -> None:
        super().__init__(parent)
        self.pool = ThreadPoolExecutor(max_workers=workers)
        self.generation = 0
        self._closed = False

    def bump(self) -> int:
        self.generation += 1
        return self.generation

    def start(self, generation: int, jobs: list[tuple[str, Path]]) -> None:
        if self._closed:
            return
        for rel, path in jobs:
            try:
                self.pool.submit(self._work, generation, rel, path)
            except RuntimeError:  # 池已 shutdown（关窗口时排队中的定时器还会走到这）
                self._closed = True
                return

    def _work(self, generation: int, rel: str, path: Path) -> None:
        if generation != self.generation:
            return
        try:
            image = render_thumb(path)
        except Exception:  # noqa: BLE001 — 单张坏图不该影响看板
            return
        if image is not None and generation == self.generation:
            self.loaded.emit(generation, rel, image)

    def shutdown(self) -> None:
        # 先让排队/在跑的任务因 generation 不符直接放弃，再等线程退出：
        # 直接退出进程时 Qt 对象已销毁，子线程还在 emit 会崩（0xC0000409）。
        self.generation += 1
        self._closed = True
        self.pool.shutdown(wait=True, cancel_futures=True)


class GalleryPanel(QWidget):
    """看板：按贴图类型分组的缩略图墙，双击跳到单张对比。"""

    activated = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.source: Path | None = None
        self.all_rels: list[str] = []
        self.items: dict[str, QListWidgetItem] = {}
        self.filtered: list[str] = []
        self.requested: set[str] = set()
        self._generation = 0
        self.loader = ThumbnailLoader(self)
        self.loader.loaded.connect(self.on_thumb)
        self._category_counts: dict[str, int] = {}
        self._last_activated = ""
        self._last_at = 0.0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 6, 0, 0)
        layout.setSpacing(6)

        top = QHBoxLayout()
        top.addWidget(QLabel("类型"))
        self.combo_category = QComboBox()
        self.combo_category.setMinimumWidth(150)
        top.addWidget(self.combo_category)
        top.addSpacing(8)
        top.addWidget(QLabel("搜索"))
        self.search_box = SearchBox("中英皆可：石头 / stone / 橡木木板")
        self.edit_search = self.search_box.edit_search
        top.addWidget(self.search_box, 1)
        self.lbl_count = QLabel("—")
        self.lbl_count.setObjectName("hintLabel")
        self.lbl_count.setMinimumWidth(100)
        top.addWidget(self.lbl_count)
        self.btn_load_all = QPushButton("全部加载")
        self.btn_load_all.setFixedWidth(80)
        self.btn_load_all.setToolTip("把当前分类剩下的缩略图一次排进队列")
        top.addWidget(self.btn_load_all)
        layout.addLayout(top)

        self.gallery = QListWidget()
        self.gallery.setObjectName("gallery")
        self.gallery.setViewMode(QListWidget.IconMode)
        self.gallery.setIconSize(QSize(THUMB_SIZE, THUMB_SIZE))
        self.gallery.setGridSize(QSize(THUMB_SIZE + 24, THUMB_SIZE + 40))
        self.gallery.setResizeMode(QListWidget.Adjust)
        self.gallery.setMovement(QListWidget.Static)
        self.gallery.setUniformItemSizes(True)
        self.gallery.setWordWrap(True)
        self.gallery.setTextElideMode(Qt.ElideMiddle)
        self.gallery.setSpacing(2)
        # 用 QStackedWidget 切换空状态：直接对 tab 页面 setVisible(True) 会让
        # QTabWidget 把整页强行切过去（detect 完成时跳到看图板就是这个原因）。
        self.lbl_empty = QLabel("没有匹配的贴图\n换个中英文关键词，或把「类型」切到全部")
        self.lbl_empty.setObjectName("emptyState")
        self.lbl_empty.setAlignment(Qt.AlignCenter)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.gallery)
        self.stack.addWidget(self.lbl_empty)
        layout.addWidget(self.stack, 1)
        self.stack.setCurrentIndex(0)

        self.lbl_hint = QLabel(
            "缩略图取源包原图，只给看得见的格子解码（滚到哪加载到哪），再次打开走本地缓存。"
            "单击任意缩略图立即跳到「单张对比」，看这张的源与派生产物。"
        )
        self.lbl_hint.setObjectName("mutedLabel")
        self.lbl_hint.setWordWrap(True)
        layout.addWidget(self.lbl_hint)

        self.combo_category.currentIndexChanged.connect(lambda _i: self.refresh())
        self.edit_search.textChanged.connect(lambda _t: self.refresh())
        # 单击就跳对比：看板是用来"点着看"的，双击反而多一步。
        # 同时接 pressed 和 clicked：缩略图异步填充时布局偶发抖动，release 那次
        # 可能被判成"移出了 item"，只接 clicked 会偶发点了没反应。
        self.gallery.itemClicked.connect(self.on_activated)
        self.gallery.itemPressed.connect(self.on_activated)
        # 只给看得见的格子取缩略图：928 张方块若一次全解，冷启动要十几秒。
        self.gallery.verticalScrollBar().valueChanged.connect(self.schedule_visible)
        self.gallery.verticalScrollBar().rangeChanged.connect(lambda _a, _b: self.schedule_visible())
        self._visible_timer = QTimer(self)
        self._visible_timer.setSingleShot(True)
        self._visible_timer.setInterval(120)
        self._visible_timer.timeout.connect(self.ensure_visible)
        self.btn_load_all.clicked.connect(self.load_all_thumbs)

    def schedule_visible(self) -> None:
        self._visible_timer.start()

    # -------------------------------------------------------- data
    def set_pack(self, source: Path | None, rels: list[str]) -> None:
        self.source = source
        self.all_rels = [rel for rel in rels if not rel.endswith(CHANNEL_SUFFIXES)]
        counts: dict[str, int] = {}
        for rel in self.all_rels:
            cat = texture_category(rel)
            counts[cat] = counts.get(cat, 0) + 1
        self._category_counts = counts

        previous = self.combo_category.currentData()
        self.combo_category.blockSignals(True)
        self.combo_category.clear()
        self.combo_category.addItem(f"全部（{len(self.all_rels)}）", "all")
        for cat in CATEGORY_ORDER:
            if counts.get(cat):
                self.combo_category.addItem(f"{CATEGORY_LABELS[cat]}（{counts[cat]}）", cat)
        self.combo_category.blockSignals(False)

        target = previous if previous in counts or previous == "all" else None
        if target is None:
            target = "block" if counts.get("block") else "all"
        index = self.combo_category.findData(target)
        self.combo_category.setCurrentIndex(max(0, index))
        self.refresh()

    def matching(self) -> list[str]:
        category = self.combo_category.currentData()
        out = []
        for rel in self.all_rels:
            if category not in (None, "all") and texture_category(rel) != category:
                continue
            if not self.search_box.accepts(rel):
                continue
            out.append(rel)
        return out

    def refresh(self) -> None:
        matches = self.matching()
        self._generation = self.loader.bump()
        self.gallery.clear()
        self.items.clear()
        self.requested.clear()
        self.filtered = matches
        for rel in matches:
            label = ti.zh_label(rel) or rel.rsplit(".", 1)[0].rsplit("/", 1)[-1]
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, rel)
            item.setToolTip(rel)
            item.setTextAlignment(Qt.AlignHCenter | Qt.AlignTop)
            # 显式给尺寸：IconMode 下 delegate 算出的可点区域只有文字那一窄条，
            # 点缩略图本体命中不了 item（看起来像"点了没反应"）。
            item.setSizeHint(QSize(THUMB_SIZE + 16, THUMB_SIZE + 34))
            self.gallery.addItem(item)
            self.items[rel] = item
        self.lbl_count.setText(f"{len(matches)} 张")
        # 搜索框右边的信息位默认是「—」，这里给它一个有意义的口径：
        # 命中数 / 当前分类总数，搜索时能看出筛掉了多少
        self.search_box.set_info(f"{len(matches)} / {len(self.all_rels)}")
        self.stack.setCurrentIndex(0 if matches else 1)
        # 等布局算出格子位置再取首屏缩略图
        QTimer.singleShot(0, self.ensure_visible)

    def ensure_visible(self) -> None:
        if not self.source or not self.filtered:
            return
        # 按 grid 几何算首末行：indexAt(topLeft()) 在滚动到半行/格子间隙时会返回
        # 无效 index，于是整屏都不取缩略图（表现为一大片空白格子）。
        viewport = self.gallery.viewport().rect()
        grid = self.gallery.gridSize()
        row_h = max(1, grid.height())
        cols = max(1, viewport.width() // max(1, grid.width()))
        scroll = self.gallery.verticalScrollBar().value()
        top_row = scroll // row_h
        bottom_row = (scroll + viewport.height()) // row_h
        start = max(0, (top_row - 1) * cols)
        end = min(len(self.filtered) - 1, (bottom_row + 2) * cols + cols - 1)
        jobs = []
        for index in range(start, end + 1):
            rel = self.filtered[index]
            if rel in self.requested:
                continue
            self.requested.add(rel)
            jobs.append((rel, self.source / rel))
        if jobs:
            self.loader.start(self._generation, jobs)

    def load_all_thumbs(self) -> None:
        """把当前分类剩下的缩略图全部排队（切分类前或用户显式要求时用）。"""
        if not self.source:
            return
        jobs = [(rel, self.source / rel) for rel in self.filtered if rel not in self.requested]
        self.requested.update(rel for rel, _p in jobs)
        if jobs:
            self.loader.start(self._generation, jobs)

    @Slot(int, str, QImage)
    def on_thumb(self, generation: int, rel: str, image: QImage) -> None:
        if generation != self.loader.generation:
            return
        item = self.items.get(rel)
        if item is None:
            return
        item.setIcon(QIcon(QPixmap.fromImage(image)))

    @Slot(QListWidgetItem)
    def on_activated(self, item: QListWidgetItem) -> None:
        rel = item.data(Qt.UserRole)
        if not isinstance(rel, str) or not rel:
            return
        # pressed 与 clicked 都会走到这，同一张 350ms 内只跳一次
        now = time.monotonic()
        if rel == self._last_activated and now - self._last_at < 0.35:
            return
        self._last_activated, self._last_at = rel, now
        self.activated.emit(rel)

    def focus_rel(self, rel: str) -> bool:
        """进看板时把「单张对比正在看的那张」选中并滚到视口中间。

        不用 `scrollToItem`：切 tab 的同一轮里 viewport 尺寸还没定，它算出的滚动
        位置会偏几百行。这里按 gridSize 自己算行号与像素偏移，滚完再补一次取图。
        """
        item = self.items.get(rel)
        if item is None:
            return False
        index = self.gallery.row(item)
        if index < 0:
            return False
        grid = self.gallery.gridSize()
        viewport = self.gallery.viewport()
        cols = max(1, viewport.width() // max(1, grid.width()))
        row = index // cols
        viewport_h = max(1, viewport.height())
        bar = self.gallery.verticalScrollBar()
        bar.setValue(max(0, row * grid.height() - viewport_h // 2))
        self.gallery.setCurrentItem(item)
        self.schedule_visible()
        return True


# ---------------------------------------------------------------- main window
COVER_SIZE = 124
COVER_CANDIDATES = (
    "pack.png",
    "assets/minecraft/textures/block/stone.png",
    "assets/minecraft/textures/block/dirt.png",
)


def project_cover(source: Path) -> Path | None:
    """项目卡片封面：优先资源包自带的 pack.png，其次 stone，再退第一张方块贴图。"""
    for rel in COVER_CANDIDATES:
        candidate = source / rel
        if candidate.is_file():
            return candidate
    block_dir = source / "assets/minecraft/textures/block"
    if block_dir.is_dir():
        for png in sorted(block_dir.glob("*.png"))[:1]:
            return png
    return None


START_LABELS = (("hub", "停在项目列表"), ("last", "直接打开上次的项目"))
AFTER_LABELS = (("none", "什么都不做"), ("open", "打开输出目录"))


# ---------------------------------------------------------------- 项目卡片自绘
CARD_W = 276            # 卡片本体宽
CARD_H = 240            # 卡片本体高（10 + 148 + 文字三行 + 底留白）
CARD_GAP = 12           # 卡片之间的缝（item 比卡片大一圈）
CARD_PAD = 10           # 卡片内边距
CARD_COVER_H = 148      # 封面区高度（256x148 ≈ 16:9）
# 卡片圆角必须与 theme.RADIUS["radiusCard"] 同一档。以前卡面用 14、描边用 12，
# 边框半径比卡面小 2px，四角的描边会切进卡面里（2026-12-25 统一）。
CARD_RADIUS = 14


class ProjectCardDelegate(QStyledItemDelegate):
    """项目列表的卡片：封面拉满 + 名称左对齐 + 副信息 + 右上角状态点。

    为什么自绘：QListWidget 在 IconMode 下只会画"居中图标 + 居中多行文本"，
    封面永远只有 124px 一小块、名字折两行、卡片高度还随文字变。要走卡片
    版式只能自己画。颜色全部取自 theme 令牌，切主题时由 apply_theme 重建
    一份 delegate，画的时候不判断主题。
    """

    def __init__(self, theme_name: str = "light", parent=None, accent: str = "blue",
                 scheme: str = "cool", radius: str = "normal") -> None:
        super().__init__(parent)
        self.c_radius = CARD_RADIUS
        self.set_theme(theme_name, accent, scheme, radius)

    def set_theme(self, theme_name: str, accent: str = "blue",
                  scheme: str = "cool", radius: str = "normal") -> None:
        """卡片是自绘的，拿的是令牌快照——换配色方案/圆角档也要换一份，
        否则 QSS 控制的底变了、卡片还是旧色，一眼就能看出不是一套。"""
        t = uitheme.tokens(theme_name, accent, scheme=scheme, radius=radius)
        self.c_surface = QColor(t["surface"])
        self.c_sunken = QColor(t["surfaceSunken"])
        self.c_line = QColor(t["line2"])
        self.c_accent = QColor(t["accent"])
        self.c_soft = QColor(t["accentSoft"])
        self.c_text = QColor(t["text"])
        self.c_muted = QColor(t["muted"])
        self.c_ok = QColor(t["ok"])
        self.c_faint = QColor(t["faint"])
        # 圆角跟着设置走：卡片档位与 QSS 里的 $radiusCard 同源
        self.c_radius = int(t["radiusCard"].rstrip("px") or CARD_RADIUS)

    def sizeHint(self, option, index) -> QSize:  # noqa: ARG002
        return QSize(CARD_W + CARD_GAP, CARD_H + CARD_GAP)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        rect = option.rect.adjusted(6, 6, -6, -6)
        hovered = bool(option.state & QStyle.State_MouseOver)
        selected = bool(option.state & QStyle.State_Selected)

        # 柔和投影：三层递减的细描边，叠出「卡片浮在画布上」的感觉
        # （QSS 没有 box-shadow，delegate 里只能自己撸）
        for i, alpha in enumerate((9, 6, 3)):
            halo = QColor(18, 44, 74, alpha)
            pen = QPen(halo)
            pen.setWidthF(6)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(
                rect.adjusted(-i * 3, -i * 3 + 2, i * 3, i * 3 + 3), self.c_radius + 1, self.c_radius + 1)

        card = QPainterPath()
        card.addRoundedRect(rect, self.c_radius, self.c_radius)
        # 磨砂玻璃：卡片底色留一点透明度，让画布颗粒透过来（QSS 无 backdrop-filter，
        # 只能靠「半透明卡面 + 底层噪点」拼出来）
        surface = QColor(self.c_surface)
        if surface.alpha() == 255:
            surface.setAlpha(234)
        painter.fillPath(card, surface)
        # 上边缘一条渐隐的 1px 高光，玻璃片的那种「棱」
        highlight = QLinearGradient(rect.left(), 0, rect.right(), 0)
        highlight.setColorAt(0.0, QColor(255, 255, 255, 0))
        highlight.setColorAt(0.38, QColor(255, 255, 255, 120))
        highlight.setColorAt(0.62, QColor(255, 255, 255, 120))
        highlight.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setPen(QPen(highlight, 1.0))
        painter.setBrush(Qt.NoBrush)
        painter.drawLine(QPointF(rect.left() + 15, rect.top() + 0.7),
                         QPointF(rect.right() - 15, rect.top() + 0.7))
        if hovered or selected:
            painter.fillPath(card, self.c_soft if selected else QColor(self.c_soft.red(), self.c_soft.green(), self.c_soft.blue(), 90))

        # 封面：按 16:9 居中裁切，圆角 8
        cover_rect = QRectF(rect.left() + CARD_PAD, rect.top() + CARD_PAD,
                            rect.width() - CARD_PAD * 2, CARD_COVER_H)
        cover_path = QPainterPath()
        cover_path.addRoundedRect(cover_rect, 10, 10)
        painter.fillPath(cover_path, self.c_sunken)
        icon = index.data(Qt.DecorationRole)
        if isinstance(icon, QIcon) and not icon.isNull():
            # 按方形请求再居中裁 16:9：QIcon 按给定尺寸缩放，直接要 252x148 会压扁
            side = int(max(cover_rect.width(), cover_rect.height())) * 2
            pm = icon.pixmap(QSize(side, side))
            if not pm.isNull():
                scaled = pm.scaled(
                    int(cover_rect.width()), int(cover_rect.height()),
                    Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation,
                )
                sx = max(0, (scaled.width() - int(cover_rect.width())) // 2)
                sy = max(0, (scaled.height() - int(cover_rect.height())) // 2)
                painter.save()
                painter.setClipPath(cover_path)
                painter.drawPixmap(
                    int(cover_rect.left()), int(cover_rect.top()),
                    scaled.copy(sx, sy, int(cover_rect.width()), int(cover_rect.height())),
                )
                painter.restore()

        # 右上角状态点：有派生记录=ok，没派生过=faint
        status = str(index.data(Qt.UserRole + 1) or "idle")
        dot = self.c_ok if status == "done" else self.c_faint
        painter.setPen(Qt.NoPen)
        painter.setBrush(dot)
        painter.drawEllipse(QPointF(rect.right() - 18, rect.top() + 18), 4.0, 4.0)

        # 名称 + 副信息 + 支持版本
        lines = str(index.data(Qt.DisplayRole) or "").split("\n")
        name = lines[0] if lines else ""
        second = lines[1] if len(lines) > 1 else ""
        third = lines[2] if len(lines) > 2 else ""
        text_left = rect.left() + CARD_PAD + 2
        text_w = rect.width() - CARD_PAD * 2 - 4

        name_font = QFont(option.font)
        name_font.setPixelSize(13)
        name_font.setBold(True)
        painter.setFont(name_font)
        painter.setPen(self.c_text)
        name_y = cover_rect.bottom() + 24
        painter.drawText(
            QRectF(text_left, name_y - 14, text_w, 20),
            Qt.AlignLeft | Qt.AlignVCenter,
            QFontMetrics(name_font).elidedText(name, Qt.ElideRight, text_w),
        )

        sub_font = QFont(option.font)
        sub_font.setPixelSize(12)
        sub_font.setBold(False)
        painter.setFont(sub_font)
        painter.setPen(self.c_muted)
        painter.drawText(
            QRectF(text_left, name_y + 6, text_w, 18),
            Qt.AlignLeft | Qt.AlignVCenter,
            QFontMetrics(sub_font).elidedText(second, Qt.ElideRight, text_w),
        )

        # 第三行：资源包支持的游戏版本（读不到就不占位）
        if third:
            tag_font = QFont(option.font)
            tag_font.setPixelSize(11)
            tag_font.setBold(False)
            painter.setFont(tag_font)
            painter.setPen(self.c_faint)
            painter.drawText(
                QRectF(text_left, name_y + 24, text_w, 16),
                Qt.AlignLeft | Qt.AlignVCenter,
                QFontMetrics(tag_font).elidedText(third, Qt.ElideRight, text_w),
            )

        # 边框最后画，压在封面边上
        pen = QPen(self.c_accent if (hovered or selected) else self.c_line)
        pen.setWidthF(1.6 if (hovered or selected) else 1.0)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(rect, self.c_radius, self.c_radius)
        painter.restore()



def _pack_side_label(out_dir: str) -> str:
    """从输出目录名里捞「256x」这种尺寸标记（卡片摘要用）。"""
    import re
    from pathlib import Path as _Path

    # 只看最后一级目录名：整条路径上搜会撞上上级目录里的随机串（曾把
    # ...\smoke32_pack_x56x\...\JavaPack [Bedrock] 256x 认成 56x）
    name = _Path(str(out_dir or "")).name
    found = re.search(r"(\d{2,4})x", name)
    return f"{found.group(1)}x" if found else ""


class SettingsDialog(QDialog):
    """低频、跨项目的全局设置。

    只收跟具体包无关的东西：外观、启动行为、派生完成后动作、日志自动保存、
    线程/快路径、缓存与日志清理、新项目默认模板。每个包自己的源/输出/目标/
    不缩放规则仍在项目页；强制重建与 prune 也不在这里（那是每次的临时意图）。
    """

    def __init__(self, parent, app_settings: sset.SettingsStore) -> None:
        super().__init__(parent)
        self.win = parent
        self.store = app_settings
        self.setWindowTitle("设置")
        self.setModal(True)
        self.resize(660, 560)
        self.setStyleSheet(parent.styleSheet())
        self._build()
        self._fill()

    # ------------------------------------------------------------ build
    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 10)
        outer.setSpacing(10)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_appearance(), "外观")
        self.tabs.addTab(self._build_general(), "通用")
        self.tabs.addTab(self._build_paths(), "保存位置")
        self.tabs.addTab(self._build_perf(), "性能与磁盘")
        self.tabs.addTab(self._build_template(), "新项目默认")
        outer.addWidget(self.tabs, 1)

        row = QHBoxLayout()
        self.btn_reset = QPushButton("恢复默认")
        self.btn_cancel = QPushButton("取消")
        self.btn_ok = QPushButton("保存")
        self.btn_ok.setObjectName("primaryButton")
        self.btn_ok.setMinimumWidth(88)
        row.addWidget(self.btn_reset)
        row.addStretch(1)
        row.addWidget(self.btn_cancel)
        row.addWidget(self.btn_ok)
        outer.addLayout(row)

        self.btn_reset.clicked.connect(self._fill_defaults)
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_ok.clicked.connect(self._save)

    def _build_appearance(self) -> QWidget:
        """外观页：主题、强调色、窗口背景。三项都是点了立刻见效。"""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        theme_box = QGroupBox("主题")
        theme_layout = QVBoxLayout(theme_box)
        theme_layout.setSpacing(8)
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(9)
        self.combo_theme = QComboBox()
        self.combo_theme.addItem("跟随系统", "auto")
        self.combo_theme.addItem("浅色", "light")
        self.combo_theme.addItem("深色", "dark")
        self.combo_theme.setToolTip(
            "跟随系统：Windows 的「应用模式」、macOS 的「外观」换成深色时自动跟。"
        )
        form.addRow("深浅", self.combo_theme)

        # 强调色：12 套预设排成两行，点一下立刻预览（保存才落盘）；末尾一颗自定义
        swatch_row = QWidget()
        swatch_grid = QGridLayout(swatch_row)
        swatch_grid.setContentsMargins(0, 0, 0, 0)
        swatch_grid.setHorizontalSpacing(8)
        swatch_grid.setVerticalSpacing(8)
        self._accent_pick = str(getattr(self.win, "_accent", "blue"))
        self.accent_buttons: dict[str, QPushButton] = {}
        for index, key in enumerate(uitheme.ACCENT_ORDER):
            btn = QPushButton()
            btn.setObjectName("swatch")
            btn.setCursor(Qt.PointingHandCursor)
            btn.setToolTip(f"强调色：{uitheme.ACCENTS[key]['label']}")
            btn.setCheckable(True)
            btn.clicked.connect(lambda _=False, k=key: self._pick_accent(k))
            swatch_grid.addWidget(btn, index // 6, index % 6)
            self.accent_buttons[key] = btn
        self.btn_custom_accent = QPushButton("自定义…")
        self.btn_custom_accent.setObjectName("segButton")
        self.btn_custom_accent.setCursor(Qt.PointingHandCursor)
        self.btn_custom_accent.setToolTip("打开取色器，挑任意颜色（#rrggbb）")
        self.btn_custom_accent.clicked.connect(self._pick_custom_accent)
        swatch_grid.addWidget(self.btn_custom_accent, 2, 0, 1, 3)
        swatch_grid.setColumnStretch(6, 1)
        form.addRow("强调色", swatch_row)

        # 配色方案：只换界面灰阶（底/卡/边框/文字），顶栏品牌蓝与强调色都不动。
        # 想做真正的「换皮」时再加整套方案，这里先给三种气质：冷灰蓝 / 纯中性 / 暖米。
        self.combo_scheme = QComboBox()
        for key in uitheme.SCHEME_ORDER:
            self.combo_scheme.addItem(uitheme.SCHEMES[key]["label"], key)
        self.combo_scheme.setToolTip(
            "界面底色与文字的中性色：冷灰（偏蓝）、中性灰（纯灰）、暖米（偏黄）。\n"
            "顶栏品牌蓝与强调色不跟着变，避免整套配色互相打架。")
        self._select_data(self.combo_scheme, str(getattr(self.win, "_scheme", "cool")))
        self.combo_scheme.currentIndexChanged.connect(self._preview_scheme)
        form.addRow("配色方案", self.combo_scheme)

        # 圆角 / 字号 / 密度：三档横排，点了立刻见效（跟强调色一样，保存才落盘到 QSettings）
        self.radius_buttons = self._scale_row(
            form, "圆角", uitheme.RADIUS_ORDER, uitheme.RADIUS_LABELS,
            str(getattr(self.win, "_radius_scale", "normal")), self._preview_radius,
            "小：卡片 10px，界面更利落；大：卡片 18px，更圆润。")
        self.font_buttons = self._scale_row(
            form, "字号", uitheme.FONT_ORDER, uitheme.FONT_LABELS,
            str(getattr(self.win, "_font_scale", "normal")), self._preview_font,
            "整窗字号一起缩放，控件高度跟着变，不会把字顶出框。")
        self.density_buttons = self._scale_row(
            form, "密度", uitheme.DENSITY_ORDER, uitheme.DENSITY_LABELS,
            str(getattr(self.win, "_density", "normal")), self._preview_density,
            "只改内边距与最小高：紧凑能把一屏塞下更多行，宽松更透气。")

        self._refresh_swatches()
        theme_layout.addLayout(form)
        self.combo_theme.currentIndexChanged.connect(self._preview_theme)
        layout.addWidget(theme_box)

        bg_box = QGroupBox("窗口背景")
        bg_layout = QVBoxLayout(bg_box)
        bg_layout.setSpacing(8)
        bg_form = QFormLayout()
        bg_form.setContentsMargins(0, 0, 0, 0)
        bg_form.setSpacing(9)
        self.combo_backdrop = QComboBox()
        for mode in bgfx.available_modes():
            self.combo_backdrop.addItem(bgfx.LABELS[mode], mode)
        self.combo_backdrop.setToolTip(
            "系统磨砂用 Windows 11 的 DWM 材质（Mica）；不支持的系统会自动退成半透明。"
        )
        bg_form.addRow("效果", self.combo_backdrop)

        slider_row = QWidget()
        slider_layout = QHBoxLayout(slider_row)
        slider_layout.setContentsMargins(0, 0, 0, 0)
        slider_layout.setSpacing(8)
        self.slider_opacity = QSlider(Qt.Horizontal)
        self.slider_opacity.setRange(70, 100)
        self.slider_opacity.setSingleStep(1)
        self.slider_opacity.setValue(int(getattr(self.win, "_opacity", 92)))
        self.lbl_opacity = QLabel(
            f"{self.slider_opacity.value()}%"
            + ("（实色）" if self.slider_opacity.value() >= 100 else ""))
        self.lbl_opacity.setMinimumWidth(66)
        slider_layout.addWidget(self.slider_opacity, 1)
        slider_layout.addWidget(self.lbl_opacity)
        bg_form.addRow("不透明度", slider_row)

        # 背景图：主窗自己按 cover 画，遮罩压暗保证字看得清
        image_row = QWidget()
        image_layout = QHBoxLayout(image_row)
        image_layout.setContentsMargins(0, 0, 0, 0)
        image_layout.setSpacing(8)
        self.btn_bg_pick = QPushButton("选择图片…")
        self.btn_bg_clear = QPushButton("清除")
        self.btn_bg_clear.setObjectName("ghostButton")
        image_layout.addWidget(self.btn_bg_pick)
        image_layout.addWidget(self.btn_bg_clear)
        image_layout.addStretch(1)
        bg_form.addRow("背景图", image_row)

        self.lbl_bg_image = QLabel(self._bg_image_caption())
        self.lbl_bg_image.setObjectName("hintLabel")
        self.lbl_bg_image.setWordWrap(True)
        bg_form.addRow("", self.lbl_bg_image)

        dim_row = QWidget()
        dim_layout = QHBoxLayout(dim_row)
        dim_layout.setContentsMargins(0, 0, 0, 0)
        dim_layout.setSpacing(8)
        self.slider_bg_dim = QSlider(Qt.Horizontal)
        self.slider_bg_dim.setRange(0, 90)
        self.slider_bg_dim.setSingleStep(1)
        self.slider_bg_dim.setValue(int(getattr(self.win, "_bg_dim", 45)))
        self.lbl_bg_dim = QLabel(f"{self.slider_bg_dim.value()}%")
        self.lbl_bg_dim.setMinimumWidth(42)
        dim_layout.addWidget(self.slider_bg_dim, 1)
        dim_layout.addWidget(self.lbl_bg_dim)
        bg_form.addRow("压暗", dim_row)
        bg_layout.addLayout(bg_form)

        bg_hint = QLabel(
            "半透明：整窗按滑块比例变淡（文字也会跟着淡一点），Windows 与 macOS 都可用。"
            "滑块拉到 100% 等于实色，想看透明效果要往下调。\n"
            "系统磨砂：Win11 的 DWM 材质，目前只作用于标题栏——带系统边框的窗口做不了整窗磨砂，"
            "所以标为实验；想要整窗透明感请用半透明档。\n"
            "背景图：铺满窗口（居中裁切，不变形），卡片仍是实色，压暗越高正文越清楚。"
        )
        bg_hint.setObjectName("hintLabel")
        bg_hint.setWordWrap(True)
        bg_layout.addWidget(bg_hint)
        self.combo_backdrop.currentIndexChanged.connect(self._preview_backdrop)
        self.slider_opacity.valueChanged.connect(self._preview_backdrop)
        self.slider_bg_dim.valueChanged.connect(self._preview_bg_dim)
        self.btn_bg_pick.clicked.connect(self._pick_bg_image)
        self.btn_bg_clear.clicked.connect(self._clear_bg_image)
        layout.addWidget(bg_box)

        hint = QLabel("外观三项都立刻生效；其它设置点「保存」后从下一次动作开始生效。")
        hint.setObjectName("hintLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addStretch(1)
        return page

    def _preview_theme(self, *_args) -> None:
        """外观页的主题下拉：不必等保存，选完就能看到效果。"""
        self.win.set_theme(str(self.combo_theme.currentData()))
        self.setStyleSheet(self.win.styleSheet())
        self._refresh_swatches()

    def _scale_row(self, form, label: str, order, labels: dict, current: str,
                   on_pick, tip: str = ""):
        """三档横排的分段按钮（小 / 标准 / 大）。选中态用 checked 表达，
        跟「强调色」那排色点互不干扰：一个管形状尺寸，一个管颜色。"""
        holder = QWidget()
        lay = QHBoxLayout(holder)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        group = QButtonGroup(self)
        group.setExclusive(True)
        buttons = {}
        for key in order:
            btn = QPushButton(str(labels.get(key, key)))
            btn.setObjectName("segButton")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setMinimumWidth(48)
            btn.setChecked(key == current)
            btn.clicked.connect(lambda _checked=False, k=key: on_pick(k))
            group.addButton(btn)
            lay.addWidget(btn)
            buttons[key] = btn
        lay.addStretch(1)
        if tip:
            holder.setToolTip(tip)
        form.addRow(label, holder)
        return buttons

    def _sync_scale_buttons(self) -> None:
        """点完一档后把 check 状态按实际生效值刷一遍（点已选中的那颗不会取消选中）。"""
        pairs = (
            (getattr(self, "radius_buttons", {}), "_radius_scale", "normal"),
            (getattr(self, "font_buttons", {}), "_font_scale", "normal"),
            (getattr(self, "density_buttons", {}), "_density", "normal"),
        )
        for buttons, attr, default in pairs:
            current = str(getattr(self.win, attr, default))
            for key, btn in buttons.items():
                btn.setChecked(key == current)

    def _preview_scheme(self, *_args) -> None:
        self.win.set_scheme(str(self.combo_scheme.currentData()))
        self.setStyleSheet(self.win.styleSheet())
        self._refresh_swatches()

    def _preview_radius(self, key: str) -> None:
        self.win.set_radius_scale(key)
        self.setStyleSheet(self.win.styleSheet())
        self._sync_scale_buttons()

    def _preview_font(self, key: str) -> None:
        self.win.set_font_scale(key)
        self.setStyleSheet(self.win.styleSheet())
        self._sync_scale_buttons()

    def _preview_density(self, key: str) -> None:
        self.win.set_density(key)
        self.setStyleSheet(self.win.styleSheet())
        self._sync_scale_buttons()

    def _preview_backdrop(self, *_args) -> None:
        mode = str(self.combo_backdrop.currentData() or bgfx.MODE_SOLID)
        value = self.slider_opacity.value()
        # 100% 就是完全不透明：选了「半透明」看着却一点没变，用户会以为坏了
        self.lbl_opacity.setText(f"{value}%" + ("（实色）" if value >= 100 else ""))
        self.slider_opacity.setEnabled(mode != bgfx.MODE_SOLID)
        self.win.set_backdrop(mode, value)
        self.setStyleSheet(self.win.styleSheet())

    def _bg_image_caption(self) -> str:
        """背景图那行的状态文字：没图说没图，有图给文件名。"""
        path = str(getattr(self.win, "_bg_image", "") or "")
        if not path:
            return "未设置。选一张图后它铺满窗口，卡片仍是实色。"
        name = Path(path).name
        usable = getattr(self.win, "_bg_pix", None) is not None
        return f"当前：{name}" + ("" if usable else "（读不出来，已按无背景处理）")

    def _refresh_bg_caption(self) -> None:
        if getattr(self, "lbl_bg_image", None) is not None:
            self.lbl_bg_image.setText(self._bg_image_caption())

    def _pick_bg_image(self) -> None:
        start = str(getattr(self.win, "_bg_image", "") or "")
        path, _ = QFileDialog.getOpenFileName(
            self, "选择背景图", start,
            "图片 (*.png *.jpg *.jpeg *.webp *.bmp)")
        if not path:
            return
        self.win.set_bg_image(path)
        self.setStyleSheet(self.win.styleSheet())
        self._refresh_bg_caption()

    def _clear_bg_image(self) -> None:
        self.win.set_bg_image("")
        self.setStyleSheet(self.win.styleSheet())
        self._refresh_bg_caption()

    def _preview_bg_dim(self, value: int) -> None:
        self.lbl_bg_dim.setText(f"{value}%")
        self.win.set_bg_dim(value)

    def _pick_custom_accent(self) -> None:
        """取色器挑任意颜色，存 #rrggbb 进 accent。"""
        current = uitheme.accent_base(str(getattr(self.win, "_theme", "light")),
                                      self._accent_pick)
        picked = QColorDialog.getColor(QColor(current), self, "选择强调色")
        if not picked.isValid():
            return
        self._accent_pick = picked.name()          # #rrggbb
        self._refresh_swatches()
        self.win.set_accent(self._accent_pick)
        self.setStyleSheet(self.win.styleSheet())

    def _build_general(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        form = QFormLayout()
        form.setSpacing(9)

        self.combo_start = QComboBox()
        for key, label in START_LABELS:
            self.combo_start.addItem(label, key)
        form.addRow("启动时", self.combo_start)

        self.combo_after = QComboBox()
        for key, label in AFTER_LABELS:
            self.combo_after.addItem(label, key)
        form.addRow("派生完成后", self.combo_after)

        self.chk_autosave = QCheckBox("每次派生自动存一份日志到 logs/")
        form.addRow("日志", self.chk_autosave)

        self.chk_pack_zip = QCheckBox("派生完成后自动打包成 zip（每个输出目录一个）")
        self.chk_pack_zip.setToolTip(
            "zip 里最顶层就是 assets/ 与 pack.mcmeta，可以直接丢进游戏的 resourcepacks。\n"
            "单档时落在输出目录旁边（<包名>.zip）；多档则每档各一个。"
        )
        form.addRow("打包", self.chk_pack_zip)

        # 账号服务地址：软件账号向哪个站点申请授权（站点开放接口后填这里）
        self.edit_account_base = QLineEdit()
        self.edit_account_base.setPlaceholderText(accapi.DEFAULT_BASE)
        self.edit_account_base.setToolTip(
            "软件账号向这个地址申请授权（设备码 / 登录）。留空用默认站点；"
            "站点还没开通账号接口时，软件保持游客态，本地功能不受影响。")
        form.addRow("账号服务", self.edit_account_base)
        layout.addLayout(form)

        hint = QLabel("外观在「外观」页，点选即生效；其余项点「保存」后从下一次动作开始生效。")
        hint.setObjectName("hintLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addStretch(1)
        return page

    def _build_paths(self) -> QWidget:
        """保存位置页：项目文件夹根 + 尺寸/版本转化的默认输出。

        默认保存地址留空 = 跟随软件目录（<软件目录>\\项目），软件整个文件夹解压到哪都成立；
        填了绝对路径就按填的走。尺寸/版本转化两项留空 = 落在项目文件夹的子目录。
        """
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        box = QGroupBox("默认保存位置（对所有项目生效）")
        box_layout = QVBoxLayout(box)
        box_layout.setSpacing(6)

        auto_root = sset.app_default_project_root()
        self.edit_path_root = self._path_row(
            box_layout,
            "默认保存地址",
            f"新项目的「项目文件夹」放在这里：<这里>\\<项目名>。留空 = 跟随软件目录（{auto_root}）",
            placeholder=f"留空 = 跟随软件目录：{auto_root}",
        )
        self.edit_path_derive = self._path_row(
            box_layout, "默认尺寸转化地址", "留空 = 有项目文件夹就用 <项目文件夹>\\尺寸转化"
        )
        self.edit_path_migrate = self._path_row(
            box_layout, "默认版本转化地址", "留空 = 有项目文件夹就用 <项目文件夹>\\版本转化"
        )
        self.edit_path_bedrock = self._path_row(
            box_layout, "默认基岩转换地址",
            "留空 = 有项目文件夹就用 <项目文件夹>\\基岩转化（每个包一个子目录）"
        )
        layout.addWidget(box)

        # 装游戏里那个目录和数据输出不是一回事，单独一组，免得和上面四个「默认地址」混着找
        install_box = QGroupBox("基岩版接管（装到游戏）")
        install_layout = QVBoxLayout(install_box)
        install_layout.setSpacing(6)
        self.edit_path_bedrock_install = self._path_row(
            install_layout, "基岩开发包目录",
            "「装到基岩」按钮的落点：基岩版 development_resource_packs 目录。"
            "留空 = 自动找 Windows 基岩版；找不到时按钮会弹目录选择并记住",
            placeholder="留空 = 自动找 Windows 基岩版 development_resource_packs",
        )
        self.edit_path_bedrock_publish = self._path_row(
            install_layout, "基岩包发布落点",
            "「发布」按钮把产物 + .mcpack 归档到这里（按格式版本分子目录，如 bedrock\\1.21.30）。"
            f"留空 = {sset.app_default_bedrock_publish()}",
            placeholder="留空 = 跟随开发盘：…\\03_材质工作区\\发布\\bedrock\\<格式版本>",
        )
        layout.addWidget(install_box)

        hint = QLabel(
            "默认保存地址：新项目的「项目文件夹」放在 <这里>\\<项目名>；ZIP 导入落在 <这里>\\<zip 名>。"
            f"留空 = 跟随软件目录（{sset.app_default_project_root()}），"
            "把整个软件文件夹解压到别的盘或别人机器上，它自动认自己那层目录，不用重设。\n"
            "尺寸/版本转化留空 = 落在项目文件夹的「尺寸转化」「版本转化」子目录。\n"
            "优先级：界面手填 > 这里的默认地址 > 项目文件夹下的子目录 > 旧规则"
            "（尺寸转化放源包同级、版本转化放发布目录）。\n"
            "基岩转换留空 = 落在项目文件夹的「基岩转化」子目录（每个包一个子目录）。\n"
            "「基岩开发包目录」是装游戏用的，和上面的输出地址无关，单列一组。\n"
            "输出目录不会提前创建，跑的那一刻才建。"
        )
        hint.setObjectName("hintLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addStretch(1)
        return page

    def _path_row(self, parent_layout, title: str, hint: str, placeholder: str = "留空 = 沿用自动规则") -> QLineEdit:
        row = QHBoxLayout()
        row.setSpacing(8)
        label = QLabel(title)
        label.setMinimumWidth(112)
        edit = QLineEdit()
        edit.setPlaceholderText(placeholder)
        edit.setToolTip(hint)
        edit.setMinimumHeight(28)
        btn = QPushButton("浏览…")
        btn.setFixedWidth(64)
        btn_clear = QPushButton("清空")
        btn_clear.setFixedWidth(56)
        btn.clicked.connect(lambda _=False, e=edit: self._pick_dir_into(e))
        btn_clear.clicked.connect(lambda _=False, e=edit: e.setText(""))
        row.addWidget(label)
        row.addWidget(edit, 1)
        row.addWidget(btn)
        row.addWidget(btn_clear)
        parent_layout.addLayout(row)
        return edit

    def _pick_dir_into(self, edit: QLineEdit) -> None:
        start = edit.text().strip() or str(Path.home())
        path = QFileDialog.getExistingDirectory(self, "选择目录", start)
        if path:
            put_path(edit, path)

    def _build_perf(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        engine = QGroupBox("引擎（对所有项目生效）")
        engine_layout = QVBoxLayout(engine)
        engine_layout.setSpacing(6)
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        self.spin_workers = QSpinBox()
        self.spin_workers.setRange(0, 32)
        self.spin_workers.setSpecialValueText("自动（CPU 核数，上限 8）")
        self.spin_workers.setFixedWidth(220)
        form.addRow("线程数", self.spin_workers)
        engine_layout.addLayout(form)
        self.chk_fast = QCheckBox("快路径：大小 + 修改时间未变则跳过哈希")
        engine_layout.addWidget(self.chk_fast)
        fast_hint = QLabel("关掉快路径会重读整个母包算哈希（1024 母包多花 5–20 秒），只在怀疑漏检时用。")
        fast_hint.setObjectName("hintLabel")
        fast_hint.setWordWrap(True)
        engine_layout.addWidget(fast_hint)
        layout.addWidget(engine)

        cache_box = QGroupBox("缩略图缓存")
        cache_layout = QHBoxLayout(cache_box)
        cache_layout.setSpacing(8)
        self.lbl_cache = QLabel("—")
        self.lbl_cache.setMinimumWidth(140)
        self.btn_clear_cache = QPushButton("清理缓存")
        self.btn_clear_cache.setFixedWidth(96)
        cache_layout.addWidget(self.lbl_cache, 1)
        cache_layout.addWidget(self.btn_clear_cache)
        cache_hint = QLabel("缩略图按「文件名 + mtime」做键，删掉只是下次浏览重新生成，不影响派生。")
        cache_hint.setObjectName("hintLabel")
        cache_hint.setWordWrap(True)
        cache_wrap = QVBoxLayout()
        cache_wrap.setSpacing(4)
        cache_wrap.addWidget(cache_box)
        cache_wrap.addWidget(cache_hint)
        layout.addLayout(cache_wrap)

        log_box = QGroupBox("日志")
        log_layout = QVBoxLayout(log_box)
        log_layout.setSpacing(6)
        log_row = QHBoxLayout()
        log_row.setSpacing(8)
        self.lbl_logs = QLabel("—")
        self.lbl_logs.setMinimumWidth(140)
        self.spin_log_keep = QSpinBox()
        self.spin_log_keep.setRange(0, 5000)
        self.spin_log_keep.setSpecialValueText("不清理")
        self.spin_log_keep.setSuffix(" 份")
        self.spin_log_keep.setFixedWidth(110)
        self.btn_prune_logs = QPushButton("清理旧日志")
        self.btn_prune_logs.setFixedWidth(96)
        self.btn_open_logs = QPushButton("打开目录")
        self.btn_open_logs.setFixedWidth(80)
        log_row.addWidget(self.lbl_logs, 1)
        log_row.addWidget(QLabel("保留最近"))
        log_row.addWidget(self.spin_log_keep)
        log_row.addWidget(self.btn_prune_logs)
        log_row.addWidget(self.btn_open_logs)
        log_layout.addLayout(log_row)
        log_hint = QLabel("「清理旧日志」按上面保留份数删除更早的 txt；派生日志只增不减，记得偶尔清。")
        log_hint.setObjectName("hintLabel")
        log_hint.setWordWrap(True)
        log_layout.addWidget(log_hint)

        diag_row = QHBoxLayout()
        diag_row.setSpacing(8)
        self.btn_diagnose = QPushButton("导出诊断包")
        self.btn_diagnose.setFixedWidth(112)
        self.btn_diagnose.setToolTip("环境 + 当前项目 + 最近日志 + 发布目录结构，出问题把它发给助手就能定位")
        self.btn_open_crash = QPushButton("打开崩溃日志")
        self.btn_open_crash.setFixedWidth(112)
        self.btn_open_crash.setToolTip("logs\\crash_*.log：程序报错时自动写下，含完整堆栈和当时的界面状态")
        diag_row.addWidget(self.btn_diagnose)
        diag_row.addWidget(self.btn_open_crash)
        diag_row.addStretch(1)
        log_layout.addLayout(diag_row)
        layout.addWidget(log_box)

        layout.addStretch(1)
        self.btn_clear_cache.clicked.connect(self._clear_cache)
        self.btn_prune_logs.clicked.connect(self._prune_logs)
        self.btn_diagnose.clicked.connect(self._forward_diagnose)
        self.btn_open_crash.clicked.connect(self._forward_crash)
        self.btn_open_logs.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(LOG_DIR)))
        )
        return page

    def _forward_diagnose(self) -> None:
        """诊断要读主窗口的界面状态，所以转给它做（本对话框只管按钮在哪儿）。"""
        main = self.parent()
        if hasattr(main, "export_diagnose"):
            main.export_diagnose()

    def _forward_crash(self) -> None:
        main = self.parent()
        if hasattr(main, "open_crash_log"):
            main.open_crash_log()

    def _build_template(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        form = QFormLayout()
        form.setSpacing(8)
        self.spin_tpl_target = QSpinBox()
        self.spin_tpl_target.setRange(16, 8192)
        self.spin_tpl_target.setSingleStep(32)
        self.spin_tpl_target.setSuffix(" px")
        self.spin_tpl_target.setFixedWidth(120)
        form.addRow("默认目标", self.spin_tpl_target)

        self.edit_tpl_brand = QLineEdit()
        self.edit_tpl_version = QLineEdit()
        self.edit_tpl_range = QLineEdit()
        form.addRow("品牌", self.edit_tpl_brand)
        form.addRow("版本", self.edit_tpl_version)
        form.addRow("支持范围", self.edit_tpl_range)

        fmt_row = QHBoxLayout()
        fmt_row.setSpacing(6)
        self.spin_tpl_pack_format = QSpinBox()
        self.spin_tpl_min = QSpinBox()
        self.spin_tpl_max = QSpinBox()
        for spin in (self.spin_tpl_pack_format, self.spin_tpl_min, self.spin_tpl_max):
            spin.setRange(1, 999)
            spin.setFixedWidth(88)
        for label, widget in (
            ("legacy", self.spin_tpl_pack_format),
            ("min", self.spin_tpl_min),
            ("max", self.spin_tpl_max),
        ):
            fmt_row.addWidget(QLabel(label))
            fmt_row.addWidget(widget)
        fmt_row.addStretch(1)
        fmt_wrap = QWidget()
        fmt_wrap.setLayout(fmt_row)
        form.addRow("格式", fmt_wrap)
        layout.addLayout(form)

        layout.addWidget(QLabel("默认不缩放规则（一行一条，新项目自动带上）"))
        self.edit_tpl_keep = QPlainTextEdit()
        self.edit_tpl_keep.setPlaceholderText("entity/enchanting_table_book\nassets/minecraft/mcpatcher/sky/")
        self.edit_tpl_keep.setFixedHeight(104)
        layout.addWidget(self.edit_tpl_keep)

        hint = QLabel(
            "只影响「＋ 添加包…」新建的项目。已有项目保持原配置不变；"
            "加包后仍可在项目页逐项改。"
        )
        hint.setObjectName("hintLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addStretch(1)
        return page

    # ------------------------------------------------------------ fill
    @staticmethod
    def _select_data(combo: QComboBox, value: str) -> None:
        index = combo.findData(value)
        combo.setCurrentIndex(index if index >= 0 else 0)

    def _fill(self) -> None:
        data = self.store.data
        self._select_data(self.combo_theme, str(getattr(self.win, "_theme_pref", "auto")))
        self.combo_backdrop.blockSignals(True)
        self._select_data(self.combo_backdrop, str(getattr(self.win, "_backdrop", bgfx.MODE_SOLID)))
        self.slider_opacity.setValue(int(getattr(self.win, "_opacity", 92)))
        self.lbl_opacity.setText(f"{self.slider_opacity.value()}%")
        self.slider_opacity.setEnabled(
            str(self.combo_backdrop.currentData()) != bgfx.MODE_SOLID)
        self.combo_backdrop.blockSignals(False)
        self.slider_bg_dim.blockSignals(True)
        self.slider_bg_dim.setValue(int(getattr(self.win, "_bg_dim", 45)))
        self.lbl_bg_dim.setText(f"{self.slider_bg_dim.value()}%")
        self.slider_bg_dim.blockSignals(False)
        self._refresh_bg_caption()
        self._select_data(self.combo_start, str(data.get("start_behavior")))
        self._select_data(self.combo_after, str(data.get("after_run")))
        self.chk_autosave.setChecked(bool(data.get("autosave_log", True)))
        self.chk_pack_zip.setChecked(bool(data.get("pack_zip", False)))
        self.edit_path_root.setText(str(data.get("default_project_root") or ""))
        self.edit_path_derive.setText(str(data.get("default_derive_out") or ""))
        self.edit_path_migrate.setText(str(data.get("default_migrate_out") or ""))
        self.edit_path_bedrock.setText(str(data.get("default_bedrock") or ""))
        self.edit_path_bedrock_install.setText(str(data.get("default_bedrock_install") or ""))
        self.edit_path_bedrock_publish.setText(str(data.get("default_bedrock_publish") or ""))
        self.edit_account_base.setText(str(getattr(self.win, "_account_base", "") or ""))
        self.spin_workers.setValue(int(data.get("workers") or 0))
        self.chk_fast.setChecked(bool(data.get("fast", True)))
        self.spin_log_keep.setValue(int(data.get("log_keep") or 0))
        tpl = self.store.template()
        self.spin_tpl_target.setValue(int(tpl.get("target") or 256))
        self.edit_tpl_brand.setText(str(tpl.get("brand") or ""))
        self.edit_tpl_version.setText(str(tpl.get("version") or ""))
        self.edit_tpl_range.setText(str(tpl.get("range") or ""))
        self.spin_tpl_pack_format.setValue(int(tpl.get("pack_format") or 15))
        self.spin_tpl_min.setValue(int(tpl.get("min_format") or 65))
        self.spin_tpl_max.setValue(int(tpl.get("max_format") or 97))
        self.edit_tpl_keep.setPlainText("\n".join(tpl.get("keep_rules") or []))
        self._refresh_usage()

    def _fill_defaults(self) -> None:
        """只把控件重置回默认值，不落盘——点「保存」才生效。"""
        defaults = sset.DEFAULTS
        tpl = sset.PROJECT_TEMPLATE_DEFAULTS
        self._select_data(self.combo_theme, "auto")
        self._accent_pick = "blue"
        self._refresh_swatches()
        self.win.set_accent("blue")
        # 外观四件套回默认：冷灰 / 标准圆角 / 标准字号 / 标准密度
        if getattr(self, "combo_scheme", None) is not None:
            self._select_data(self.combo_scheme, "cool")
        self.win.set_scheme("cool")
        self.win.set_radius_scale("normal")
        self.win.set_font_scale("normal")
        self.win.set_density("normal")
        self._sync_scale_buttons()
        self.combo_backdrop.blockSignals(True)
        self._select_data(self.combo_backdrop, bgfx.MODE_SOLID)
        self.slider_opacity.setValue(92)
        self.lbl_opacity.setText("92%")
        self.slider_opacity.setEnabled(False)
        self.combo_backdrop.blockSignals(False)
        # 背景图与遮罩也回默认：清除图、压暗回 45%
        self.win.set_bg_image("")
        self.slider_bg_dim.blockSignals(True)
        self.slider_bg_dim.setValue(45)
        self.lbl_bg_dim.setText("45%")
        self.slider_bg_dim.blockSignals(False)
        self.win.set_bg_dim(45)
        self._refresh_bg_caption()
        self.setStyleSheet(self.win.styleSheet())
        self._select_data(self.combo_start, str(defaults["start_behavior"]))
        self._select_data(self.combo_after, str(defaults["after_run"]))
        self.chk_autosave.setChecked(bool(defaults["autosave_log"]))
        self.chk_pack_zip.setChecked(bool(defaults["pack_zip"]))
        self.edit_path_root.setText(str(defaults.get("default_project_root") or ""))
        self.edit_path_derive.setText(str(defaults.get("default_derive_out") or ""))
        self.edit_path_migrate.setText(str(defaults.get("default_migrate_out") or ""))
        self.edit_path_bedrock.setText(str(defaults.get("default_bedrock") or ""))
        self.edit_path_bedrock_install.setText(str(defaults.get("default_bedrock_install") or ""))
        self.edit_path_bedrock_publish.setText(str(defaults.get("default_bedrock_publish") or ""))
        self.spin_workers.setValue(int(defaults["workers"]))
        self.chk_fast.setChecked(bool(defaults["fast"]))
        self.spin_log_keep.setValue(int(defaults["log_keep"]))
        self.spin_tpl_target.setValue(int(tpl["target"]))
        self.edit_tpl_brand.setText(str(tpl["brand"]))
        self.edit_tpl_version.setText(str(tpl["version"]))
        self.edit_tpl_range.setText(str(tpl["range"]))
        self.spin_tpl_pack_format.setValue(int(tpl["pack_format"]))
        self.spin_tpl_min.setValue(int(tpl["min_format"]))
        self.spin_tpl_max.setValue(int(tpl["max_format"]))
        self.edit_tpl_keep.setPlainText("\n".join(tpl["keep_rules"]))

    def _collect(self) -> dict:
        rules = []
        for line in self.edit_tpl_keep.toPlainText().splitlines():
            text = line.strip()
            if text and not text.startswith("#") and text not in rules:
                rules.append(text)
        return {
            "workers": self.spin_workers.value(),
            "fast": self.chk_fast.isChecked(),
            "autosave_log": self.chk_autosave.isChecked(),
            "pack_zip": self.chk_pack_zip.isChecked(),
            "log_keep": self.spin_log_keep.value(),
            "after_run": str(self.combo_after.currentData()),
            "start_behavior": str(self.combo_start.currentData()),
            "default_project_root": self.edit_path_root.text().strip(),
            "default_derive_out": self.edit_path_derive.text().strip(),
            "default_migrate_out": self.edit_path_migrate.text().strip(),
            "default_bedrock": self.edit_path_bedrock.text().strip(),
            "default_bedrock_install": self.edit_path_bedrock_install.text().strip(),
            "default_bedrock_publish": self.edit_path_bedrock_publish.text().strip(),
            "accent": self._accent_pick,
            "project_template": {
                "target": self.spin_tpl_target.value(),
                "brand": self.edit_tpl_brand.text().strip(),
                "version": self.edit_tpl_version.text().strip(),
                "range": self.edit_tpl_range.text().strip(),
                "pack_format": self.spin_tpl_pack_format.value(),
                "min_format": self.spin_tpl_min.value(),
                "max_format": self.spin_tpl_max.value(),
                "keep_rules": rules,
            },
        }

    def _save(self) -> None:
        values = self._collect()
        if not values["project_template"]["brand"]:
            QMessageBox.warning(self, "品牌不能为空", "新项目默认的品牌名不能留空。")
            # 跳到「新项目默认」页（最后一个 tab），品牌输入框在那里
            self.tabs.setCurrentIndex(self.tabs.count() - 1)
            return
        self.store.update(values)
        self.win.set_theme(str(self.combo_theme.currentData()))
        self.win.set_accent(self._accent_pick)
        self.win.set_backdrop(str(self.combo_backdrop.currentData()),
                              self.slider_opacity.value())
        self.win.set_bg_dim(self.slider_bg_dim.value())
        # 账号服务地址：留空回到默认站点
        raw_base = self.edit_account_base.text().strip()
        self.win.settings.setValue("account/base", raw_base)
        self.win._account_base = accapi.normalize_base(raw_base) if raw_base else ""
        # 主题刚换过，对话框自己也得跟着刷，否则要等关了再开
        self.setStyleSheet(self.win.styleSheet())
        self._refresh_swatches()
        self._sync_scale_buttons()
        self.accept()

    # ------------------------------------------------------------ disk
    def _pick_accent(self, key: str) -> None:
        """点色点：立刻预览 + 更新选中环，不落盘（等「保存」）。"""
        self._accent_pick = key
        self._refresh_swatches()
        self.win.set_accent(key)
        self.setStyleSheet(self.win.styleSheet())

    def _refresh_swatches(self) -> None:
        """色点自己画不了圆：局部样式给底色 + 尺寸差表示选中（26 带环 / 22 无环）。"""
        theme = str(getattr(self.win, "_theme", "light"))
        ring = "#e8ecf2" if theme == "dark" else "#15181e"
        is_custom = uitheme.is_hex_color(self._accent_pick)
        for key, btn in self.accent_buttons.items():
            color = uitheme.ACCENTS[key]["dark" if theme == "dark" else "light"]
            selected = (key == self._accent_pick) and not is_custom
            size = 26 if selected else 22
            border = f"2px solid {ring}" if selected else "1px solid rgba(128,128,128,0.35)"
            btn.setFixedSize(size, size)
            btn.setChecked(selected)
            btn.setStyleSheet(
                f"QPushButton {{ background: {color}; border: {border};"
                f" border-radius: {size // 2}px; padding: 0; min-width: 0; }}"
            )
        # 自定义那颗：选中的是一串 #rrggbb 时，用按钮本身当色块
        btn = getattr(self, "btn_custom_accent", None)
        if btn is None:
            return
        if is_custom:
            color = uitheme.accent_base(theme, self._accent_pick)
            r, g, b = uitheme._hex_to_rgb(color)
            fg = "#0b1220" if (0.299 * r + 0.587 * g + 0.114 * b) > 150 else "#ffffff"
            btn.setStyleSheet(
                f"QPushButton#segButton {{ background: {color}; color: {fg};"
                f" border: 2px solid {ring}; border-radius: 8px; padding: 2px 10px; }}"
            )
            btn.setText("自定义")
        else:
            btn.setStyleSheet("")
            btn.setText("自定义…")

    def _refresh_usage(self) -> None:
        count, size = dir_usage(THUMB_CACHE_DIR)
        self.lbl_cache.setText(f"{count} 张 · {human_size(size)}")
        logs = []
        if LOG_DIR.is_dir():
            logs = [p for p in LOG_DIR.glob("*.txt") if p.is_file()]
        total = 0
        for path in logs:
            try:
                total += path.stat().st_size
            except OSError:
                continue
        self.lbl_logs.setText(f"{len(logs)} 份 · {human_size(total)}")

    def _clear_cache(self) -> None:
        count, size = dir_usage(THUMB_CACHE_DIR)
        if not count:
            QMessageBox.information(self, "缓存已是空的", "缩略图缓存目录里没有文件。")
            return
        answer = QMessageBox.question(
            self,
            "清理缩略图缓存",
            f"删除 {count} 个缓存文件（{human_size(size)}）？\n只影响预览加载速度，下次浏览会重新生成。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        shutil.rmtree(THUMB_CACHE_DIR, ignore_errors=True)
        try:
            THUMB_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        gallery = getattr(self.win, "gallery", None)
        if gallery is not None:
            try:
                gallery.requested.clear()
                gallery.loader.bump()  # 在跑的旧任务结果作废，避免把缓存写回
            except Exception:  # noqa: BLE001
                pass
        self._refresh_usage()

    def _prune_logs(self) -> None:
        keep = self.spin_log_keep.value()
        if keep <= 0:
            QMessageBox.information(self, "未清理", "保留份数设为「不清理」时不会删任何日志。")
            return
        files = []
        if LOG_DIR.is_dir():
            files = [p for p in LOG_DIR.glob("*.txt") if p.is_file()]
        files.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)
        extra = files[keep:]
        if not extra:
            QMessageBox.information(self, "无需清理", f"现在只有 {len(files)} 份，没超过保留的 {keep} 份。")
            return
        answer = QMessageBox.question(
            self,
            "清理旧日志",
            f"删除最早的 {len(extra)} 份日志，保留最近 {keep} 份？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        removed = 0
        for path in extra:
            try:
                path.unlink()
                removed += 1
            except OSError:
                continue
        self._refresh_usage()
        QMessageBox.information(self, "已清理", f"删除 {removed} 份旧日志。")


def read_source_meta(src: Path) -> tuple[dict | None, dict | None]:
    """读源包自带的目标版本信息：pack.mcmeta 的格式区间 + `.matoge.json`。

    迁移镜像（version_adapt.py 生成）两样都有；1.20.1 母版都没有，
    调用方拿到 (None, None) 时沿用界面手填值，老行为不变。
    """
    fmt = None
    matoge = None
    if not src.is_dir():
        return fmt, matoge
    m = src / ".matoge.json"
    if m.is_file():
        try:
            matoge = json.loads(m.read_text(encoding="utf-8"))
        except Exception:
            matoge = None
    mc = src / "pack.mcmeta"
    if mc.is_file():
        try:
            pack = json.loads(mc.read_text(encoding="utf-8")).get("pack", {})
            if isinstance(pack.get("min_format"), int) or isinstance(pack.get("max_format"), int):
                fmt = {
                    "pack_format": pack.get("pack_format"),
                    "min": pack.get("min_format"),
                    "max": pack.get("max_format"),
                }
        except Exception:
            fmt = None
    return fmt, matoge


class GrainOverlay(QWidget):
    """磨砂颗粒层：把 assets/grain.png 平铺在页面底色上、内容之下。

    QSS 的 `background-image: url()` 在中文路径下不铺（同一张图用 QPixmap 读没问题，
    但写成 QSS 规则后整页颗粒都看不见），所以改成自绘平铺：
    - 手工用 QPixmap 加载，路径带中文也能读；
    - 图缺失 / 读了是空图就什么都不画，界面退化成纯色，不报错。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("grainOverlay")
        # 只当背景纹理，绝不能吃鼠标、也不能让 Qt 再刷一层系统底色
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self._brush = QBrush()
        png = HERE / "assets" / "grain.png"
        if png.exists():
            pm = QPixmap(str(png))
            if not pm.isNull():
                self._brush = QBrush(pm)

    def paintEvent(self, event) -> None:  # noqa: N802 — Qt 命名
        if self._brush.style() == Qt.NoBrush:
            return
        p = QPainter(self)
        p.fillRect(self.rect(), self._brush)


class WinButton(QPushButton):
    """无边框窗口右上角那三颗（最小化 / 最大化-还原 / 关闭）。

    符号用 QPainter 画，不用「─ □ ✕」字符：字符受字体影响，三颗的粗细、
    基线、居中各不相同（第一版就是这么做的，截出来一眼就歪）。自绘以后
    线宽统一 1.3px，hover 红底交给 QSS 的 `[winRole="close"]`。
    """

    def __init__(self, role: str, tip: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._role = role
        self.setObjectName("winButton")
        self.setProperty("winRole", role)
        self.setFixedSize(38, 26)
        self.setFocusPolicy(Qt.NoFocus)
        self.setToolTip(tip)
        self.setCursor(Qt.ArrowCursor)

    def set_role(self, role: str) -> None:
        """max ⇄ restore 切换（不只是换个字，图形也要重画）。"""
        if role == self._role:
            return
        self._role = role
        self.setProperty("winRole", role)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 — Qt 命名
        super().paintEvent(event)   # 底色 / hover 红底先让 QSS 画
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        pen = QPen(QColor("#eef5ff"))
        pen.setWidthF(1.3)
        pen.setCapStyle(Qt.FlatCap)
        pen.setJoinStyle(Qt.MiterJoin)
        p.setPen(pen)
        cx = self.width() / 2.0
        cy = self.height() / 2.0
        h = 5.0
        role = self._role
        if role == "min":
            p.drawLine(QPointF(cx - h, cy), QPointF(cx + h, cy))
        elif role == "max":
            p.drawRect(QRectF(cx - h, cy - h, 2 * h, 2 * h))
        elif role == "restore":
            # 前面那层小方框 + 后面那层缺一条边的方框，和 Windows 的「还原」同构
            p.drawRect(QRectF(cx - h + 2.5, cy - h + 2.5, 2 * h - 2.5, 2 * h - 2.5))
            p.drawLine(QPointF(cx - h + 2.5, cy - h + 2.5), QPointF(cx - h + 2.5, cy - h))
            p.drawLine(QPointF(cx - h + 2.5, cy - h), QPointF(cx + h, cy - h))
            p.drawLine(QPointF(cx + h, cy - h), QPointF(cx + h, cy + h - 2.5))
        elif role == "close":
            p.drawLine(QPointF(cx - h, cy - h), QPointF(cx + h, cy + h))
            p.drawLine(QPointF(cx + h, cy - h), QPointF(cx - h, cy + h))


class IconButton(QPushButton):
    """顶栏右侧的图标键（QQ NT 那种「只有图形、不占字宽」的工具键）。

    为什么要自绘：外部 svg/png 要么带不来、要么深浅主题各要一套；16×16 的
    线条图直接画，线宽跟顶栏文字同色（#eef5ff），换主题不用换图。
    文字仍然收着（`setText` 只存不画），无障碍名和 smoke 断言继续按文本走。
    """

    def __init__(self, kind: str, tip: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._kind = kind
        # 图标键不画字，但名字留在 text() / 无障碍名里：读屏软件和 smoke 断言都靠它
        self._label = {"zip": "ZIP", "account": "账号", "settings": "设置", "info": "关于"}.get(kind, "")
        self._dot = False       # 账号：已登录时右下角一个小绿点
        self.setObjectName("iconButton")
        self.setFixedSize(34, 28)
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tip)
        self.setAccessibleName(self._label)

    # 文字只当状态字段，不进画面
    def setText(self, text: str) -> None:  # noqa: N802 — Qt 命名
        self._label = text or ""
        self.setAccessibleName(self._label)

    def text(self) -> str:
        return self._label

    def set_dot(self, on: bool) -> None:
        if bool(on) != self._dot:
            self._dot = bool(on)
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 — Qt 命名
        super().paintEvent(event)   # 悬停/按下的底色由 QSS 画
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        pen = QPen(QColor("#eef5ff"))
        pen.setWidthF(1.4)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.translate(self.width() / 2.0, self.height() / 2.0)
        kind = self._kind
        if kind == "zip":            # 导入：向下箭头落进托盘（比画「压缩包」好认）
            p.drawLine(QPointF(0, -6.8), QPointF(0, 1.4))
            p.drawLine(QPointF(0, 1.4), QPointF(-3.2, -1.8))
            p.drawLine(QPointF(0, 1.4), QPointF(3.2, -1.8))
            p.drawPolyline([QPointF(-6.8, 3.6), QPointF(-6.8, 6.2),
                            QPointF(6.8, 6.2), QPointF(6.8, 3.6)])
        elif kind == "account":      # 账号：圆头 + 肩弧
            p.drawEllipse(QPointF(0, -3.6), 2.9, 2.9)
            p.drawChord(QRectF(-6.6, 0.6, 13.2, 12.6), 0, 180 * 16)
        elif kind == "settings":     # 设置：齿轮（内圆 + 6 条短齿）
            p.drawEllipse(QPointF(0, 0), 2.0, 2.0)
            p.drawEllipse(QPointF(0, 0), 4.5, 4.5)
            for i in range(6):
                ang = math.radians(60 * i - 90)
                p.drawLine(QPointF(4.5 * math.cos(ang), 4.5 * math.sin(ang)),
                           QPointF(6.6 * math.cos(ang), 6.6 * math.sin(ang)))
        elif kind == "info":         # 关于：圆圈里一个 i
            p.drawEllipse(QPointF(0, 0), 6.4, 6.4)
            p.setBrush(QColor("#eef5ff"))
            p.drawEllipse(QPointF(0, -3.3), 0.9, 0.9)
            p.setBrush(Qt.NoBrush)
            p.drawLine(QPointF(0, -1.0), QPointF(0, 3.6))
        p.resetTransform()
        if self._dot:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#38d16a"))
            p.drawEllipse(QPointF(self.width() - 8.5, self.height() - 7.5), 2.4, 2.4)


class MainWindow(QMainWindow):
    def __init__(self, project: dict | None = None) -> None:
        super().__init__()
        self.setWindowTitle("MatogeDerive · 多分辨率转化")
        self.resize(1180, 840)
        self.setMinimumSize(1000, 700)
        # PCL 式整窗：系统那条标题栏去掉，窗口操作（拖 / 缩 / 最大化 / 关闭）
        # 自己接管——顶栏右侧三颗按钮、顶栏空白处拖动、四边四角拉伸
        self.setWindowFlag(Qt.FramelessWindowHint, True)
        self.setMouseTracking(True)
        # 拖拽导入：资源包 zip / 目录拖进窗口就走导入流程（见 dropEvent）
        self.setAcceptDrops(True)
        self._resize_margin = 6
        self._edge_edges = Qt.Edges()
        # 铺了磨砂颗粒的页面（GrainOverlay 要靠 resize 事件跟着页走）
        self._grain_pages: list[QWidget] = []
        # 顶栏自适应判据的当前状态（None = 还没算过），见 _header_fit
        self._hdr_hint_on: bool | None = None
        self._hdr_search_on: bool | None = None
        self.settings = QSettings("MatogeHibiki", "MatogeDerive")
        # theme 存的是偏好（light / dark / auto），_theme 存实际生效的 light / dark。
        # 老用户存过 light/dark 就照旧；新装默认跟随系统。
        self._theme_pref = str(self.settings.value("theme", "auto"))
        self._theme = uitheme.resolve(self._theme_pref)
        self._accent = str(self.settings.value("accent", "blue"))
        if self._accent not in uitheme.ACCENT_ORDER and not uitheme.is_hex_color(self._accent):
            self._accent = "blue"
        # 外观四件套：配色方案 / 圆角 / 字号 / 密度。都是「点了立刻见效」的档位，
        # 存进 QSettings，下次启动照旧（缺省 = 冷灰 + 标准 + 标准 + 标准）。
        self._scheme = str(self.settings.value("ui/scheme", "cool"))
        if self._scheme not in uitheme.SCHEME_ORDER:
            self._scheme = "cool"
        self._radius_scale = str(self.settings.value("ui/radius", "normal"))
        if self._radius_scale not in uitheme.RADIUS_ORDER:
            self._radius_scale = "normal"
        self._font_scale = str(self.settings.value("ui/font", "normal"))
        if self._font_scale not in uitheme.FONT_ORDER:
            self._font_scale = "normal"
        self._density = str(self.settings.value("ui/density", "normal"))
        if self._density not in uitheme.DENSITY_ORDER:
            self._density = "normal"
        # 窗口背景：实色 / 半透明 / 系统磨砂（外观设置里改，见 backdrop.py）
        self._backdrop = str(self.settings.value("ui/backdrop", bgfx.MODE_SOLID))
        if self._backdrop not in bgfx.MODES:
            self._backdrop = bgfx.MODE_SOLID
        try:
            self._opacity = int(self.settings.value("ui/opacity", 92))
        except (TypeError, ValueError):
            self._opacity = 92
        self._backdrop_live = bgfx.MODE_SOLID   # 实际生效值（磨砂可能降级成半透明）
        # 自定义背景图：主窗自己按 cover 缩放画，遮罩压暗保证文字可读
        self._bg_image = str(self.settings.value("ui/bg_image", "") or "")
        try:
            self._bg_dim = max(0, min(90, int(self.settings.value("ui/bg_dim", 45))))
        except (TypeError, ValueError):
            self._bg_dim = 45
        self._bg_pix: QPixmap | None = None
        self._bg_scaled: QPixmap | None = None
        self._bg_key: tuple = ()
        self._load_bg_image()
        self.setStyleSheet(self._qss())
        # 跟随系统：系统换深浅色时（Win 的"应用模式"、macOS 的外观）自动跟
        try:
            QGuiApplication.styleHints().colorSchemeChanged.connect(self._on_system_scheme)
        except Exception:  # noqa: BLE001 — 老 Qt 没有这个信号，退化成手动切换
            pass

        self.store = pstore.ProjectStore()
        self.app_settings = sset.SettingsStore()
        self.project: dict | None = None
        self.source_resolution = 0
        self.pack_rels: list[str] = []
        self.thread: QThread | None = None
        self.worker: SyncWorker | None = None
        self.detect_thread: QThread | None = None
        self.detect_worker: DetectWorker | None = None
        # 包适配：源包 pack.mcmeta 的格式区间 + 本机已装版本（扫一次缓存复用）
        self._compat_meta: dict = {}
        self._compat_dirty = False  # 卡片墙扫到新版本信息时置 True，统一落一次盘
        self._compat_versions: list | None = None
        self.compat_thread: QThread | None = None
        self.compat_worker: CompatScanWorker | None = None
        self.last_destination = ""
        self.log_lines: list[str] = []
        self.log_records: list[tuple[str, str, str]] = []
        self._log_alert = 0
        # 中止：SyncWorker 线程读这个 Event，引擎每 16 个文件查一次
        self.stop_event = threading.Event()
        self.target_btns: list[tuple[int, QPushButton]] = []
        # 一次跑多档：队列里放着还没开始的档位，_batch_stats 收集每档结果
        self._target_queue: list[int] = []
        self._batch_total = 0
        self._batch_stats: list[dict] = []
        # 项目里存的多档目标，等识别出源分辨率后按 px 反推档位勾选
        self._pending_targets: list[int] = []
        # 已跑完的 (QThread, Worker)：留引用防止 running 状态下被 GC
        self._retired: list[tuple] = []
        # 打包 zip：一个后台线程 + 排队（多档自动打包会连着来）
        self._pack_thread: QThread | None = None
        self._pack_worker: ZipPackWorker | None = None
        self._pack_queue: list[tuple[Path, Path, bool]] = []
        self._pack_auto = False
        # 关于页复用同一个实例（每次新建都要重建渲染进程）
        self._about_dialog = None
        self._account_dialog = None
        # 账号：本机档案（account.json）+ 站点账号服务地址
        self._account_base = str(self.settings.value("account/base", "") or "")

        # 老用户升级：没有 projects.json 时把默认母包 + 旧规则变成一个项目
        self.store.seed_from_defaults(DEFAULT_SOURCE, template=self.app_settings.template())
        # 线程数 / 快路径以前按项目存，现在归全局设置，这里迁一次
        self._migrate_global_settings()

        self._build_ui()
        # 无边框窗口自己做的三件事都靠这一个全局过滤器：
        # 顶栏空白处拖动、顶栏双击最大化、四边四角拉伸手柄
        QApplication.instance().installEventFilter(self)
        self._restore_geometry()
        self.shortcut_settings = QShortcut(QKeySequence("Ctrl+,"), self)
        self.shortcut_settings.activated.connect(self.open_settings)
        if project:
            self.open_project(project)
        elif self.app_settings.get("start_behavior") == "last":
            last = self.store.get(str(self.app_settings.get("last_project") or ""))
            if last:
                self.open_project(last)
            else:
                self.show_hub()
        else:
            self.show_hub()

    def _migrate_global_settings(self) -> None:
        """把旧项目里的 workers / fast 搬到全局设置，并从项目记录里摘掉。

        不迁的话会出现「设置里改成 4 线程，打开老项目还是 0」的错乱：同一个开关
        两处记忆、互相覆盖。ProjectStore.load 已把旧值抄到 legacy_globals（normalize
        会清掉项目里的键），这里只在 settings.json 还没有时采用一次。
        """
        legacy = getattr(self.store, "legacy_globals", None) or {}
        if not legacy:
            return
        if not sset.SETTINGS_FILE.exists():
            self.app_settings.update(legacy)
        self.store.legacy_globals = {}
        self.store.save()   # 落盘一次，把项目里残留的这两个键真正抹掉

    def _restore_geometry(self) -> None:
        """窗口大小位置 + 左右分栏比例。双屏/分屏用户不用每次重拖。

        恢复后要确认窗口还落在某块屏幕上：改过分辨率或拔掉副屏时，上次的位置
        会在屏幕外，窗口就"消失"了——那种情况回退到居中默认大小。
        """
        restored = False
        geo = self.settings.value("ui/geometry")
        if geo is not None:
            try:
                restored = bool(self.restoreGeometry(geo))
            except Exception:  # noqa: BLE001
                restored = False
        if restored:
            frame = self.frameGeometry()
            if not any(s.availableGeometry().intersects(frame) for s in QGuiApplication.screens()):
                self.setGeometry(0, 0, 1180, 840)
                self.move(QGuiApplication.primaryScreen().availableGeometry().center()
                          - self.rect().center())
        state = self.settings.value("ui/splitter")
        if state is not None:
            try:
                self.splitter.restoreState(state)
            except Exception:  # noqa: BLE001
                pass

    def _save_geometry(self) -> None:
        try:
            self.settings.setValue("ui/geometry", self.saveGeometry())
            self.settings.setValue("ui/splitter", self.splitter.saveState())
            self.settings.sync()
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------ layout
    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("centralRoot")
        central.setAttribute(Qt.WA_StyledBackground, True)
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 全局顶栏：整窗只有这一条，切页面只换它内部显示的标签
        self.header = self._build_global_header()
        root.addWidget(self.header)

        self.stack = QStackedWidget()
        root.addWidget(self.stack)
        self.hub_page = self._build_hub_page()
        self.detail_page = self._build_detail_page()
        self.migrate_page = self._build_migrate_page()
        self.bedrock_page = self._build_bedrock_page()
        self.stack.addWidget(self.hub_page)      # 0 项目列表
        self.stack.addWidget(self.detail_page)   # 1 尺寸转化（单个项目）
        self.stack.addWidget(self.migrate_page)  # 2 版本转化
        self.stack.addWidget(self.bedrock_page)  # 3 基岩转换

        # 状态栏：左边是瞬时消息（识别中/派生中/已中止），右边常驻线程与快路径，
        # 右上角那颗 QSizeGrip 顺带给无边框窗口留一个右下角抓手
        bar = QStatusBar()
        bar.setSizeGripEnabled(True)
        self.setStatusBar(bar)
        self.lbl_bar_state = QLabel("")
        self.lbl_bar_state.setObjectName("statusInfo")
        bar.addWidget(self.lbl_bar_state, 1)
        self.lbl_bar_hint = QLabel("")
        self.lbl_bar_hint.setObjectName("statusInfo")
        bar.addPermanentWidget(self.lbl_bar_hint)
        self._sync_status_bar()
        self.lbl_status.setText("就绪 · 未派生")
        self._sync_header()

    # ------------------------------------------------------------ 顶栏
    def _build_global_header(self) -> QWidget:
        """PCL 式顶栏：品牌 | 胶囊导航 | 当前页标题 | 右侧工具。

        导航只有两格：「项目」和「生成版本」。生成版本要挂在一个项目上，
        所以在列表页置灰、详情页才可点——不做成独立的第四个页面。
        """
        header = QWidget()
        header.setObjectName("pageHeader")
        header.setAttribute(Qt.WA_StyledBackground, True)
        head = QHBoxLayout(header)
        head.setContentsMargins(22, 12, 6, 12)
        head.setSpacing(10)

        brand = QLabel("MatogeDerive")
        brand.setObjectName("headerTitle")
        # 窗口窄的时候先压说明文字，品牌名不许被裁成「MatogeDer」
        brand.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        head.addWidget(brand, 0, Qt.AlignVCenter)

        rule = QFrame()
        rule.setObjectName("headerRule")
        rule.setFixedSize(1, 20)
        head.addWidget(rule, 0, Qt.AlignVCenter)

        self.nav_projects = QPushButton("项目")
        self.nav_projects.setObjectName("navPill")
        self.nav_projects.setCheckable(True)
        self.nav_projects.setToolTip("项目列表")
        head.addWidget(self.nav_projects, 0, Qt.AlignVCenter)

        self.nav_derive = QPushButton("尺寸转化")
        self.nav_derive.setObjectName("navPill")
        self.nav_derive.setCheckable(True)
        self.nav_derive.setToolTip("当前项目的源包 → 更小分辨率的子包（1/2、1/4、1/8…）")
        head.addWidget(self.nav_derive, 0, Qt.AlignVCenter)

        self.nav_migrate = QPushButton("版本转化")
        self.nav_migrate.setObjectName("navPill")
        self.nav_migrate.setCheckable(True)
        self.nav_migrate.setToolTip("当前项目的源包 → 其它 MC 版本能直接加载的镜像包")
        head.addWidget(self.nav_migrate, 0, Qt.AlignVCenter)

        self.nav_bedrock = QPushButton("基岩转换")
        self.nav_bedrock.setObjectName("navPill")
        self.nav_bedrock.setCheckable(True)
        self.nav_bedrock.setToolTip(
            "当前项目的源包 → 基岩版灵动视效包（_mers.tga / _normal.tga / texture_set.json）")
        head.addWidget(self.nav_bedrock, 0, Qt.AlignVCenter)

        rule2 = QFrame()
        rule2.setObjectName("headerRule")
        rule2.setFixedSize(1, 20)
        head.addWidget(rule2, 0, Qt.AlignVCenter)

        # 标题区：列表页显示「项目 + 计数 + 说明」，详情页显示「项目名 + 源路径」
        titles = QVBoxLayout()
        titles.setSpacing(1)
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        self.lbl_page_title = QLabel("项目")
        self.lbl_page_title.setObjectName("headerTitle")
        title_row.addWidget(self.lbl_page_title, 0, Qt.AlignVCenter)
        self.lbl_hub_count = QLabel("")
        self.lbl_hub_count.setObjectName("headerSubtitle")
        title_row.addWidget(self.lbl_hub_count, 0, Qt.AlignVCenter)
        title_row.addStretch(1)
        titles.addLayout(title_row)

        self.lbl_hub_hint = QLabel("一个源包一个项目，点开就能直接派生")
        self.lbl_hub_hint.setObjectName("headerSubtitle")
        titles.addWidget(self.lbl_hub_hint)
        self.lbl_project_src = QLabel("")
        self.lbl_project_src.setObjectName("headerSubtitle")
        titles.addWidget(self.lbl_project_src)
        head.addLayout(titles, 1)

        # 详情页的「项目名」和列表页的「项目」标题共用第一行，靠文本切换
        self.lbl_project = self.lbl_page_title

        head.addStretch(0)

        self.edit_hub_search = QLineEdit()
        self.edit_hub_search.setObjectName("headerSearch")
        self.edit_hub_search.setPlaceholderText("搜项目名或路径")
        self.edit_hub_search.setClearButtonEnabled(True)
        self.edit_hub_search.setFixedWidth(196)
        self.edit_hub_search.setMinimumHeight(28)
        head.addWidget(self.edit_hub_search, 0, Qt.AlignVCenter)

        self.btn_add_project = QPushButton("添加包")
        self.btn_add_project.setObjectName("headerPrimary")
        self.btn_add_project.setMinimumHeight(28)
        self.btn_add_project.setToolTip("选一个母包目录，生成一张项目卡片")
        head.addWidget(self.btn_add_project, 0, Qt.AlignVCenter)

        # 右侧工具组（QQ NT 式）：只有「添加包」还是实心主按钮，其余四颗收成图标，
        # 悬停出 tooltip——顶栏一下子省出两百多像素，宽窗口也不用压副标题了
        self.chip_zip_sep = QFrame()
        self.chip_zip_sep.setObjectName("headerRule")
        self.chip_zip_sep.setFixedSize(1, 20)
        head.addWidget(self.chip_zip_sep, 0, Qt.AlignVCenter)

        self.btn_import_zip = IconButton(
            "zip",
            "导入 zip 形式的资源包：自动解压（本机装了 Bandizip 就用它，否则内置解压）\n"
            "解到「项目文件夹\\源包」再自动找出包根，导入完直接建项目")
        head.addWidget(self.btn_import_zip, 0, Qt.AlignVCenter)

        self.btn_account = IconButton(
            "account",
            "账号：登录「材质领航」后可在官网投稿（本地派生不需要登录）")
        head.addWidget(self.btn_account, 0, Qt.AlignVCenter)
        self._restore_account_label()

        self.btn_settings = IconButton(
            "settings", "全局设置：外观、性能、缓存与日志、新项目默认（Ctrl+,）")
        head.addWidget(self.btn_settings, 0, Qt.AlignVCenter)

        self.btn_board = IconButton(
            "info", "关于本软件 · 在软件里打开「材质领航」上的作品页")
        head.addWidget(self.btn_board, 0, Qt.AlignVCenter)

        # 主题不再占顶栏：外观（主题 / 强调色 / 窗口背景）统一在「设置 → 外观」里，
        # 顶栏那颗按钮 2026-12-24 撤掉了——它和设置里的下拉本来就是同一件事
        self.btn_theme = None

        # 窗口按钮（无边框后系统那三颗没了，这里补上；顺序同 Windows：— □ ✕）
        head.addSpacing(6)
        self.btn_win_min = WinButton("min", "最小化")
        self.btn_win_max = WinButton("max", "最大化")
        self.btn_win_close = WinButton("close", "关闭")
        winbox = QHBoxLayout()
        winbox.setContentsMargins(0, 0, 0, 0)
        winbox.setSpacing(2)
        for _b in (self.btn_win_min, self.btn_win_max, self.btn_win_close):
            winbox.addWidget(_b, 0, Qt.AlignVCenter)
        head.addLayout(winbox)
        self.btn_win_min.clicked.connect(self.showMinimized)
        self.btn_win_max.clicked.connect(self._toggle_maximized)
        self.btn_win_close.clicked.connect(self.close)

        # 旧名字留成别名：别处引用到 hub 版控件的代码不用跟着改
        self.btn_settings_hub = self.btn_settings
        self.btn_theme_hub = None
        self.btn_back = self.nav_projects
        self.btn_migrate = self.nav_migrate

        self.nav_projects.clicked.connect(self.show_hub)
        self.nav_derive.clicked.connect(self.show_derive)
        self.nav_migrate.clicked.connect(self.show_migrate)
        self.nav_bedrock.clicked.connect(self.show_bedrock)
        self.btn_add_project.clicked.connect(self.add_project)
        self.btn_import_zip.clicked.connect(self.import_zip)
        self.btn_settings.clicked.connect(self.open_settings)
        self.btn_board.clicked.connect(self.open_about)
        self.btn_account.clicked.connect(self.open_account)
        self._sync_theme_button()
        self.edit_hub_search.textChanged.connect(lambda _t: self.refresh_hub())
        return header

    # --------------------------------------------------- 无边框窗口的三件事
    def _toggle_maximized(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()
        self._sync_win_buttons()

    def _sync_status_bar(self) -> None:
        """状态栏：左边常驻当前项目（有瞬时消息时自动让位），右边线程数与快路径。"""
        lbl = getattr(self, "lbl_bar_hint", None)
        if lbl is None:
            return
        workers = self.app_settings.get("workers") or "auto"
        fast = "开" if self.app_settings.get("fast") else "关"
        lbl.setText(f"派生线程 {workers} · 快路径 {fast}")
        state = getattr(self, "lbl_bar_state", None)
        if state is None:
            return
        on_hub = (not hasattr(self, "stack")) or self.stack.currentIndex() == 0
        if on_hub:
            # 项目页没有「当前项目」这一说，就报资源包总数（读内存里的列表，不碰磁盘）
            n = len(getattr(self.store, "projects", []) or [])
            state.setText(f"就绪 · {n} 个资源包" if n else "就绪 · 还没有资源包")
            return
        proj = self.project or {}
        name = str(proj.get("name") or "").strip()
        if not name:
            state.setText("就绪 · 未选项目")
        elif self.source_resolution:
            state.setText(f"{name} · 源 {self.source_resolution}px")
        else:
            state.setText(name)

    def _sync_win_buttons(self) -> None:
        """最大化时方框换成「还原」两个方框，提示语跟着换。"""
        btn = getattr(self, "btn_win_max", None)
        if btn is None:
            return
        maxed = self.isMaximized()
        btn.set_role("restore" if maxed else "max")
        btn.setToolTip("还原" if maxed else "最大化")

    def changeEvent(self, event) -> None:  # noqa: N802 — Qt 命名
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange:
            self._sync_win_buttons()
            self._apply_window_corners()

    def _apply_window_corners(self) -> None:
        """Win11 整窗圆角：让 DWM 把客户区四角裁圆（最大化/全屏保持直角）。

        无边框窗口也吃这条（实测 `DwmSetWindowAttribute(33)` 返回 0，
        BitBlt 抓屏能看到左上角被裁成圆弧）；Win10 及更早没有这个属性，
        返回非 0 就静默放过，界面仍是直角，不影响其它功能。

        走 DWM 而不是「半透明窗口 + 自绘圆角」：后者要把整窗改成
        WA_TranslucentBackground，拖动和缩放时整块重绘，正是之前那个抖动的来源。
        """
        try:
            import ctypes

            hwnd = int(self.winId())
            # 2 = DWMWCP_ROUND（圆角），1 = DWMWCP_DONOTROUND（直角）
            pref = 1 if (self.isMaximized() or self.isFullScreen()) else 2
            value = ctypes.c_int(pref)
            api = ctypes.windll.dwmapi.DwmSetWindowAttribute
            # 不声明 argtypes 时 c_void_p 会被当成 32 位 int 传，句柄高位丢掉
            api.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
            api.restype = ctypes.c_long
            ret = api(ctypes.c_void_p(hwnd), 33, ctypes.byref(value),
                      ctypes.sizeof(value))
            diag.audit("window.corners", hwnd=hwnd, pref=pref, ret=ret)
        except Exception as exc:  # noqa: BLE001 — 非 Windows / 老系统
            diag.audit("window.corners.fail", err=str(exc))

    def resizeEvent(self, event) -> None:  # noqa: N802 — Qt 命名
        super().resizeEvent(event)
        if not hasattr(self, "stack"):
            return
        # 只有「该显示/该隐藏」真的翻转时才重排顶栏（判据自带滞回，见 _header_fit）
        before = (self._hdr_hint_on, self._hdr_search_on)
        if self._header_fit() != before:
            self._sync_header()

    # 顶栏上这些控件要自己吃鼠标（点按钮不该拖动窗口）
    _NO_DRAG = (QAbstractButton, QAbstractSlider, QAbstractSpinBox,
                QLineEdit, QComboBox, QTabWidget)
    _RESIZE_CURSORS = (Qt.SizeHorCursor, Qt.SizeVerCursor,
                       Qt.SizeFDiagCursor, Qt.SizeBDiagCursor)

    def _over_header(self, obj: QWidget) -> bool:
        """obj 是顶栏本身或它的后代，且整条链上没有按钮/输入框。"""
        header = getattr(self, "header", None)
        if header is None:
            return False
        w = obj
        while w is not None and w is not header:
            if isinstance(w, self._NO_DRAG):
                return False
            w = w.parentWidget()
        return w is header

    def _hit_edges(self, gpos) -> Qt.Edges:
        """鼠标离窗口哪几条边不超过 6px。"""
        g = self.frameGeometry()
        m = self._resize_margin
        e = Qt.Edges()
        if gpos.x() <= g.left() + m:
            e |= Qt.LeftEdge
        elif gpos.x() >= g.right() - m:
            e |= Qt.RightEdge
        if gpos.y() <= g.top() + m:
            e |= Qt.TopEdge
        elif gpos.y() >= g.bottom() - m:
            e |= Qt.BottomEdge
        return e

    @staticmethod
    def _edge_cursor(edges) -> Qt.CursorShape:
        left = bool(edges & Qt.LeftEdge)
        right = bool(edges & Qt.RightEdge)
        top = bool(edges & Qt.TopEdge)
        bottom = bool(edges & Qt.BottomEdge)
        if (left and top) or (right and bottom):
            return Qt.SizeFDiagCursor
        if (right and top) or (left and bottom):
            return Qt.SizeBDiagCursor
        if left or right:
            return Qt.SizeHorCursor
        if top or bottom:
            return Qt.SizeVerCursor
        return Qt.ArrowCursor

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 — Qt 命名
        """无边框窗口的拖动 / 双击最大化 / 四边拉伸都由 `startSystemMove|Resize` 交给系统做，
        既保留了 Aero Snap、触控板和 DPI 手感，也不用自己算偏移。"""
        et = event.type()
        # 页面尺寸变了，磨砂颗粒层要跟着铺满，并保持在最上层（见 _add_grain）
        if et == QEvent.Resize and obj in self._grain_pages:
            for overlay in obj.findChildren(GrainOverlay):
                overlay.setGeometry(obj.rect())
                overlay.raise_()
            return super().eventFilter(obj, event)
        if et not in (QEvent.MouseMove, QEvent.MouseButtonPress,
                      QEvent.MouseButtonDblClick) or not self.isVisible():
            return super().eventFilter(obj, event)
        if not isinstance(obj, QWidget) or obj.window() is not self:
            return super().eventFilter(obj, event)
        handle = self.windowHandle()
        try:
            gpos = event.globalPosition().toPoint()
        except AttributeError:   # 老接口兜底
            gpos = event.globalPos()

        # 一、四边四角拉伸：边缘优先于顶栏拖动（和 Windows 的手感一致）
        if handle is not None and not self.isMaximized() and not self.isFullScreen():
            edges = self._hit_edges(gpos)
            if edges:
                if et == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                    self._edge_edges = edges
                    handle.startSystemResize(edges)
                    return True
                if et == QEvent.MouseMove:
                    obj.setCursor(self._edge_cursor(edges))
                    return super().eventFilter(obj, event)
            elif et == QEvent.MouseMove and obj.cursor().shape() in self._RESIZE_CURSORS:
                obj.unsetCursor()   # 只收回自己设过的拉伸光标，不动业务光标

        # 二、顶栏拖动与双击最大化
        if handle is None or not self._over_header(obj):
            return super().eventFilter(obj, event)
        if et == QEvent.MouseButtonDblClick:
            self._toggle_maximized()
            return True
        if et == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            handle.startSystemMove()
            return True
        return super().eventFilter(obj, event)

    def _header_need(self, hint_on: bool, search_on: bool) -> int:
        """试算「副标题 / 搜索框这样露」时顶栏至少要多宽。

        直接问布局的 sizeHint，不猜像素阈值：字号档一放大，同一段文字的
        sizeHint 自己就变宽了，阈值不用跟着维护，也不会出现「副标题压在搜索框上」。
        试算时会临时改一次可见性，算完立刻还原（同一个事件循环内，看不见闪）。
        """
        lay = self.header.layout() if getattr(self, "header", None) is not None else None
        if lay is None:
            return 0
        keep_hint = self.lbl_hub_hint.isVisible()
        keep_search = self.edit_hub_search.isVisible()
        self.lbl_hub_hint.setVisible(hint_on)
        self.edit_hub_search.setVisible(search_on)
        lay.activate()
        need = lay.sizeHint().width()
        self.lbl_hub_hint.setVisible(keep_hint)
        self.edit_hub_search.setVisible(keep_search)
        lay.activate()
        return need

    def _header_fit(self) -> tuple[bool, bool]:
        """顶栏该露出哪些次要元素（副标题 / 搜索框）。

        按优先级撤：先撤副标题，还不够再撤搜索框——品牌名、导航、主按钮永远不动。
        判据是布局实际需要的宽度，不是窗口宽度阈值，所以换字号/密度后不用重算阈值。
        """
        w = self.width()
        if getattr(self, "header", None) is None or self.header.layout() is None:
            hint = self._hdr_hint_on if self._hdr_hint_on is not None else True
            search = self._hdr_search_on if self._hdr_search_on is not None else True
            self._hdr_hint_on, self._hdr_search_on = hint, search
            return hint, search
        slack = 6
        hint, search = False, False
        if self._header_need(True, True) + slack <= w:
            hint = search = True
        elif self._header_need(False, True) + slack <= w:
            search = True
        self._hdr_hint_on, self._hdr_search_on = hint, search
        return hint, search

    def _sync_header(self) -> None:
        """切页面时只改顶栏里那几处：导航高亮、标题文字、右侧工具是否露出来。"""
        idx = self.stack.currentIndex()
        on_hub = idx == 0
        # 窗口窄了先撤次要信息（副标题、搜索框），保住品牌名和按钮不被挤掉
        show_hint, show_search = self._header_fit()
        for _w in (self.lbl_hub_count, self.btn_add_project, self.btn_import_zip):
            _w.setVisible(on_hub)
        self.edit_hub_search.setVisible(on_hub and show_search)
        self.lbl_hub_hint.setVisible(on_hub and show_hint)
        self.lbl_project_src.setVisible(not on_hub)
        self.nav_projects.setChecked(on_hub)
        self.nav_derive.setChecked(idx == 1)
        self.nav_migrate.setChecked(idx == 2)
        self.nav_bedrock.setChecked(idx == 3)
        # 导航始终可点：没有当前项目时点了会先自动接上次的项目/唯一的项目，
        # 一个都没有才回项目页给提示。早前这里按 has_project 置灰，
        # 启动停在项目页时两颗按钮是灰的，看着像坏了（2026-12-24 用户报）
        self.nav_derive.setEnabled(True)
        self.nav_migrate.setEnabled(True)
        self.nav_bedrock.setEnabled(True)
        if on_hub:
            self.lbl_page_title.setText("项目")
        elif idx == 1:
            self.lbl_page_title.setText(str((self.project or {}).get("name") or "尺寸转化"))
        elif idx == 2:
            self.lbl_page_title.setText("版本转化")
        elif idx == 3:
            self.lbl_page_title.setText("基岩转换")
        self._sync_status_bar()

    # ------------------------------------------------------------ hub
    def _add_grain(self, page: QWidget) -> None:
        """给整页铺一层磨砂颗粒。

        颗粒必须压在最上层：各页里的内容容器（bodyCanvas / 滚动视口）虽然设了透明，
        实测仍会拿主题底色刷一遍，放在底层的贴图会被整片盖掉；
        放在上层则只是极淡的噪点罩在界面上，鼠标事件被穿透，不影响操作。
        """
        overlay = GrainOverlay(page)
        overlay.setGeometry(page.rect())
        overlay.raise_()
        self._grain_pages.append(page)

    def _build_hub_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("hubPage")
        page.setAttribute(Qt.WA_StyledBackground, True)
        self._add_grain(page)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # 顶部标题栏：深蓝色带（PCL 式），品牌 + 标题在左，操作在右
        body_widget = QWidget()
        body_widget.setObjectName("bodyCanvas")
        body_widget.setAttribute(Qt.WA_StyledBackground, True)
        body = QVBoxLayout(body_widget)
        body.setContentsMargins(24, 18, 24, 20)
        body.setSpacing(12)
        layout.addWidget(body_widget, 1)

        self.hub_list = QListWidget()
        self.hub_list.setObjectName("projectGrid")
        self.hub_list.setViewMode(QListWidget.IconMode)
        self.hub_list.setIconSize(QSize(CARD_W - CARD_PAD * 2, CARD_COVER_H))
        self.hub_list.setGridSize(QSize(CARD_W + CARD_GAP, CARD_H + CARD_GAP))
        self.hub_list.setResizeMode(QListWidget.Adjust)
        self.hub_list.setMovement(QListWidget.Static)
        self.hub_list.setUniformItemSizes(True)
        self.hub_list.setWordWrap(False)
        self.hub_list.setTextElideMode(Qt.ElideRight)
        self.hub_list.setSpacing(0)
        self.hub_list.setFrameShape(QFrame.NoFrame)
        self.hub_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.card_delegate = ProjectCardDelegate(self._theme, self.hub_list, self._accent, self._scheme, self._radius_scale)
        self.hub_list.setItemDelegate(self.card_delegate)
        self.hub_list.setMouseTracking(True)
        self.hub_list.viewport().setMouseTracking(True)
        self.hub_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.hub_list.customContextMenuRequested.connect(self._hub_menu)

        self.lbl_hub_empty = QLabel(
            "还没有项目\n点右上角「添加包」，选一个母包目录就会在这里生成一张卡片"
        )
        self.lbl_hub_empty.setObjectName("emptyState")
        self.lbl_hub_empty.setAlignment(Qt.AlignCenter)

        self.hub_stack = QStackedWidget()
        self.hub_stack.addWidget(self.hub_list)
        self.hub_stack.addWidget(self.lbl_hub_empty)

        # 主区两栏：左卡片墙，右「选中项目的上下文」。照 Modrinth 的做法——
        # 单击选中就出摘要与动作，没选就是空态入口，不用先进一个模式再退出来。
        main_row = QHBoxLayout()
        main_row.setSpacing(16)
        main_row.addWidget(self.hub_stack, 1)
        side = self._build_hub_side()
        # 顶对齐、高度跟随内容：侧栏是「选中项的上下文」，内容只有几行，
        # 拉满整屏会在按钮下面留一大条白，反而像没画完
        main_row.addWidget(side, 0, Qt.AlignTop)
        body.addLayout(main_row, 1)

        self.btn_add_project.clicked.connect(self.add_project)
        # 主题/强调色/窗口背景都在「设置 → 外观」，这里不再重复连信号
        # （曾经因为 btn_theme_hub 是 btn_theme 的别名而把同一个信号连了两遍，
        #   点一下切两次等于没切——这是"浅色切换不能用"的根因）
        # 单击只「选中」，右栏出上下文；双击 / 回车才真进去（2026-12-25 起）
        self.hub_list.itemClicked.connect(self._hub_pick)
        self.hub_list.itemDoubleClicked.connect(self._hub_activated)
        self.hub_list.itemActivated.connect(self._hub_activated)
        self.edit_hub_search.textChanged.connect(lambda _t: self.refresh_hub())
        return page

    def _build_hub_side(self) -> QWidget:
        """项目页右侧上下文栏：未选中是空态入口，选中后是摘要 + 动作列表。

        结构照 Modrinth App：左边列表选一个东西，右边固定一列告诉你能对它做什么。
        动作按使用频率从上往下排，只有「开始派生」是实心主按钮，其余是普通按钮，
        「从列表移除」压成危险色文字按钮放最底——错误操作不该和常用操作同样显眼。
        """
        side = QFrame()
        side.setObjectName("hubSide")
        side.setAttribute(Qt.WA_StyledBackground, True)
        side.setFixedWidth(304)
        outer = QVBoxLayout(side)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.hub_side_stack = QStackedWidget()
        outer.addWidget(self.hub_side_stack)

        # ------------------------------------------------------------ 空态
        empty = QWidget()
        ev = QVBoxLayout(empty)
        ev.setContentsMargins(18, 18, 18, 16)
        ev.setSpacing(10)
        ev.addStretch(1)

        glyph = QLabel()
        glyph.setObjectName("hubEmptyGlyph")
        glyph.setFixedSize(64, 64)
        glyph.setAlignment(Qt.AlignCenter)
        glyph_hold = QHBoxLayout()
        glyph_hold.addStretch(1)
        glyph_hold.addWidget(glyph)
        glyph_hold.addStretch(1)
        ev.addLayout(glyph_hold)

        self.lbl_side_empty_title = QLabel("还没选项目")
        self.lbl_side_empty_title.setObjectName("sideTitle")
        self.lbl_side_empty_title.setAlignment(Qt.AlignCenter)
        ev.addWidget(self.lbl_side_empty_title)

        self.lbl_side_empty_tip = QLabel(
            "点左边任意一张卡片，这里会显示它的源包、支持的游戏版本和可执行的动作。"
        )
        self.lbl_side_empty_tip.setObjectName("sideHint")
        self.lbl_side_empty_tip.setAlignment(Qt.AlignCenter)
        self.lbl_side_empty_tip.setWordWrap(True)
        ev.addWidget(self.lbl_side_empty_tip)

        ev.addStretch(1)
        # 空态入口用普通按钮：整个项目页只留顶栏「添加包」一颗实心主按钮，
        # 一屏两处同权重的主操作会让眼睛不知道该按哪个
        self.btn_side_add = QPushButton("添加包…")
        self.btn_side_add.setMinimumHeight(30)
        self.btn_side_add.clicked.connect(self.add_project)
        ev.addWidget(self.btn_side_add)
        self.hub_side_stack.addWidget(empty)

        # ------------------------------------------------------------ 选中态
        picked = QWidget()
        pv = QVBoxLayout(picked)
        pv.setContentsMargins(18, 16, 18, 14)
        pv.setSpacing(10)

        self.lbl_side_name = QLabel("")
        self.lbl_side_name.setObjectName("sideTitle")
        self.lbl_side_name.setWordWrap(True)
        pv.addWidget(self.lbl_side_name)

        self.lbl_side_src = QLabel("")
        self.lbl_side_src.setObjectName("sideHint")
        self.lbl_side_src.setWordWrap(True)
        pv.addWidget(self.lbl_side_src)

        pv.addWidget(self._side_rule())

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(7)
        grid.setColumnStretch(1, 1)
        self._side_values = {}
        for row, (key, label) in enumerate(
            (("span", "支持版本"), ("res", "目标尺寸"), ("last", "上次派生"), ("bed", "基岩"))
        ):
            k = QLabel(label)
            k.setObjectName("sideKey")
            v = QLabel("—")
            v.setObjectName("sideValue")
            v.setWordWrap(True)
            v.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            grid.addWidget(k, row, 0)
            grid.addWidget(v, row, 1)
            self._side_values[key] = v
        pv.addLayout(grid)

        pv.addWidget(self._side_rule())

        self.btn_side_derive = QPushButton("开始派生")
        self.btn_side_derive.setObjectName("primaryButton")
        self.btn_side_derive.setMinimumHeight(32)
        self.btn_side_derive.setToolTip("进入「尺寸转化」，把这个包按上面的目标尺寸派生")
        self.btn_side_derive.clicked.connect(self._hub_side_derive)
        pv.addWidget(self.btn_side_derive)

        self.btn_side_folder = QPushButton("打开源包目录")
        self.btn_side_folder.clicked.connect(self._hub_side_folder)
        pv.addWidget(self.btn_side_folder)

        self.btn_side_rename = QPushButton("重命名…")
        self.btn_side_rename.clicked.connect(self._hub_side_rename)
        pv.addWidget(self.btn_side_rename)

        pv.addStretch(1)
        pv.addWidget(self._side_rule())

        self.btn_side_remove = QPushButton("从列表移除（不删文件）")
        self.btn_side_remove.setObjectName("dangerButton")
        self.btn_side_remove.clicked.connect(self._hub_side_remove)
        pv.addWidget(self.btn_side_remove)

        self.hub_side_stack.addWidget(picked)
        self.hub_side_stack.setCurrentIndex(0)
        self._hub_side_pid = ""
        return side

    @staticmethod
    def _side_rule() -> QFrame:
        """侧栏里的分隔线：1px，不参与伸缩。"""
        line = QFrame()
        line.setObjectName("sideRule")
        line.setFrameShape(QFrame.HLine)
        line.setFixedHeight(1)
        return line

    def _hub_pick(self, item: QListWidgetItem) -> None:
        """单击卡片：只把右侧上下文换成这个项目，不跳页。"""
        pid = str(item.data(Qt.UserRole) or "")
        project = self.store.get(pid)
        if project is None:
            self._hub_side_clear()
            return
        self._hub_side_fill(project)

    def _hub_side_fill(self, project: dict) -> None:
        self._hub_side_pid = str(project.get("id") or "")
        self.hub_side_stack.setCurrentIndex(1)
        self.lbl_side_name.setText(str(project.get("name") or ""))
        src = str(project.get("source") or "")
        # 路径太长会把侧栏顶宽，只留尾部两级 + 悬停看全路径
        self.lbl_side_src.setText(("…" + src[-56:]) if len(src) > 58 else (src or "还没选源包目录"))
        self.lbl_side_src.setToolTip(src)

        compat = self._project_compat(project) if src else {}
        span = str(compat.get("text") or "").strip()
        self._side_values["span"].setText(span or "未识别")

        resolution = int(project.get("source_resolution") or 0)
        target = int(project.get("target") or 0)
        if resolution and target:
            self._side_values["res"].setText(f"{resolution}px → {target}px")
        elif target:
            self._side_values["res"].setText(f"目标 {target}px")
        else:
            self._side_values["res"].setText("—")

        last = project.get("last_run") or {}
        if last:
            self._side_values["last"].setText(
                f"{str(last.get('at'))[5:16]} · 新改 {last.get('new_changed')}")
        else:
            self._side_values["last"].setText("还没派生过")

        bed = project.get("bedrock_last") or {}
        if bed and not bed.get("cancelled"):
            self._side_values["bed"].setText(
                f"{bed.get('side') or '已转'} · {bed.get('converted', 0)} 组")
        else:
            self._side_values["bed"].setText("—")

        # 源包目录不在时，几个依赖它的动作直接禁用，别等点了才报错
        exists = bool(src) and Path(src).is_dir()
        self.btn_side_derive.setEnabled(True)
        self.btn_side_folder.setEnabled(exists)
        self.btn_side_folder.setToolTip("" if exists else "源包目录不在了")
        self.btn_side_rename.setEnabled(True)
        self.btn_side_remove.setEnabled(True)

    def _hub_side_clear(self) -> None:
        self._hub_side_pid = ""
        self.hub_side_stack.setCurrentIndex(0)

    def _hub_side_project(self) -> dict | None:
        return self.store.get(self._hub_side_pid) if self._hub_side_pid else None

    def _hub_side_derive(self) -> None:
        """主按钮：进「尺寸转化」页（= 这个项目的派生界面）。"""
        project = self._hub_side_project()
        if project is None:
            return
        self.open_project(project)

    def _hub_side_folder(self) -> None:
        project = self._hub_side_project()
        if project is None:
            return
        src = str(project.get("source") or "")
        if src and Path(src).is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(src))
        else:
            self.statusBar().showMessage("源包目录不在了，先用「重命名…」旁边的源包路径重设一次", 6000)

    def _hub_side_rename(self) -> None:
        project = self._hub_side_project()
        if project is None:
            return
        self.rename_project(project)
        self._hub_side_fill(project)

    def _hub_side_remove(self) -> None:
        project = self._hub_side_project()
        if project is None:
            return
        self.remove_project(project)
        self._hub_side_clear()

    _COMPAT_CACHE_V = 2  # 口径变了就 +1，让旧缓存失效重扫

    def _project_compat(self, project: dict) -> dict:
        """项目对应的包支持哪些游戏版本：有缓存直接用，没有就扫源包的 pack.mcmeta。

        缓存里带 mcmeta 的 mtime（包换了/改了自动重扫）和口径版本号（识别逻辑
        升级后旧缓存作废）。结果写回项目记录，切项目/关窗时统一落盘。
        """
        source = str(project.get("source") or "")
        if not source:
            return {}
        try:
            stamp = (Path(source) / "pack.mcmeta").stat().st_mtime
        except OSError:
            stamp = 0.0
        cache = project.get("compat") or {}
        if (
            cache.get("v") == self._COMPAT_CACHE_V
            and cache.get("mtime") == stamp
            and (cache.get("text") or cache.get("formats"))
        ):
            return cache
        meta = packc.read_meta(source)
        if meta.get("ok"):
            info = {
                "v": self._COMPAT_CACHE_V,
                "mtime": stamp,
                "text": packc.version_span(meta),
                "said": packc.desc_span(meta),
                "formats": packc.format_text(meta),
            }
        else:
            info = {
                "v": self._COMPAT_CACHE_V,
                "mtime": stamp,
                "text": "",
                "said": "",
                "formats": meta.get("error") or "未识别到格式信息",
            }
        project["compat"] = info
        self._compat_dirty = True
        return info

    def refresh_hub(self) -> None:
        """重建卡片墙。卡片文字三行：项目名 / 目标 px + 上次派生时间 / 支持的游戏版本。"""
        keyword = self.edit_hub_search.text().strip().lower()
        self.hub_list.clear()
        self._compat_dirty = False
        shown = 0
        for project in self.store.projects:
            name = str(project.get("name") or "")
            source = str(project.get("source") or "")
            if keyword and keyword not in name.lower() and keyword not in source.lower():
                continue
            last = project.get("last_run") or {}
            resolution = int(project.get("source_resolution") or 0)
            head = f"源 {resolution}px → {project.get('target')}px" if resolution else f"目标 {project.get('target')}px"
            if last:
                second = f"{head} · {str(last.get('at'))[5:16]} · 新改 {last.get('new_changed')}"
            else:
                second = f"{head} · 还没派生过"
            compat = self._project_compat(project) if source else {}
            span = str(compat.get("text") or "").strip()
            third = f"支持 {span}" if span else ""
            bed = project.get("bedrock_last") or {}
            if bed and not bed.get("cancelled"):
                piece = f"基岩 {bed.get('side') or '已转'} · {bed.get('converted', 0)} 组"
                third = f"{third} · {piece}" if third else piece
            item = QListWidgetItem(f"{name}\n{second}\n{third}")
            item.setData(Qt.UserRole, project.get("id"))
            # 自绘卡片右上角的状态点：有派生记录 = 绿点，没有 = 灰点
            item.setData(Qt.UserRole + 1, "done" if last else "idle")
            tip = f"{source}\n输出：{project.get('dest') or '（自动，同级目录）'}"
            # 卡片悬停就能看出这个包是给哪些 MC 版本准备的
            if source:
                span = str(compat.get("text") or "").strip()
                said = str(compat.get("said") or "").strip()
                if span:
                    tip += f"\n支持版本：{span}" + ("（包内自述）" if said else "（按格式号推断）")
                formats = str(compat.get("formats") or "").strip()
                if formats:
                    tip += f"\n适配格式：{formats}"
            item.setToolTip(tip)
            item.setTextAlignment(Qt.AlignHCenter | Qt.AlignTop)
            cover = project_cover(Path(source)) if source else None
            if cover is not None:
                image = render_thumb(cover, max(CARD_COVER_H, CARD_W - CARD_PAD * 2))
                if image is not None:
                    item.setIcon(QIcon(QPixmap.fromImage(image)))
            self.hub_list.addItem(item)
            shown += 1
        # 扫到的新版本信息只放内存，等切项目/关窗（save_project_state）时统一落盘
        total = len(self.store.projects)
        self.lbl_hub_count.setText(f"{shown} / {total} 个" if keyword else f"{total} 个")
        self.hub_stack.setCurrentIndex(0 if shown else 1)
        # 刷新后尽量保住刚才选中的那张卡，否则右侧上下文会在每次搜索/刷新后突然空掉
        keep = getattr(self, "_hub_side_pid", "")
        restored = False
        if keep:
            for row in range(self.hub_list.count()):
                if str(self.hub_list.item(row).data(Qt.UserRole) or "") == keep:
                    self.hub_list.setCurrentRow(row)
                    restored = True
                    break
        if restored:
            project = self.store.get(keep)
            if project is not None:
                self._hub_side_fill(project)
        else:
            self.hub_list.setCurrentRow(-1)  # 不要一进来就有一张卡显示成"已选中"
            self._hub_side_clear()
        if not total:
            self.lbl_hub_empty.setText(
                "还没有项目\n点右上角「添加包」，选一个母包目录就会在这里生成一张卡片"
            )
        elif not shown:
            self.lbl_hub_empty.setText("没有匹配的项目\n换个关键词，或清空搜索框")

    def show_hub(self) -> None:
        if self.project is not None:
            self.save_project_state()
        self.refresh_hub()
        self.stack.setCurrentIndex(0)
        self._sync_header()
        self.setWindowTitle("MatogeDerive · 多分辨率转化")

    def _ensure_project(self) -> bool:
        """进操作页前的兜底：没有当前项目就自动接上次的（没有就取唯一/第一个）。

        这样「打开软件 → 直接点尺寸转化/版本转化」能一把过去，
        不用先在项目页点开一张卡。
        """
        if self.project:
            return True
        candidate = self.store.get(str(self.app_settings.get("last_project") or ""))
        if candidate is None and self.store.projects:
            candidate = self.store.projects[0]
        if candidate is None:
            return False
        self.open_project(candidate)
        return True

    def show_derive(self) -> None:
        """切到「尺寸转化」页（= 当前项目的派生界面）。"""
        if not self._ensure_project():
            self.statusBar().showMessage(
                "还没有项目：点右上角「添加包」选一个母包目录，就能进尺寸转化", 6000)
            self.show_hub()
            return
        self.stack.setCurrentIndex(1)
        self._sync_header()

    def show_migrate(self) -> None:
        """切到「版本转化」页，并把当前项目的源包同步进去。"""
        if not self._ensure_project():
            self.statusBar().showMessage(
                "还没有项目：点右上角「添加包」选一个母包目录，就能进版本转化", 6000)
            self.show_hub()
            return
        src = str((self.project or {}).get("source") or self.edit_source.text().strip())
        self.migrate_panel.set_source(src)
        base = self._migrate_base()
        self.migrate_panel.set_home(str(base) if base is not None else "")
        self.stack.setCurrentIndex(2)
        self._sync_header()

    def _hub_activated(self, item: QListWidgetItem) -> None:
        pid = item.data(Qt.UserRole)
        project = self.store.get(str(pid)) if pid else None
        if project:
            self.open_project(project)

    def _hub_menu(self, pos) -> None:
        item = self.hub_list.itemAt(pos)
        if item is None:
            return
        pid = str(item.data(Qt.UserRole) or "")
        project = self.store.get(pid)
        if not project:
            return
        menu = QMenu(self)
        act_open = menu.addAction("打开项目")
        act_rename = menu.addAction("重命名…")
        act_folder = menu.addAction("打开源包目录")
        menu.addSeparator()
        act_remove = menu.addAction("从列表移除（不删文件）")
        chosen = menu.exec(self.hub_list.viewport().mapToGlobal(pos))
        if chosen == act_open:
            self.open_project(project)
        elif chosen == act_rename:
            self.rename_project(project)
        elif chosen == act_folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(project.get("source"))))
        elif chosen == act_remove:
            self.remove_project(project)

    def rename_project(self, project: dict) -> None:
        name, ok = QInputDialog.getText(self, "重命名项目", "项目名：", text=str(project.get("name") or ""))
        if ok and name.strip():
            project["name"] = name.strip()
            self.store.update(project)
            self.refresh_hub()
            if self.project and self.project.get("id") == project.get("id"):
                self.lbl_project.setText(project["name"])
                self.setWindowTitle(f"MatogeDerive · {project['name']}")

    def remove_project(self, project: dict) -> None:
        answer = QMessageBox.question(
            self,
            "从列表移除",
            f"只从项目列表移除「{project.get('name')}」，不会删除源包、派生包和清单。继续？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self.store.remove(str(project.get("id")))
        if self.project and self.project.get("id") == project.get("id"):
            self.project = None
        self.show_hub()

    def add_project(self) -> None:
        start = str(DEFAULT_SOURCE.parent) if DEFAULT_SOURCE.parent.is_dir() else str(Path.home())
        path = QFileDialog.getExistingDirectory(self, "选择一个资源包目录（作为项目）", start)
        if not path:
            return
        source = Path(path)
        if not (source / "assets" / "minecraft").is_dir():
            answer = QMessageBox.question(
                self,
                "看起来不是资源包",
                "这个目录里没有 assets/minecraft，可能不是资源包。仍然添加？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
        self._create_project_from_dir(source)

    def import_zip(self) -> None:
        """导入 zip 形式的资源包：解压到项目文件夹，再按解出来的目录建项目。"""
        start = str(DEFAULT_SOURCE.parent) if DEFAULT_SOURCE.parent.is_dir() else str(Path.home())
        path, _ = QFileDialog.getOpenFileName(
            self, "选择一个资源包 zip", start, "资源包 zip (*.zip);;所有文件 (*.*)"
        )
        if not path:
            return
        self._open_zip_import(Path(path))

    def _open_zip_import(self, zip_path: Path) -> None:
        """带对话框的 zip 导入（「导入 zip」按钮与拖拽共用同一条路）。"""
        zip_path = Path(zip_path)
        if not packi.is_archive(zip_path):
            QMessageBox.warning(self, "不是 zip", f"「{zip_path.name}」不是 .zip 文件。")
            return
        # 默认导入位置：默认保存地址\<zip名>（默认保存地址留空 = 软件目录\项目）
        raw_root = str(self.app_settings.get("default_project_root") or "").strip()
        root = sset.effective_project_root(raw_root)
        target = packi.default_project_dir(zip_path, root)
        if raw_root:
            hint = f"设置 → 保存位置 → 默认保存地址（{root}）"
        else:
            hint = f"默认保存地址（跟随软件目录：{root}）"
        dialog = ZipImportDialog(
            self, zip_path, target, source_hint=hint, has_default_root=True
        )
        if dialog.exec() != QDialog.Accepted:
            return
        info = dialog.info or {}
        pack_root = info.get("pack_root")
        if not pack_root:
            return
        # 顺手把「导入到」的上一级记成默认保存地址，下次导入/新建项目都按它走
        if dialog.remember_as_default:
            self._remember_import_root(dialog.import_target())
        self._create_project_from_dir(Path(pack_root), folder=Path(info.get("project_dir") or ""))

    def _remember_import_root(self, chosen: Path) -> None:
        """把导入目录对应的「默认保存地址」记下来（设置 → 保存位置）。

        导入目录形如 `<默认保存地址>\\源包\\<包名>`，所以要往上退到 `源包` 的上一层；
        手动改成别的结构时，退到上一级。
        """
        chosen = Path(chosen)
        if not chosen.name:
            chosen = chosen.parent
        parent = chosen.parent
        if parent.name == "源包" and parent.parent.name:
            parent = parent.parent
        if not str(parent) or str(parent) == ".":
            return
        self.app_settings.set("default_project_root", str(parent))
        self.append_log(f"默认保存地址已记为：{parent}")

    # ------------------------------------------------------------ 拖拽导入
    @staticmethod
    def _drop_paths(mime) -> list[Path]:
        """从拖放数据里取出本机路径（http/文本一律不要）。"""
        if mime is None or not mime.hasUrls():
            return []
        paths: list[Path] = []
        for url in mime.urls():
            if url.isLocalFile():
                paths.append(Path(url.toLocalFile()))
        return paths

    @staticmethod
    def _drop_candidate(path: Path) -> bool:
        """这个路径值不值得接：zip，或者本身就是资源包目录（含 assets/minecraft）。

        只看一层，不在 dragEnter 里递归扫盘——拖动时这个函数会被反复调用。
        """
        try:
            if path.is_file():
                return packi.is_archive(path)
            if not path.is_dir():
                return False
            if (path / "assets" / "minecraft").is_dir():
                return True
            # 常见情况：拖进来的是「外层文件夹」，包里那层在里面
            for child in list(path.iterdir())[:40]:
                try:
                    if child.is_dir() and (child / "assets" / "minecraft").is_dir():
                        return True
                except OSError:
                    continue
        except OSError:
            return False
        return False

    def dragEnterEvent(self, event) -> None:  # noqa: N802 — Qt 命名
        paths = [p for p in self._drop_paths(event.mimeData()) if self._drop_candidate(p)]
        if paths:
            event.acceptProposedAction()
            self.statusBar().showMessage(f"松手导入：{paths[0].name}")
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:  # noqa: N802 — Qt 命名
        if any(self._drop_candidate(p) for p in self._drop_paths(event.mimeData())):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event) -> None:  # noqa: N802 — Qt 命名
        self.statusBar().showMessage("")
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802 — Qt 命名
        paths = [p for p in self._drop_paths(event.mimeData()) if self._drop_candidate(p)]
        if not paths:
            event.ignore()
            return
        event.acceptProposedAction()
        self.statusBar().showMessage("")
        first = paths[0]
        if len(paths) > 1:
            self.append_log(f"拖进来 {len(paths)} 个，先处理第一个：{first.name}", "warn")
        if first.is_file():
            self._open_zip_import(first)
            return
        # 目录：自己就是包根，或者外面套了一层
        pack_root = first
        if not (first / "assets" / "minecraft").is_dir():
            for child in list(first.iterdir())[:40]:
                if child.is_dir() and (child / "assets" / "minecraft").is_dir():
                    pack_root = child
                    break
        self._create_project_from_dir(pack_root)

    def _create_project_from_dir(self, source: Path, folder: Path | None = None) -> None:
        """按一个目录建项目（目录添加与 zip 导入共用）。"""
        existing = self.store.find_by_source(source)
        if existing:
            QMessageBox.information(self, "已存在", f"这个包已经在项目列表里：「{existing.get('name')}」")
            self.open_project(existing)
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            resolution = spr.detect_source_resolution(source)
        except Exception:  # noqa: BLE001 — 识别失败也允许先建项目
            resolution = 0
        finally:
            QApplication.restoreOverrideCursor()
        # 新项目按「设置 → 新项目默认」起手（目标、元数据、默认不缩放规则）
        project = self.store.add(source, source_resolution=resolution, **self.app_settings.template())
        if folder is not None and str(folder):
            project["folder"] = str(folder)
            self.store.update(project)
        else:
            # 默认保存地址（留空 = 软件目录\项目）下按项目名建文件夹
            root = self.app_settings.project_root()
            if root:
                project["folder"] = str(Path(root) / str(project.get("name") or source.name))
                self.store.update(project)
        self.open_project(project)

    # ------------------------------------------------------------ detail
    def _build_detail_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("detailPage")
        page.setAttribute(Qt.WA_StyledBackground, True)
        self._add_grain(page)
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        body = QWidget()
        body.setObjectName("bodyCanvas")
        body.setAttribute(Qt.WA_StyledBackground, True)
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(16, 14, 16, 0)
        body_layout.setSpacing(0)
        outer.addWidget(body, 1)

        splitter = QSplitter(Qt.Horizontal)
        splitter.setObjectName("mainSplitter")
        splitter.setHandleWidth(10)
        body_layout.addWidget(splitter, 1)
        self.splitter = splitter

        splitter.addWidget(self._build_form())
        splitter.addWidget(self._build_results())
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([404, 780])

        outer.addWidget(self._build_action_bar())
        return page

    # ------------------------------------------------------------ migrate
    def _build_migrate_page(self) -> QWidget:
        """第三个窗口：版本转化。母包不动，产出目标版本能直接加载的镜像包。"""
        page = QWidget()
        page.setObjectName("migratePage")
        page.setAttribute(Qt.WA_StyledBackground, True)
        self._add_grain(page)
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        body = QWidget()
        body.setObjectName("bodyCanvas")
        body.setAttribute(Qt.WA_StyledBackground, True)
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(16, 14, 16, 14)
        body_layout.setSpacing(0)
        outer.addWidget(body, 1)

        self.migrate_panel = MigratePanel(body, self.settings)
        body_layout.addWidget(self.migrate_panel)
        return page

    def _build_bedrock_page(self) -> QWidget:
        """第四个窗口：基岩转换。同一份母版 → 基岩版灵动视效包 / .mcpack。"""
        page = QWidget()
        page.setObjectName("bedrockPage")
        page.setAttribute(Qt.WA_StyledBackground, True)
        self._add_grain(page)
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        body = QWidget()
        body.setObjectName("bodyCanvas")
        body.setAttribute(Qt.WA_StyledBackground, True)
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(16, 14, 16, 14)
        body_layout.setSpacing(0)
        outer.addWidget(body, 1)

        # 面板读的是 app_settings（SettingsStore）：早前误传了 QSettings，导致
        # 「基岩开发包目录 / 发布落点」这两个设置面板里永远读不到（异常被吞）
        self.bedrock_panel = BedrockPanel(body, self.app_settings)
        self.bedrock_panel.finished.connect(self._on_bedrock_done)
        self.bedrock_panel.options_changed.connect(self._on_bedrock_options)
        body_layout.addWidget(self.bedrock_panel)
        return page

    def _bedrock_home(self) -> Path | None:
        """基岩输出根：设置里的默认基岩转化地址 → 项目文件夹\\基岩转化。

        项目没填「项目文件夹」时别往源包目录里塞东西（源包是只读母版），
        退回项目那一层：<项目文件夹根>\\<项目名>\\基岩转化。
        """
        configured = str(self.app_settings.get("default_bedrock") or "").strip()
        if configured:
            return Path(configured)
        src_text = str((self.project or {}).get("source") or self.edit_source.text().strip() or "")
        folder = str((self.project or {}).get("folder") or self.edit_folder.text().strip() or "")
        src = Path(src_text) if src_text else None
        if folder:
            f = Path(folder)
            # 早前 zip 导入把「项目文件夹」记成了源包目录本身；
            # 那种记录不能拿来做输出根，否则基岩产物会写进母版包里
            inside = src is not None and (f == src or f == src.parent)
            if not inside:
                return f / "基岩转化"
        if src is None:
            return None
        # zip 导入的包落在 <根>\源包\<包名>，往上退两层才是项目这一层
        if src.parent.name == "源包":
            return src.parent.parent / "基岩转化"
        return src.parent / "基岩转化"

    def show_bedrock(self) -> None:
        """切到「基岩转换」页，并把当前项目塞进去。"""
        if not self._ensure_project():
            self.statusBar().showMessage(
                "还没有项目：点右上角「添加包」选一个母包目录，就能进基岩转换", 6000)
            self.show_hub()
            return
        project = self.project or {}
        src = str(project.get("source") or self.edit_source.text().strip())
        self.bedrock_panel.set_source(src)
        home = self._bedrock_home()
        self.bedrock_panel.set_home(str(home) if home is not None else "")
        self.bedrock_panel.set_presets(self._bedrock_presets())
        folder = str(project.get("folder") or "")
        self.bedrock_panel.set_project_dir(folder or (str(Path(src).parent) if src else ""))
        # 这个项目上次用的换算口径（金属判定 / 自发光 / SSS / 法线 / 尺寸）原样还原
        self.bedrock_panel.apply_options(project.get("bedrock_opt") or {})
        # 上次的输出目录（用户手改过的那个）优先
        last_out = str(project.get("bedrock_out") or "").strip()
        if last_out:
            self.bedrock_panel.edit_out.setText(last_out)
            self.bedrock_panel._auto_out = last_out
        self.stack.setCurrentIndex(3)
        self._sync_header()

    def _bedrock_presets(self) -> list[str]:
        """现成源包：母版 + 本项目已派生的尺寸包 + 迁移版本包。"""
        src = str((self.project or {}).get("source") or self.edit_source.text().strip() or "")
        items = [src] if src else []
        home = self._bedrock_home()
        root = home.parent if home is not None else None
        if root is not None:
            for sub in ("尺寸转化", "版本转化"):
                folder = root / sub
                if not folder.is_dir():
                    continue
                for path in sorted(folder.iterdir()):
                    try:
                        if path.is_dir() and (path / "assets" / "minecraft").is_dir():
                            items.append(str(path))
                    except OSError:
                        continue
        seen: set[str] = set()
        return [x for x in items if not (x in seen or seen.add(x))]

    def _on_bedrock_done(self, info: dict) -> None:
        """转换结束：写项目记录、落审计、刷新卡片摘要。"""
        project = self.project or {}
        out_dir = str(info.get("out_dir") or "")
        project["bedrock_out"] = out_dir
        project["bedrock_last"] = {
            "at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "converted": int(info.get("converted") or 0),
            "with_normal": int(info.get("with_normal") or 0),
            "skipped": int(info.get("skipped") or 0),
            "failures": len(info.get("failures") or []),
            "side": _pack_side_label(out_dir),
            "cancelled": bool(info.get("cancelled")),
        }
        try:
            self.store.update(project)
        except Exception:  # noqa: BLE001 — 记录写不进去也不能让界面崩
            pass
        if info.get("ok") and not info.get("cancelled"):
            diag.audit("bedrock.done", out=out_dir, converted=info.get("converted"),
                       with_normal=info.get("with_normal"), skipped=info.get("skipped"),
                       failures=len(info.get("failures") or []), elapsed=info.get("elapsed"))
            self.lbl_status.setText(f"基岩转换完成 · {info.get('converted')} 组")
        elif info.get("cancelled"):
            diag.audit("bedrock.stop", out=out_dir, converted=info.get("converted"))
        else:
            diag.audit("bedrock.fail", out=out_dir, failures=(info.get("failures") or [])[:3])
            self.lbl_status.setText("基岩转换失败")
        self._compat_dirty = True
        self.refresh_hub()

    def _on_bedrock_options(self, opts: dict) -> None:
        """把「基岩转换」页的换算口径记到当前项目上（不受打开顺序影响，改一次记一次）。"""
        project = self.project
        if not project or not isinstance(opts, dict) or not opts:
            return
        if project.get("bedrock_opt") == opts:
            return
        project["bedrock_opt"] = dict(opts)
        try:
            self.store.update(project)
        except Exception:  # noqa: BLE001 — 记录写不进去不影响转换
            pass

    def open_project(self, project: dict) -> None:
        """把项目配置灌进界面并切到详情页。"""
        if self.project is not None and self.project.get("id") != project.get("id"):
            self.save_project_state()
        self.project = project
        self.lbl_project.setText(str(project.get("name") or ""))
        self.lbl_project_src.setText(str(project.get("source") or ""))
        self.setWindowTitle(f"MatogeDerive · {project.get('name')}")
        # 记住「上次打开的项目」，供设置里的「启动时直接打开上次的项目」
        self.app_settings.set("last_project", str(project.get("id") or ""))
        self._apply_project(project)
        self.stack.setCurrentIndex(1)
        self._sync_header()
        self.detect_source()

    def _apply_project(self, project: dict) -> None:
        put_path(self.edit_source, str(project.get("source") or ""))
        put_path(self.edit_dest, str(project.get("dest") or ""))
        put_path(self.edit_folder, str(project.get("folder") or ""))
        self.spin_target.setValue(int(project.get("target") or 256))
        # 多档勾选要等识别出源分辨率后按 px 反推，先挂起，交给 _sync_target_buttons
        self._pending_targets = [int(x) for x in (project.get("targets") or []) if int(x) > 0]
        self.chk_force.setChecked(False)   # 危险开关不进项目，永远默认关
        self.chk_prune.setChecked(False)
        self.edit_brand.setText(str(project.get("brand") or "Matoge_Hibiki"))
        self.edit_version.setText(str(project.get("version") or "1.2"))
        self.edit_range.setText(str(project.get("range") or "1.14-26.3"))
        self.spin_pack_format.setValue(int(project.get("pack_format") or 15))
        self.spin_min.setValue(int(project.get("min_format") or 65))
        self.spin_max.setValue(int(project.get("max_format") or 97))
        self.clear_log()
        self.list_keep.clear()
        for rule in project.get("keep_rules") or []:
            self._append_keep_rule(str(rule), save=False)
        self._sync_keep_empty()
        self.lbl_status.setText("就绪 · 未派生")

    def save_project_state(self) -> None:
        """把界面上的配置写回当前项目（切项目、返回列表、关窗口时调）。"""
        if not self.project:
            return
        project = self.project
        project["source"] = self.edit_source.text().strip()
        project["dest"] = self.edit_dest.text().strip()
        project["folder"] = self.edit_folder.text().strip()
        project["target"] = self.spin_target.value()
        project["targets"] = self.collect_targets() or project.get("targets") or [project["target"]]
        project.pop("workers", None)   # 线程数与快路径归全局设置，项目里不留
        project.pop("fast", None)
        project["brand"] = self.edit_brand.text().strip()
        project["version"] = self.edit_version.text().strip()
        project["range"] = self.edit_range.text().strip()
        project["pack_format"] = self.spin_pack_format.value()
        project["min_format"] = self.spin_min.value()
        project["max_format"] = self.spin_max.value()
        project["keep_rules"] = self.keep_rules()
        if self.source_resolution:
            project["source_resolution"] = self.source_resolution
        # 源包换了就重算 id（id 是源路径的哈希），旧记录一并摘掉，避免两张卡指同一个包
        if project["source"]:
            new_id = pstore.project_id(Path(project["source"]))
            if new_id and new_id != project.get("id"):
                old_id = project.get("id")
                project["id"] = new_id
                self.store.projects = [p for p in self.store.projects if p.get("id") != old_id]
        self.store.update(project)
        # 卡片墙扫到的包版本信息跟着这次写盘一起落，不单独触发保存
        if self._compat_dirty:
            self.store.save()
            self._compat_dirty = False

    def _build_form(self) -> QWidget:
        """左栏：包与目标 / 不缩放 / 高级（折叠）。外面套滚动容器，
        否则 1000x700 时内容（824px）会被硬压到 590px。"""
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.setMinimumWidth(400)

        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 8, 0)
        layout.setSpacing(8)

        # 1 包与目标
        pack_box = QGroupBox("1. 包与目标")
        pack_layout = QVBoxLayout(pack_box)
        pack_layout.setSpacing(10)

        # 源包：字段名与操作放一行，输入框独占整行——横排「源 [窄框] 浏览 识别」
        # 会把 200 多字符的路径压到只剩几十像素，什么都看不见。
        src_head = QHBoxLayout()
        src_head.setSpacing(6)
        lbl_src = QLabel("源包目录")
        lbl_src.setObjectName("fieldLabel")
        src_head.addWidget(lbl_src)
        src_head.addStretch(1)
        btn_detect = QPushButton("重新识别")
        btn_detect.setObjectName("ghostButton")
        btn_detect.setFixedWidth(80)
        btn_browse_src = QPushButton("浏览…")
        btn_browse_src.setObjectName("ghostButton")
        btn_browse_src.setFixedWidth(64)
        src_head.addWidget(btn_detect)
        src_head.addWidget(btn_browse_src)
        pack_layout.addLayout(src_head)

        self.edit_source = QLineEdit()
        self.edit_source.setPlaceholderText(r"D:\...\Matoge_Hibiki 1024x ...")
        self.edit_source.setMinimumHeight(30)
        pack_layout.addWidget(self.edit_source)

        # 路径一变就重读 pack.mcmeta（轻，300ms 防抖），不用等点「识别」
        self._compat_timer = QTimer(self)
        self._compat_timer.setSingleShot(True)
        self._compat_timer.setInterval(300)
        self._compat_timer.timeout.connect(self._refresh_pack_compat)
        self.edit_source.textChanged.connect(lambda _text: self._compat_timer.start())

        self.lbl_source_info = QLabel("未识别")
        self.lbl_source_info.setObjectName("mutedLabel")
        self.lbl_source_info.setWordWrap(True)
        pack_layout.addWidget(self.lbl_source_info)

        # 这个包自己声明能适配哪些 MC 版本（读 pack.mcmeta），下面一行常驻显示
        self.lbl_pack_compat = QLabel("")
        self.lbl_pack_compat.setObjectName("mutedLabel")
        self.lbl_pack_compat.setWordWrap(True)
        self.lbl_pack_compat.setToolTip(
            "来源：源包里的 pack.mcmeta（pack_format / supported_formats / min_format-max_format）。\n"
            "「本机可加载」按本机已装版本 jar 里的真实格式号判定，不看目录名。"
        )
        pack_layout.addWidget(self.lbl_pack_compat)

        # 项目自己的文件夹：尺寸转化/版本转化的默认输出都落在它下面
        folder_row = QHBoxLayout()
        folder_row.setSpacing(6)
        lbl_folder = QLabel("项目文件夹")
        lbl_folder.setObjectName("fieldLabel")
        self.edit_folder = QLineEdit()
        self.edit_folder.setPlaceholderText("留空 = 沿用自动规则（输出在源包同级/发布目录）")
        self.edit_folder.setMinimumHeight(28)
        self.edit_folder.setToolTip(
            "这个项目自己的落地文件夹。填了以后：\n"
            "· 尺寸转化默认输出到 <项目文件夹>\\尺寸转化\n"
            "· 版本转化默认输出到 <项目文件夹>\\版本转化\n"
            "手填输出地址优先于它。目录不做提前创建，跑的时候才建。"
        )
        btn_folder = QPushButton("浏览…")
        btn_folder.setObjectName("ghostButton")
        btn_folder.setFixedWidth(64)
        btn_folder.clicked.connect(self._browse_project_folder)
        btn_folder_fill = QPushButton("默认")
        btn_folder_fill.setObjectName("ghostButton")
        btn_folder_fill.setFixedWidth(52)
        btn_folder_fill.setToolTip("按「设置 → 保存位置」的默认保存地址生成：<默认保存地址>\\<项目名>")
        btn_folder_fill.clicked.connect(self._apply_default_project_folder)
        folder_row.addWidget(lbl_folder)
        folder_row.addWidget(self.edit_folder, 1)
        folder_row.addWidget(btn_folder)
        folder_row.addWidget(btn_folder_fill)
        pack_layout.addLayout(folder_row)

        dst_head = QHBoxLayout()
        dst_head.setSpacing(6)
        lbl_dst = QLabel("输出目录（留空自动）")
        lbl_dst.setObjectName("fieldLabel")
        dst_head.addWidget(lbl_dst)
        dst_head.addStretch(1)
        btn_name = QPushButton("按目标命名")
        btn_name.setObjectName("ghostButton")
        btn_name.setFixedWidth(96)
        btn_browse_dst = QPushButton("浏览…")
        btn_browse_dst.setObjectName("ghostButton")
        btn_browse_dst.setFixedWidth(64)
        dst_head.addWidget(btn_name)
        dst_head.addWidget(btn_browse_dst)
        pack_layout.addLayout(dst_head)

        self.edit_dest = QLineEdit()
        self.edit_dest.setPlaceholderText("留空则自动：同级目录、1024x 换成目标 Mx")
        self.edit_dest.setMinimumHeight(30)
        pack_layout.addWidget(self.edit_dest)

        target_head = QLabel("2. 生成其他尺寸")
        target_head.setObjectName("fieldLabel")
        head_row = QHBoxLayout()
        head_row.setSpacing(8)
        head_row.addWidget(target_head)
        multi_hint = QLabel("相对源包分辨率 · 可多选 · 勾几个跑几档")
        multi_hint.setObjectName("mutedLabel")
        head_row.addWidget(multi_hint)
        head_row.addStretch(1)
        pack_layout.addLayout(head_row)

        trow = QHBoxLayout()
        trow.setSpacing(6)
        self.spin_target = QSpinBox()
        self.spin_target.setRange(spr.MIN_TARGET, 8192)
        self.spin_target.setSingleStep(32)
        self.spin_target.setValue(256)
        self.spin_target.setSuffix(" px")
        self.spin_target.setFixedWidth(112)
        self.spin_target.setMinimumHeight(30)
        self.spin_target.setToolTip(
            "手输任意档位（实验档）。勾了多个预设档时，这里只算主档：决定默认输出目录名与\n"
            "「1. 包与目标」里显示的目标值；实际会依次跑所有勾选档 + 这个值。"
        )
        trow.addWidget(self.spin_target)
        for label, div in (("1/2", 2), ("1/4", 4), ("1/8", 8), ("1/16", 16)):
            btn = QPushButton(label)
            btn.setObjectName("segButton")
            btn.setCheckable(True)
            btn.setFixedWidth(50)
            btn.setMinimumHeight(30)
            btn.setToolTip(f"源分辨率的 1/{div}（可多选：勾几个就一次跑几档）")
            btn.clicked.connect(lambda _=False, d=div: self.toggle_preset(d))
            trow.addWidget(btn)
            self.target_btns.append((div, btn))
        trow.addStretch(1)
        pack_layout.addLayout(trow)

        hint = QLabel("非 2 的幂档位（如 1024→384）属实验档：数据通道保证，锐度会有差异。")
        hint.setObjectName("mutedLabel")
        hint.setWordWrap(True)
        pack_layout.addWidget(hint)

        btn_browse_src.clicked.connect(self.pick_source)
        btn_detect.clicked.connect(self.detect_source)
        btn_browse_dst.clicked.connect(self.pick_dest)
        btn_name.clicked.connect(self.autofill_dest)
        layout.addWidget(pack_box)

        # 3 不缩放（原样拷贝）
        keep_box = QGroupBox("3. 不缩放（这些只拷贝、保持原分辨率）")
        keep_layout = QVBoxLayout(keep_box)
        keep_layout.setSpacing(6)
        self.list_keep = QListWidget()
        self.list_keep.setMaximumHeight(72)
        self.list_keep.setToolTip("双击可删除该条规则")
        self.lbl_keep_empty = QLabel("还没有自定义规则\n上面默认已豁免合成色图 / 环境 / 粒子")
        self.lbl_keep_empty.setObjectName("emptyState")
        self.lbl_keep_empty.setAlignment(Qt.AlignCenter)
        self.lbl_keep_empty.setWordWrap(True)
        self.lbl_keep_empty.setMaximumHeight(72)
        self.keep_stack = QStackedWidget()
        self.keep_stack.addWidget(self.list_keep)
        self.keep_stack.addWidget(self.lbl_keep_empty)
        self.keep_stack.setMaximumHeight(72)
        self.keep_stack.setCurrentIndex(1)
        keep_layout.addWidget(self.keep_stack)
        keep_row = QHBoxLayout()
        self.edit_keep = QLineEdit()
        self.edit_keep.setPlaceholderText("如 block/ 或 block/stone_bricks 或 *_top.png")
        btn_add_keep = QPushButton("添加")
        btn_add_keep.setFixedWidth(56)
        keep_row.addWidget(self.edit_keep, 1)
        keep_row.addWidget(btn_add_keep)
        keep_layout.addLayout(keep_row)
        keep_btn_row = QHBoxLayout()
        btn_keep_dir = QPushButton("选目录…")
        btn_keep_file = QPushButton("选贴图…")
        btn_keep_remove = QPushButton("移除")
        btn_keep_clear = QPushButton("清空")
        for btn in (btn_keep_dir, btn_keep_file, btn_keep_remove, btn_keep_clear):
            btn.setFixedWidth(76)
            keep_btn_row.addWidget(btn)
        keep_btn_row.addStretch(1)
        keep_layout.addLayout(keep_btn_row)
        keep_hint = QLabel(
            "默认已豁免合成色图/环境/粒子。目录加尾 / 为前缀，含 * 为通配，其余按相对路径子串匹配。"
        )
        keep_hint.setObjectName("hintLabel")
        keep_hint.setWordWrap(True)
        keep_layout.addWidget(keep_hint)
        btn_add_keep.clicked.connect(self.add_keep_from_edit)
        self.edit_keep.returnPressed.connect(self.add_keep_from_edit)
        btn_keep_dir.clicked.connect(self.pick_keep_dir)
        btn_keep_file.clicked.connect(self.pick_keep_file)
        btn_keep_remove.clicked.connect(self.remove_keep_rule)
        btn_keep_clear.clicked.connect(self.clear_keep_rules)
        self.list_keep.itemDoubleClicked.connect(lambda _item: self.remove_keep_rule())
        layout.addWidget(keep_box)

        # 4 高级（折叠）—— 线程数与快路径 2026-12-24 起归「设置 → 性能与磁盘」
        self.advanced = CollapsibleBox("4. 高级（元数据与危险操作）", expanded=False)
        advanced_layout = self.advanced.content_layout
        perf_note = QLabel("线程数与快路径在「设置 → 性能与磁盘」，对所有项目生效。")
        perf_note.setObjectName("hintLabel")
        perf_note.setWordWrap(True)
        advanced_layout.addWidget(perf_note)

        self.edit_brand = QLineEdit("Matoge_Hibiki")
        self.edit_version = QLineEdit("1.2")
        self.edit_range = QLineEdit("1.14-26.3")
        self.spin_pack_format = QSpinBox()
        self.spin_pack_format.setRange(1, 999)
        self.spin_pack_format.setValue(15)
        self.spin_min = QSpinBox()
        self.spin_min.setRange(1, 999)
        self.spin_min.setValue(65)
        self.spin_max = QSpinBox()
        self.spin_max.setRange(1, 999)
        self.spin_max.setValue(97)
        meta_form = QFormLayout()
        meta_form.setContentsMargins(0, 0, 0, 0)
        meta_form.addRow("品牌", self.edit_brand)
        meta_form.addRow("版本", self.edit_version)
        meta_form.addRow("支持范围", self.edit_range)
        fmt_row = QHBoxLayout()
        for label, widget in (("legacy", self.spin_pack_format), ("min", self.spin_min), ("max", self.spin_max)):
            fmt_row.addWidget(QLabel(label))
            fmt_row.addWidget(widget)
        fmt_wrap = QWidget()
        fmt_wrap.setLayout(fmt_row)
        meta_form.addRow("格式", fmt_wrap)
        advanced_layout.addLayout(meta_form)
        self.chk_force = QCheckBox("强制重建（忽略清单哈希，修历史污染用）")
        self.chk_prune = QCheckBox("删除源中已不存在的旧文件（--prune）")
        advanced_layout.addWidget(self.chk_force)
        advanced_layout.addWidget(self.chk_prune)
        layout.addWidget(self.advanced)

        layout.addStretch(1)
        scroll.setWidget(panel)
        return scroll

    def _build_action_bar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("actionBar")
        bar.setAttribute(Qt.WA_StyledBackground, True)
        layout = QVBoxLayout(bar)
        layout.setContentsMargins(20, 10, 20, 12)
        layout.setSpacing(8)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.btn_run = QPushButton("开始派生")
        self.btn_run.setObjectName("primaryButton")
        self.btn_run.setMinimumHeight(36)
        self.btn_run.setMinimumWidth(140)
        self.btn_open = QPushButton("打开输出目录")
        self.btn_open.setMinimumHeight(36)
        self.btn_open.setEnabled(False)
        self.btn_zip = QPushButton("打包成 zip")
        self.btn_zip.setMinimumHeight(36)
        self.btn_zip.setEnabled(False)
        self.btn_zip.setToolTip(
            "把输出目录打成 zip：zip 里最顶层就是 assets/ 与 pack.mcmeta，"
            "做好可以直接丢进游戏的 resourcepacks"
        )
        self.btn_stop = QPushButton("中止")
        self.btn_stop.setObjectName("dangerButton")
        self.btn_stop.setMinimumHeight(36)
        self.btn_stop.setFixedWidth(76)
        self.btn_stop.setEnabled(False)
        self.btn_stop.setToolTip("中止本轮派生：已提交的文件会跑完，未开始的直接取消；不写清单，下次重跑会补做")
        row.addWidget(self.btn_run)
        row.addWidget(self.btn_stop)
        row.addWidget(self.btn_open)
        row.addWidget(self.btn_zip)
        row.addStretch(1)
        self.lbl_status = QLabel("就绪")
        self.lbl_status.setObjectName("mutedLabel")
        row.addWidget(self.lbl_status)
        layout.addLayout(row)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setTextVisible(False)
        self.progress.setMaximumHeight(8)
        layout.addWidget(self.progress)

        self.btn_run.clicked.connect(self.run)
        self.btn_stop.clicked.connect(self.request_stop)
        self.btn_open.clicked.connect(self.open_destination)
        self.btn_zip.clicked.connect(self.pack_zip)
        return bar

    # ------------------------------------------------------------ theme
    def _sync_theme_button(self) -> None:
        # 按钮文字显示"将要切到的目标"，避免歧义；项目页与项目列表各有一个
        label = "浅色" if self._theme == "dark" else "深色"
        tip = "深浅色切换（会记住选择）"
        if getattr(self, "_theme_pref", "light") == "auto":
            now = "深色" if self._theme == "dark" else "浅色"
            tip = f"当前跟随系统（{now}）。点一下固定为{label}，之后不再跟随系统"
        for name in ("btn_theme", "btn_theme_hub"):
            button = getattr(self, name, None)
            if button is not None:
                button.setText(label)
                button.setToolTip(tip)

    # ------------------------------------------------------------ settings
    def open_about(self) -> None:
        """关于 / 官网：在软件里加载「材质领航」上的作者页，兼作介绍与发布入口。

        复用同一个实例：每次 new 一个 QWebEngineView 都要重新建渲染进程，
        反复开关会越来越慢。延迟 import 是让冷启动不必等浏览器内核。
        """
        from ui.about_dialog import AboutDialog

        if getattr(self, "_about_dialog", None) is None:
            self._about_dialog = AboutDialog(self)
        self._about_dialog.show()
        self._about_dialog.raise_()
        self._about_dialog.activateWindow()

    def open_account(self) -> None:
        """账号窗口：软件自己的账号界面，凭据来自「材质领航」的账号体系。

        默认走设备码授权（软件给 6 位码，网站确认放行），也支持邮箱密码直登；
        密码不落盘，只把站点签发的 token 存到 `account.json`。
        """
        from ui.account_dialog import AccountDialog

        if getattr(self, "_account_dialog", None) is None:
            dlg = AccountDialog(self, self._account_base)
            dlg.state_changed.connect(self._on_account_state)
            dlg.finished.connect(self._on_account_closed)
            self._account_dialog = dlg
        self._account_dialog.show()
        self._account_dialog.raise_()
        self._account_dialog.activateWindow()

    def _restore_account_label(self) -> None:
        """启动时用本机档案把顶栏写成昵称——纯读文件，不发任何网络请求。"""
        try:
            data = accstore.load()
            if not accstore.signed_in(data):
                return
            user = dict(data.get("user") or {})
            name = str(user.get("name") or user.get("nickname") or "")
            if name:
                self._on_account_state(name)
        except Exception:  # noqa: BLE001 — 档案坏了就当游客，不能拦着启动
            return

    def _on_account_state(self, who: str) -> None:
        """账号窗探到的身份回填顶栏：图标右下角绿点表示已登录，昵称进 tooltip。"""
        who = (who or "").strip()
        if not who or who == "游客":
            self.btn_account.setText("游客")
            self.btn_account.set_dot(False)
            self.btn_account.setToolTip("当前是游客：本地功能全可用，登录后可到官网投稿")
            return
        short = who if len(who) <= 6 else who[:6] + "…"
        self.btn_account.setText(short)
        self.btn_account.set_dot(True)
        self.btn_account.setToolTip(f"已登录「材质领航」：{who}")

    def _on_account_closed(self, _result: int = 0) -> None:
        """关窗只释放视图，登录态在磁盘上，下次打开还是登录状态。"""
        dlg = getattr(self, "_account_dialog", None)
        self._account_dialog = None
        if dlg is not None:
            dlg.deleteLater()

    def open_migrate(self) -> None:
        """旧名字留成别名：对外表现就是切到「版本转化」页。"""
        self.show_migrate()

    def open_settings(self) -> None:
        """全局设置对话框（Ctrl+,）。写盘在对话框里完成，这里只做生效提示。"""
        dialog = SettingsDialog(self, self.app_settings)
        if dialog.exec() != QDialog.Accepted:
            return
        self.statusBar().showMessage("设置已保存", 5000)
        self._sync_status_bar()
        workers = self.app_settings.get("workers") or "auto"
        fast = "开" if self.app_settings.get("fast") else "关"
        self.append_log(f"设置已保存：线程={workers} 快路径={fast}（对所有项目生效）")

    def set_theme(self, name: str) -> None:
        """name = light / dark / auto。auto 跟随系统，实际生效值放 _theme。"""
        name = name if name in ("light", "dark", "auto") else "auto"
        resolved = uitheme.resolve(name)
        self._theme_pref = name
        if resolved != self._theme:
            self._theme = resolved
            self.apply_theme()
            return
        # 实际值没变（比如 auto 解析出来跟当前一样），只更新偏好与按钮提示
        self.settings.setValue("theme", name)
        self._sync_theme_button()

    def toggle_theme(self) -> None:
        """顶栏那颗按钮：按当前实际值取反，并把偏好钉死（等于退出跟随系统）。"""
        self.set_theme("light" if self._theme == "dark" else "dark")

    def set_accent(self, accent: str) -> None:
        """换强调色：12 套预设或自定义 #rrggbb，只换 accent 一族令牌。"""
        if not (accent in uitheme.ACCENT_ORDER or uitheme.is_hex_color(accent)):
            accent = "blue"
        if accent == getattr(self, "_accent", None):
            return
        self._accent = accent
        self.apply_theme()

    def set_scheme(self, scheme: str) -> None:
        """换配色方案（界面灰阶）：冷灰 / 中性灰 / 暖米。顶栏品牌蓝与强调色不动。"""
        if scheme not in uitheme.SCHEME_ORDER:
            scheme = "cool"
        if scheme == getattr(self, "_scheme", None):
            return
        self._scheme = scheme
        self.apply_theme()

    def set_radius_scale(self, scale: str) -> None:
        """换圆角档：小 / 标准 / 大。五级语义圆角一起收放。"""
        if scale not in uitheme.RADIUS_ORDER:
            scale = "normal"
        if scale == getattr(self, "_radius_scale", None):
            return
        self._radius_scale = scale
        self.apply_theme()

    def set_font_scale(self, scale: str) -> None:
        """换字号档：小 / 标准 / 大。整份 QSS 的 font-size 与 min-height 一起缩放。"""
        if scale not in uitheme.FONT_ORDER:
            scale = "normal"
        if scale == getattr(self, "_font_scale", None):
            return
        self._font_scale = scale
        self.apply_theme()

    def set_density(self, scale: str) -> None:
        """换界面密度：紧凑 / 标准 / 宽松。只压内边距与最小高，不缩字号。"""
        if scale not in uitheme.DENSITY_ORDER:
            scale = "normal"
        if scale == getattr(self, "_density", None):
            return
        self._density = scale
        self.apply_theme()

    def set_backdrop(self, mode: str, opacity: int | None = None) -> None:
        """窗口背景：实色 / 半透明 / 系统磨砂。外观设置里改，立刻生效并记住。"""
        if mode not in bgfx.MODES:
            mode = bgfx.MODE_SOLID
        self._backdrop = mode
        if opacity is not None:
            try:
                self._opacity = max(70, min(100, int(opacity)))
            except (TypeError, ValueError):
                pass
        self.settings.setValue("ui/backdrop", self._backdrop)
        self.settings.setValue("ui/opacity", self._opacity)
        self.apply_theme()

    def showEvent(self, event) -> None:  # noqa: N802 — Qt 命名
        super().showEvent(event)
        # 有原生句柄之后才能上 DWM 材质；延后一拍，等窗口真的显示出来
        QTimer.singleShot(0, self._apply_backdrop)
        # 整窗圆角同样要等窗口上屏后再设（当场设不进 DWM），见 _apply_window_corners
        QTimer.singleShot(0, self._apply_window_corners)
        QTimer.singleShot(150, self._apply_window_corners)

    # ---------------------------------------------------------- 自定义背景图
    def _has_bg(self) -> bool:
        return bool(self._bg_image) and self._bg_pix is not None

    def _load_bg_image(self) -> None:
        """路径 → QPixmap。读不到就当没有（文件被删、不是图），不报错。"""
        self._bg_pix = None
        self._bg_scaled = None
        self._bg_key = ()
        if not self._bg_image:
            return
        path = Path(self._bg_image)
        if not path.is_file():
            return
        reader = QImageReader(str(path))
        reader.setAutoTransform(True)
        img = reader.read()
        if img.isNull():
            return
        self._bg_pix = QPixmap.fromImage(img)

    def _scaled_bg(self) -> QPixmap | None:
        """按窗口大小 cover 缩放，结果缓存（每帧重算大图会拖慢界面）。"""
        if self._bg_pix is None:
            return None
        size = self.size()
        if size.width() <= 0 or size.height() <= 0:
            return None
        key = (id(self._bg_pix), size.width(), size.height())
        if key == self._bg_key and self._bg_scaled is not None:
            return self._bg_scaled
        self._bg_scaled = self._bg_pix.scaled(
            size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        self._bg_key = key
        return self._bg_scaled

    def paintEvent(self, event) -> None:  # noqa: N802 — Qt 命名
        """有背景图时由窗口自己画（QSS 的实色底在这之前已经画好，图盖在上面）。"""
        super().paintEvent(event)
        if not self._has_bg():
            return
        pix = self._scaled_bg()
        if pix is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        painter.drawPixmap((self.width() - pix.width()) // 2,
                           (self.height() - pix.height()) // 2, pix)
        if self._bg_dim:
            painter.fillRect(self.rect(),
                             QColor(0, 0, 0, int(255 * self._bg_dim / 100)))
        painter.end()

    def set_bg_image(self, path: str) -> None:
        """换背景图（空字符串 = 清掉）。立刻生效并记住。"""
        self._bg_image = str(path or "")
        self.settings.setValue("ui/bg_image", self._bg_image)
        self._load_bg_image()
        self.apply_theme()

    def set_bg_dim(self, value: int) -> None:
        """背景图遮罩：0 = 原图，90 = 几乎压黑。只重绘，不动样式表。"""
        try:
            self._bg_dim = max(0, min(90, int(value)))
        except (TypeError, ValueError):
            return
        self.settings.setValue("ui/bg_dim", self._bg_dim)
        self.update()

    @Slot()
    def _on_system_scheme(self, *_args) -> None:
        """系统换深浅色。只有偏好是「跟随系统」时才跟着变。"""
        if getattr(self, "_theme_pref", "light") != "auto":
            return
        resolved = uitheme.system_scheme()
        if resolved != self._theme:
            self._theme = resolved
            self.apply_theme()
        else:
            self._sync_theme_button()

    def _qss(self) -> str:
        """按当前主题 / 强调色 / 窗口背景算样式表。

        背景选了半透明或磨砂时，把内容区底色（canvas）降成半透明，
        卡片与文字不动——可读性不能跟着透明度一起掉。
        """
        alpha = 255
        if self._backdrop == bgfx.MODE_TRANSLUCENT:
            alpha = int(255 * self._opacity / 100)
        elif self._backdrop == bgfx.MODE_MICA:
            # 磨砂要透出桌面，canvas 得比半透明更淡；卡片和文字仍是不透明的
            alpha = 105
        return uitheme.qss(self._theme, self._accent, alpha, canvas_image=self._has_bg(),
                           scheme=self._scheme, radius=self._radius_scale,
                           font=self._font_scale, density=self._density)

    def _apply_backdrop(self) -> None:
        """把窗口背景效果落到真实窗口上（需要原生句柄，所以只在显示后调）。"""
        mode = bgfx.apply(self, self._backdrop, self._opacity)
        if mode != self._backdrop_live:
            self._backdrop_live = mode
            # 磨砂可能降级成半透明，这时样式表里的 canvas 透明度要按降级结果重算
            self.setStyleSheet(self._qss())

    def apply_theme(self) -> None:
        self.setStyleSheet(self._qss())
        self._sync_theme_button()
        # 关于页是独立窗口，样式不会自动跟着主窗走，要手动同步
        if getattr(self, "_about_dialog", None) is not None:
            self._about_dialog.setStyleSheet(self.styleSheet())
        if getattr(self, "_account_dialog", None) is not None:
            self._account_dialog.setStyleSheet(self.styleSheet())
        # 项目卡片是自绘的，颜色取的是令牌快照，切主题/换强调色都要换一份 delegate
        if getattr(self, "card_delegate", None) is not None:
            self.card_delegate.set_theme(self._theme, self._accent, self._scheme, self._radius_scale)
            self.hub_list.viewport().update()
        # 字号/密度会改文字宽度，顶栏该露哪些次要元素要重算一遍（否则副标题、
        # 搜索框会挤在一起）；控件还没建好时跳过
        if getattr(self, "lbl_hub_count", None) is not None:
            self._hdr_hint_on = None
            self._hdr_search_on = None
            self._sync_header()
        self.settings.setValue("theme", getattr(self, "_theme_pref", self._theme))
        self.settings.setValue("accent", self._accent)
        self.settings.setValue("ui/scheme", self._scheme)
        self.settings.setValue("ui/radius", self._radius_scale)
        self.settings.setValue("ui/font", self._font_scale)
        self.settings.setValue("ui/density", self._density)
        # 日志是富文本、颜色在插入时就固定了，切主题后按记录重排一遍
        if self.log_records:
            self.log.clear()
            colors = LOG_COLORS.get(self._theme, LOG_COLORS["light"])
            muted = "#7a8189" if self._theme == "light" else "#7c8794"
            for stamp, level, message in self.log_records:
                self.log.append(
                    f'<span style="color:{muted}">[{stamp}]</span> '
                    f'<span style="color:{colors.get(level, colors["info"])}">{escape(message)}</span>'
                )
            bar = self.log.verticalScrollBar()
            bar.setValue(bar.maximum())
        # 窗口已经显示时，改主题/背景要立刻落到真实窗口上（磨砂可能要降级）
        if self.isVisible():
            self._apply_backdrop()

    def _build_results(self) -> QWidget:
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_result_page(), "结果")
        self.tabs.addTab(self._build_preview_tab(), "预览")
        return self.tabs

    def _build_result_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(8)

        cards = QHBoxLayout()
        cards.setSpacing(8)
        self.metric_widgets: dict[str, QLabel] = {}
        for key, title in (
            ("changed", "新 / 改"),
            ("resized", "重采样"),
            ("kept", "原样保留"),
            ("elapsed", "耗时"),
        ):
            card, value = metric_card(title)
            self.metric_widgets[key] = value
            cards.addWidget(card, 1)
        layout.addLayout(cards)

        layout.addWidget(QLabel("本轮变更明细（最多 500 条）"))
        self.tbl_changes = QTableWidget(0, 3)
        self.tbl_changes.setHorizontalHeaderLabels(["变更文件", "原尺寸", "新尺寸"])
        self.tbl_changes.verticalHeader().setVisible(False)
        self.tbl_changes.horizontalHeader().setStretchLastSection(True)
        self.tbl_changes.setColumnWidth(0, 420)
        self.tbl_changes.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tbl_changes.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        # 空表用户只会看到一片白，叠一页空状态说明下一步该干什么
        self.lbl_tbl_empty = QLabel(
            "还没有跑过派生\n点左下角「开始派生」，这里会按文件列出本轮新增 / 重采样 / 原样保留的结果"
        )
        self.lbl_tbl_empty.setObjectName("emptyState")
        self.lbl_tbl_empty.setAlignment(Qt.AlignCenter)
        self.lbl_tbl_empty.setWordWrap(True)
        self.tbl_stack = QStackedWidget()
        self.tbl_stack.addWidget(self.tbl_changes)
        self.tbl_stack.addWidget(self.lbl_tbl_empty)
        self.tbl_stack.setCurrentIndex(1)
        layout.addWidget(self.tbl_stack, 3)

        self.params_box = CollapsibleBox("全部参数", expanded=False)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["项", "值"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 150)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.table.setMinimumHeight(150)
        self.params_box.content_layout.addWidget(self.table)
        layout.addWidget(self.params_box)

        self.log_box = CollapsibleBox("运行日志", expanded=False)
        self.log_box.content_layout.addWidget(self._build_log_panel())
        layout.addWidget(self.log_box)
        return page

    def _build_preview_tab(self) -> QWidget:
        """预览页里再分两个视图：单张对比 / 看板（按类型分类的缩略图墙）。"""
        self.preview_tabs = QTabWidget()
        self.preview_tabs.setObjectName("innerTabs")
        # 不用 documentMode：该模式下 tab 用系统调色板底色，深色主题会露出白条，
        # 关掉后与外壳 tab 共用同一套胶囊样式
        self.preview_tabs.setDocumentMode(False)
        self.preview_tabs.addTab(self._build_compare_tab(), "单张对比")
        self.gallery = GalleryPanel()
        self.gallery.activated.connect(self.on_gallery_activated)
        self.preview_tabs.addTab(self.gallery, "看板")
        self.preview_tabs.currentChanged.connect(self._on_preview_view_changed)
        return self.preview_tabs

    def _on_preview_view_changed(self, index: int) -> None:
        """切到看板时把正在对比的那张选中，省得自己在 928 张里再找一遍。"""
        if index != 1:
            return
        current = self.current_texture()
        if not current:
            return
        # 延后一帧：切 tab 的同一轮里 viewport 尺寸还是旧的，scrollToItem 会算错位置
        QTimer.singleShot(0, lambda rel=current: self._focus_in_gallery(rel))

    def _focus_in_gallery(self, rel: str) -> None:
        if self.gallery.focus_rel(rel):
            return
        # 当前那张不在这个分类里：把类型切过去再定位
        category = texture_category(rel)
        combo = self.gallery.combo_category
        found = combo.findData(category)
        if found >= 0 and combo.currentIndex() != found:
            combo.setCurrentIndex(found)
            self.gallery.focus_rel(rel)

    def _build_compare_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 6, 0, 0)
        layout.setSpacing(6)

        self.search_box = SearchBox("中英皆可：石头 / stone / 附魔台 / 橡木木板 / 玻璃板顶面")
        self.edit_search = self.search_box.edit_search
        self.lbl_search_info = self.search_box.lbl_info
        layout.addWidget(self.search_box)

        pick_row = QHBoxLayout()
        pick_row.addWidget(QLabel("贴图"))
        self.combo_texture = QComboBox()
        self.combo_texture.setMinimumWidth(340)
        self.combo_texture.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        btn_prev = QPushButton("上一张")
        btn_prev.setFixedWidth(72)
        btn_next = QPushButton("下一张")
        btn_next.setFixedWidth(72)
        btn_pick_file = QPushButton("选文件…")
        btn_pick_file.setFixedWidth(84)
        self.btn_keep_current = QPushButton("不缩放此张")
        self.btn_keep_current.setFixedWidth(96)
        self.btn_keep_current.setToolTip("把当前贴图/目录加入「不缩放」清单，下次派生原样拷贝")
        pick_row.addWidget(self.combo_texture, 1)
        pick_row.addWidget(btn_prev)
        pick_row.addWidget(btn_next)
        pick_row.addWidget(btn_pick_file)
        pick_row.addWidget(self.btn_keep_current)
        layout.addLayout(pick_row)

        chan_row = QHBoxLayout()
        chan_row.addWidget(QLabel("通道"))
        self.combo_channel = QComboBox()
        for label, _suffix in CHANNELS:
            self.combo_channel.addItem(label)
        chan_row.addWidget(self.combo_channel)
        self.lbl_preview_path = QLabel("—")
        self.lbl_preview_path.setObjectName("mutedLabel")
        self.lbl_preview_path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        chan_row.addWidget(self.lbl_preview_path, 1)
        layout.addLayout(chan_row)

        images = QHBoxLayout()
        images.setSpacing(10)
        self.lbl_preview_src, self.lbl_preview_src_size = self._image_column(images, "源")
        self.lbl_preview_out, self.lbl_preview_out_size = self._image_column(images, "派生产物")
        layout.addLayout(images)

        self.lbl_preview_note = QLabel(
            "同一张贴图上下对比，不做平铺。选「法线 _n」看 RGB 法线 + A 高度，选「光滑 _s」看 R 光滑 / G 金属 / A 发光。"
        )
        self.lbl_preview_note.setObjectName("mutedLabel")
        self.lbl_preview_note.setWordWrap(True)
        layout.addWidget(self.lbl_preview_note)
        layout.addStretch(1)

        btn_prev.clicked.connect(lambda: self.step_preview(-1))
        btn_next.clicked.connect(lambda: self.step_preview(1))
        btn_pick_file.clicked.connect(self.pick_preview_file)
        self.btn_keep_current.clicked.connect(self.keep_current_texture)
        self.edit_search.textChanged.connect(lambda _t: self.filter_textures())
        self.combo_texture.currentIndexChanged.connect(lambda _i: self.refresh_preview())
        self.combo_channel.currentIndexChanged.connect(lambda _i: self.refresh_preview())
        return page

    def _image_column(self, parent_layout: QHBoxLayout, title: str) -> tuple[QLabel, QLabel]:
        box = QWidget()
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 0, 0, 0)
        head = QLabel(title)
        font = QFont()
        font.setBold(True)
        head.setFont(font)
        head.setAlignment(Qt.AlignCenter)
        image = QLabel("—")
        image.setAlignment(Qt.AlignCenter)
        image.setMinimumSize(340, 320)
        image.setObjectName("imageWell")
        size_label = QLabel("")
        size_label.setAlignment(Qt.AlignCenter)
        size_label.setObjectName("imageCaption")
        column.addWidget(head)
        column.addWidget(image, 1)
        column.addWidget(size_label)
        parent_layout.addWidget(box, 1)
        return image, size_label

    def _build_log_panel(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(6)

        bar = QHBoxLayout()
        btn_export = QPushButton("导出日志…")
        btn_export.setFixedWidth(96)
        btn_clear = QPushButton("清空")
        btn_clear.setFixedWidth(64)
        btn_open_logs = QPushButton("打开日志目录")
        btn_open_logs.setFixedWidth(110)
        self.chk_follow = QCheckBox("跟随最新")
        self.chk_follow.setChecked(True)
        self.chk_detail = QCheckBox("记录每个变更文件")
        self.chk_detail.setChecked(True)
        bar.addWidget(btn_export)
        bar.addWidget(btn_clear)
        bar.addWidget(btn_open_logs)
        bar.addWidget(self.chk_follow)
        bar.addWidget(self.chk_detail)
        bar.addStretch(1)
        layout.addLayout(bar)

        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setLineWrapMode(QTextEdit.NoWrap)
        self.log.setMinimumHeight(150)
        font = QFont("Consolas")
        font.setStyleHint(QFont.Monospace)
        font.setPointSize(9)
        self.log.setFont(font)
        layout.addWidget(self.log, 1)

        btn_export.clicked.connect(self.export_log)
        btn_clear.clicked.connect(self.clear_log)
        btn_open_logs.clicked.connect(self.open_log_dir)
        return page

    # ------------------------------------------------------------ helpers
    def _start_detect_thread(self, pack: Path) -> None:
        self.detect_thread = QThread(self)
        self.detect_worker = DetectWorker(pack, self.keep_rules())
        self.detect_worker.moveToThread(self.detect_thread)
        self.detect_thread.started.connect(self.detect_worker.run)
        self.detect_worker.done.connect(self.on_detected)
        self.detect_worker.failed.connect(self.on_detect_failed)
        self.detect_worker.done.connect(self.detect_thread.quit)
        self.detect_worker.failed.connect(self.detect_thread.quit)
        self.detect_thread.start()

    def _refresh_pack_compat(self) -> None:
        """读源包 pack.mcmeta，先把格式区间显示出来；本机版本列表后台补上。"""
        source = self.edit_source.text().strip()
        if not source:
            self.lbl_pack_compat.setText("")
            return
        meta = packc.read_meta(source)
        self._compat_meta = meta
        self._render_pack_compat()

    def _render_pack_compat(self) -> None:
        meta = getattr(self, "_compat_meta", None) or {}
        if not meta:
            self.lbl_pack_compat.setText("")
            return
        versions = getattr(self, "_compat_versions", None)
        if not meta.get("ok"):
            self.lbl_pack_compat.setText("包适配：" + (meta.get("error") or "未识别"))
            return
        text = f"适配 {packc.version_span(meta)} ｜ 格式 {packc.format_text(meta)}"
        if versions is None:
            text += " ｜ 本机版本识别中…"
        else:
            yes, no = packc.matched_names(meta, versions)
            if yes or no:
                text += " ｜ 本机可加载：" + ("、".join(yes) if yes else "无")
                if no:
                    text += " ｜ 需先迁移：" + "、".join(no)
        self.lbl_pack_compat.setText(text)

    def _start_compat_scan(self) -> None:
        """只扫一次本机版本，扫到就缓存（2 分钟内复用）。"""
        if getattr(self, "_compat_versions", None) is not None:
            return
        thread = getattr(self, "compat_thread", None)
        if thread is not None and thread.isRunning():
            return
        self.compat_thread = QThread(self)
        self.compat_worker = CompatScanWorker()
        self.compat_worker.moveToThread(self.compat_thread)
        self.compat_thread.started.connect(self.compat_worker.run)
        self.compat_worker.done.connect(self._on_compat_versions)
        self.compat_worker.done.connect(self.compat_thread.quit)
        self.compat_thread.start()

    @Slot(list)
    def _on_compat_versions(self, items: list) -> None:
        self._compat_versions = list(items or [])
        self._render_pack_compat()

    def append_log(self, message: str, level: str = "info") -> None:
        colors = LOG_COLORS.get(self._theme, LOG_COLORS["light"])
        color = colors.get(level, colors["info"])
        stamp = time.strftime("%H:%M:%S")
        self.log_lines.append(f"[{stamp}] {message}")
        self.log_records.append((stamp, level, message))
        muted = "#7a8189" if self._theme == "light" else "#7c8794"
        self.log.append(
            f'<span style="color:{muted}">[{stamp}]</span> '
            f'<span style="color:{color}">{escape(message)}</span>'
        )
        if self.chk_follow.isChecked():
            bar = self.log.verticalScrollBar()
            bar.setValue(bar.maximum())
        if level in ("warn", "error"):
            self._log_alert += 1
            box = getattr(self, "log_box", None)
            if box is not None:
                box.btn_toggle.setText(f"  运行日志 · {self._log_alert} 条告警")
                if not box.btn_toggle.isChecked():
                    box.set_expanded(True)

    def clear_log(self) -> None:
        self.log.clear()
        self.log_lines.clear()
        self.log_records.clear()
        self._log_alert = 0
        box = getattr(self, "log_box", None)
        if box is not None:
            box.btn_toggle.setText("  运行日志")

    def export_log(self) -> None:
        if not self.log_lines:
            QMessageBox.information(self, "提示", "日志还是空的")
            return
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        default = LOG_DIR / f"derive_{time.strftime('%Y%m%d_%H%M%S')}.txt"
        path, _ = QFileDialog.getSaveFileName(self, "导出日志", str(default), "文本文件 (*.txt)")
        if not path:
            return
        Path(path).write_text("\n".join(self.log_lines) + "\n", encoding="utf-8")
        self.statusBar().showMessage(f"日志已导出：{path}")

    def diagnose_context(self) -> dict:
        """崩溃日志里要附带的界面状态。光有堆栈看不出当时在跑哪个包、哪一档。"""
        data = {
            "页面": "项目详情" if self.stack.currentIndex() == 1 else "项目列表",
            "源包": self.edit_source.text().strip(),
            "输出目录": self.edit_dest.text().strip(),
            "目标分辨率": self.collect_targets(),
            "品牌/版本": f"{self.edit_brand.text().strip()} {self.edit_version.text().strip()}",
            "格式": [self.spin_pack_format.value(), self.spin_min.value(), self.spin_max.value()],
            "正在派生": bool(getattr(self, "worker", None)),
            "主题": f"{self._theme}（偏好 {self._theme_pref}）· {self._accent}",
        }
        if self.project:
            data["项目"] = {"name": self.project.get("name"), "id": self.project.get("id")}
        return data

    def export_diagnose(self) -> None:
        """一键诊断包：环境 + 当前项目 + 界面状态 + 发布目录结构 + 最近日志 + 最近崩溃。"""
        diag.audit("diagnose.export")
        text = diag.build_report(
            project=dict(self.project) if self.project else None,
            extra={"界面": self.diagnose_context(), "日志目录": str(LOG_DIR),
                   "发布根": str(PUBLISH_ROOT)},
            tree_root=PUBLISH_ROOT,
        )
        path = diag.report_path()
        try:
            path.write_text(text, encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(self, "导出失败", f"写不了文件：{exc}")
            return
        QMessageBox.information(
            self, "诊断包已生成",
            f"{path}\n\n把它发给助手就能定位问题（里面有环境、项目配置、目录结构和最近日志）。",
        )
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def open_crash_log(self) -> None:
        """没有崩溃记录时明说「没有」，别打开一个空文件夹让人猜。"""
        files = []
        if LOG_DIR.is_dir():
            files = sorted(LOG_DIR.glob("crash_*.log"),
                           key=lambda p: p.stat().st_mtime, reverse=True)
        if not files:
            QMessageBox.information(
                self, "没有崩溃日志",
                "目前没捕获到崩溃。真出问题时会自动写 logs\\crash_*.log，"
                "里面有完整堆栈和当时的界面状态。",
            )
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(files[0])))

    def open_log_dir(self) -> None:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(LOG_DIR)))

    # ------------------------------------------------------------ actions
    def pick_source(self) -> None:
        start = self.edit_source.text().strip() or str(Path.home())
        path = QFileDialog.getExistingDirectory(self, "选择源包目录（母包）", start)
        if path:
            put_path(self.edit_source, path)
            self.detect_source()
            # 项目跟着源走：换源包就等于把这张卡片指向别的包
            if self.project is not None:
                self.save_project_state()
                self.lbl_project_src.setText(path)
                self.append_log("项目源包已切换到：" + path, "warn")

    def pick_dest(self) -> None:
        start = self.edit_dest.text().strip() or self.edit_source.text().strip() or str(Path.home())
        path = QFileDialog.getExistingDirectory(self, "选择子包输出目录", start)
        if path:
            put_path(self.edit_dest, path)

    def detect_source(self) -> None:
        text = self.edit_source.text().strip()
        if not text:
            self.lbl_source_info.setText("请选择源包目录")
            return
        pack = Path(text)
        if not pack.is_dir():
            self.lbl_source_info.setText("源目录不存在")
            return
        self.lbl_source_info.setText("正在识别源分辨率…")
        self.statusBar().showMessage("识别中…")
        self._start_detect_thread(pack)

    @Slot(int, int, list)
    def on_detected(self, resolution: int, count: int, rels: list) -> None:
        self.source_resolution = resolution
        self.pack_rels = list(rels)
        if resolution:
            self.lbl_source_info.setText(
                f"源分辨率 {resolution}px · 文件 {count} 个 · 贴图 {len(rels)} 张 · 可用目标 < {resolution}px"
            )
            self.spin_target.setMaximum(max(spr.MIN_TARGET, resolution - 1))
            if self.spin_target.value() >= resolution:
                self.spin_target.setValue(max(spr.MIN_TARGET, resolution // 2))
            self.statusBar().clearMessage()
        else:
            self.lbl_source_info.setText(f"未找到可缩放贴图（文件 {count} 个）")
        self.lbl_status.setText("源已识别 · 未派生")
        self._sync_target_buttons()
        if not self.edit_dest.text().strip():
            self.autofill_dest()
        self._refresh_pack_compat()
        self._start_compat_scan()
        self.reload_texture_list()
        self.save_project_state()

    @Slot(str)
    def on_detect_failed(self, message: str) -> None:
        self.lbl_source_info.setText("识别失败")
        self.statusBar().showMessage("识别失败")
        self.append_log("识别失败：" + message.replace("\n", " | "), "error")

    def px_for_divisor(self, divisor: int) -> int:
        """1/2 这类档位换算成像素；还没识别源分辨率时退回当前 spin 值。"""
        if not self.source_resolution:
            return self.spin_target.value()
        return max(spr.MIN_TARGET, self.source_resolution // divisor)

    def checked_divisors(self) -> list[int]:
        return [div for div, btn in self.target_btns if btn.isChecked()]

    def _sync_target_buttons(self) -> None:
        """勾选状态跟当前源分辨率对齐。

        优先级：项目里存过的 targets（按 px 反推档位）> 当前勾选 > spin 值挑最接近档。
        """
        if not self.source_resolution:
            return
        pending = getattr(self, "_pending_targets", None)
        if pending:
            self._pending_targets = None
            known = {div for div, _btn in self.target_btns}
            wanted = {max(1, round(self.source_resolution / px)) for px in pending}
            matched = wanted & known
            if matched:
                for div, btn in self.target_btns:
                    btn.setChecked(div in matched)
                # 主档（输出目录默认名、span 值）跟着项目存的 target，别跳到最小档
                preferred = (self.project or {}).get("target")
                self.spin_target.setValue(int(preferred) if preferred else min(pending))
        if not self.checked_divisors():
            target = self.spin_target.value()
            best = min(self.target_btns, key=lambda item: abs(self.px_for_divisor(item[0]) - target))[0]
            for div, btn in self.target_btns:
                btn.setChecked(div == best)
        self.sync_dest_hint()

    def toggle_preset(self, divisor: int) -> None:
        """档位按钮是多选：勾几个，一次派生就按顺序跑几档。

        至少留一个——全取消等于没有目标，所以刚点掉最后一个时把它勾回去。
        勾选变化后把 spin 拉到最小那档（最常用的档），主档决定默认输出目录名。
        """
        if not self.source_resolution:
            QMessageBox.information(self, "提示", "请先识别源包分辨率")
            for div, btn in self.target_btns:
                if div == divisor:
                    btn.setChecked(True)   # Qt 已经翻转了状态，这里翻回来
            return
        checked = self.checked_divisors()
        if not checked:
            for div, btn in self.target_btns:
                if div == divisor:
                    btn.setChecked(True)
            checked = [divisor]
        self.spin_target.setValue(min(self.px_for_divisor(d) for d in checked))
        self.sync_dest_hint()
        if len(checked) == 1:
            self.autofill_dest()   # 单档时输出目录跟着目标走，省一次点「按目标命名」

    def sync_dest_hint(self) -> None:
        """多档时输出目录按目标自动命名（一个目录装不下两档），输入框置灰。"""
        multi = len(self.checked_divisors()) > 1
        self.edit_dest.setEnabled(not multi)
        self.edit_dest.setPlaceholderText(
            "多档派生：每档按「源目录名里的 1024x 换成目标 Mx」自动命名"
            if multi
            else "留空则自动：同级目录、1024x 换成目标 Mx"
        )

    def preset(self, divisor: int) -> None:
        self.toggle_preset(divisor)

    def autofill_dest(self) -> None:
        text = self.edit_source.text().strip()
        if not text or not Path(text).is_dir():
            return
        src = Path(text)
        base = self._derive_base()
        if base is not None:
            # 有默认根时只借引擎的命名（1024x → 256x），父目录换成默认根
            put_path(self.edit_dest, str(base / spr.default_destination(src, self.spin_target.value()).name))
        else:
            put_path(self.edit_dest, str(spr.default_destination(src, self.spin_target.value())))

    # ------------------------------------------------------------ 默认保存位置
    def _explicit_project_folder(self) -> str:
        """用户/项目明确给的项目文件夹：界面手填 → 项目记录。不含按默认地址推断的。"""
        if hasattr(self, "edit_folder"):
            text = self.edit_folder.text().strip()
            if text:
                return text
        return str((self.project or {}).get("folder") or "").strip()

    def _project_folder(self) -> str:
        """当前生效的项目文件夹：界面手填 → 项目记录 → 默认保存地址 + 项目名。"""
        saved = self._explicit_project_folder()
        if saved:
            return saved
        root = self.app_settings.project_root()
        name = str((self.project or {}).get("name") or "").strip()
        if root and name:
            return str(Path(root) / name)
        return ""

    def _derive_base(self) -> Path | None:
        """尺寸转化的默认根：项目文件夹\\尺寸转化 → 设置里的默认尺寸转化地址 → 默认保存地址推出来的 → 无。"""
        folder = self._explicit_project_folder()
        if folder:
            return Path(folder) / "尺寸转化"
        base = str(self.app_settings.get("default_derive_out") or "").strip()
        if base:
            return Path(base)
        folder = self._project_folder()
        if folder:
            return Path(folder) / "尺寸转化"
        return None

    def _migrate_base(self) -> Path | None:
        """版本转化的默认根：项目文件夹\\版本转化 → 设置里的默认版本转化地址 → 默认保存地址推出来的 → 无。"""
        folder = self._explicit_project_folder()
        if folder:
            return Path(folder) / "版本转化"
        base = str(self.app_settings.get("default_migrate_out") or "").strip()
        if base:
            return Path(base)
        folder = self._project_folder()
        if folder:
            return Path(folder) / "版本转化"
        return None

    def _browse_project_folder(self) -> None:
        start = self.edit_folder.text().strip() or str(Path.home())
        path = QFileDialog.getExistingDirectory(self, "选择项目文件夹", start)
        if path:
            put_path(self.edit_folder, path)
            if not self.edit_dest.text().strip():
                self.autofill_dest()

    def _apply_default_project_folder(self) -> None:
        """按默认保存地址（留空 = 软件目录\\项目）生成 <默认保存地址>\\<项目名>。"""
        root = self.app_settings.project_root()
        if not root:
            QMessageBox.information(
                self,
                "还没设默认保存地址",
                "先到「设置 → 保存位置 → 默认保存地址」填一个目录，这个按钮才有东西可填。\n"
                "也可以直接点「浏览…」手选项目文件夹。",
            )
            return
        name = str((self.project or {}).get("name") or "").strip()
        if not name:
            name = Path(self.edit_source.text().strip() or "项目").name
        put_path(self.edit_folder, str(Path(root) / name))
        if not self.edit_dest.text().strip():
            self.autofill_dest()
        self.append_log(f"项目文件夹已按默认保存地址填好：{self.edit_folder.text().strip()}")

    # ------------------------------------------------------------ keep rules
    def keep_rules(self) -> list[str]:
        return [self.list_keep.item(i).text() for i in range(self.list_keep.count())]

    def _load_keep_rules(self) -> None:
        """从当前项目载入「不缩放」规则；没有项目时退回旧的全集文件（迁移用）。"""
        rules: list[str] = []
        if self.project is not None:
            rules = [str(r) for r in (self.project.get("keep_rules") or [])]
        elif KEEP_RULES_FILE.exists():
            try:
                data = json.loads(KEEP_RULES_FILE.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                data = {}
            raw = data.get("rules") if isinstance(data, dict) else data
            rules = [str(r) for r in (raw or [])]
        for rule in rules:
            self._append_keep_rule(rule, save=False)
        if self.list_keep.count():
            self.append_log(f"已载入 {self.list_keep.count()} 条「不缩放」规则（当前项目）")

    def _save_keep_rules(self) -> None:
        """规则跟着项目走。没有项目才写旧的全集文件（保持向后兼容）。"""
        if self.project is not None:
            self.project["keep_rules"] = self.keep_rules()
            self.store.update(self.project)
            return
        try:
            KEEP_RULES_FILE.write_text(
                json.dumps({"rules": self.keep_rules()}, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        except OSError as exc:
            self.append_log(f"保留规则保存失败：{exc}", "warn")

    def _append_keep_rule(self, rule: str, save: bool = True) -> bool:
        rule = rule.strip().replace("\\", "/")
        if not rule:
            return False
        existing = {r.lower() for r in self.keep_rules()}
        if rule.lower() in existing:
            self.statusBar().showMessage("规则已存在")
            return False
        self.list_keep.addItem(rule)
        self._sync_keep_empty()
        if save:
            self._save_keep_rules()
        return True

    def add_keep_from_edit(self) -> None:
        text = self.edit_keep.text().strip()
        if not text:
            return
        # 允许一次粘贴多条，逗号/分号/换行分隔
        parts = [p for chunk in text.replace("，", ",").replace(";", ",").split(",")
                 for p in chunk.splitlines()]
        added = sum(1 for part in parts if self._append_keep_rule(part))
        if added:
            self.edit_keep.clear()
            self.statusBar().showMessage(f"已添加 {added} 条不缩放规则")

    def _rel_for_keep(self, path: Path) -> str:
        """把用户选的路径转成相对源包的 posix 相对路径；不在源包内则原样给出。"""
        source_text = self.edit_source.text().strip()
        if source_text and Path(source_text).is_dir():
            try:
                return path.resolve().relative_to(Path(source_text).resolve()).as_posix()
            except ValueError:
                pass
        return path.as_posix()

    def pick_keep_dir(self) -> None:
        start = self.edit_source.text().strip() or str(HERE)
        path = QFileDialog.getExistingDirectory(self, "选择不缩放的目录（原样拷贝）", start)
        if not path:
            return
        rel = self._rel_for_keep(Path(path))
        if rel in {"", "."}:
            QMessageBox.information(self, "提示", "不能把整个源包设为不缩放")
            return
        self._append_keep_rule(rel.rstrip("/") + "/")
        self.statusBar().showMessage(f"已添加目录：{rel}/")

    def _channel_siblings(self, rel: str) -> list[str]:
        """同族通道：基色 + 源包里实际存在的 `_n` / `_s` / `_m`。

        只保留基色而不保留法线，派生包里会出现 1024 基色 + 256 法线，PBR 会错位，
        所以选一张就整族带上。
        """
        base = channel_family(rel)
        source_text = self.edit_source.text().strip()
        source = Path(source_text) if source_text and Path(source_text).is_dir() else None
        out = []
        for suffix in ("", "_n", "_s", "_m"):
            candidate = f"{base}{suffix}.png"
            if source is not None:
                if (source / candidate).exists():
                    out.append(candidate)
            elif suffix == "":
                out.append(candidate)
        return out or [rel]

    def pick_keep_file(self) -> None:
        rels = self.pack_rels or self._scan_rels()
        if not rels:
            QMessageBox.information(self, "提示", "请先识别源包，或确认源目录里有 PNG 贴图")
            return
        dialog = PickTextureDialog(self, rels)
        if dialog.exec() != QDialog.Accepted:
            return
        chosen = dialog.selected_rels()
        expanded = 0
        for rel in chosen:
            for item in self._channel_siblings(rel):
                if self._append_keep_rule(item, save=False):
                    expanded += 1
        if expanded:
            self._save_keep_rules()
        self.statusBar().showMessage(
            f"已加入 {len(chosen)} 张基色贴图，共 {expanded} 条规则（含同族通道）"
        )

    def _sync_keep_empty(self) -> None:
        """规则列表为空时显示说明页，避免左栏杵一个空白框。"""
        stack = getattr(self, "keep_stack", None)
        if stack is not None:
            stack.setCurrentIndex(0 if self.list_keep.count() else 1)

    def remove_keep_rule(self) -> None:
        row = self.list_keep.currentRow()
        if row < 0:
            return
        self.list_keep.takeItem(row)
        self._sync_keep_empty()
        self._save_keep_rules()

    def clear_keep_rules(self) -> None:
        if not self.list_keep.count():
            return
        if QMessageBox.question(self, "清空规则", "清空所有「不缩放」规则？") != QMessageBox.Yes:
            return
        self.list_keep.clear()
        self._sync_keep_empty()
        self._save_keep_rules()

    def keep_current_texture(self) -> None:
        rel = self.current_texture()
        if not rel:
            return
        added = 0
        for item in self._channel_siblings(rel):
            if self._append_keep_rule(item, save=False):
                added += 1
        if added:
            self._save_keep_rules()
            self.statusBar().showMessage(f"已加入不缩放：{channel_family(rel)}（含同族通道，共 {added} 条）")

    def _scan_rels(self) -> list[str]:
        text = self.edit_source.text().strip()
        if not text or not Path(text).is_dir():
            return []
        rels = [
            str(rel).replace("\\", "/")
            for rel, path in spr.iter_pack_files(Path(text))
            if path.suffix.lower() == ".png"
        ]
        self.pack_rels = sorted(rels)
        return self.pack_rels

    # ------------------------------------------------------------ preview list
    def _base_rels(self) -> list[str]:
        return [rel for rel in self.pack_rels if not rel.endswith(("_n.png", "_s.png", "_m.png"))]

    def current_texture(self) -> str:
        data = self.combo_texture.currentData()
        return data if isinstance(data, str) else ""

    def reload_texture_list(self) -> None:
        self.filter_textures(default="assets/minecraft/textures/block/stone.png")
        self.gallery.set_pack(
            Path(self.edit_source.text().strip()) if self.edit_source.text().strip() else None,
            self.pack_rels,
        )

    @Slot(str)
    def on_gallery_activated(self, rel: str) -> None:
        """看板双击：回到单张对比，清掉搜索/通道干扰再定位到这张。"""
        self.preview_tabs.setCurrentIndex(0)
        self.combo_channel.setCurrentIndex(0)
        if self.search_box.text():
            self.edit_search.blockSignals(True)
            self.edit_search.clear()
            self.edit_search.blockSignals(False)
        self.filter_textures(default=rel)
        self.set_current_texture(rel)

    def filter_textures(self, default: str | None = None) -> None:
        """搜索：中文名或英文名都算命中，多个关键词按空格切分后必须全部命中。"""
        bases = self._base_rels()
        matches = [rel for rel in bases if self.search_box.accepts(rel)]
        keep = self.current_texture() or default
        self._fill_combo(matches, keep)
        self.search_box.set_info(f"匹配 {len(matches)} / {len(bases)} 张")

    def _fill_combo(self, rels: list[str], keep: str | None = None) -> None:
        self.combo_texture.blockSignals(True)
        self.combo_texture.clear()
        for rel in rels:
            self.combo_texture.addItem(ti.display_label(rel), rel)
        self.combo_texture.blockSignals(False)
        if keep and keep in rels:
            self.set_current_texture(keep)
        elif rels:
            # 搜索时优先落到「最短显示名」的那条，通常是精确命中的基础贴图，
            # 而不是列表里第一个（例如搜 stone 先给黑石）。
            best = min(range(len(rels)), key=lambda i: len(self.combo_texture.itemText(i)))
            self.combo_texture.setCurrentIndex(best)
        self.refresh_preview()

    def set_current_texture(self, rel: str) -> None:
        index = self.combo_texture.findData(rel)
        if index < 0:
            return
        self.combo_texture.blockSignals(True)
        self.combo_texture.setCurrentIndex(index)
        self.combo_texture.blockSignals(False)
        self.refresh_preview()

    def step_preview(self, delta: int) -> None:
        count = self.combo_texture.count()
        if not count:
            return
        index = (self.combo_texture.currentIndex() + delta) % count
        self.combo_texture.setCurrentIndex(index)
        self.refresh_preview()

    def pick_preview_file(self) -> None:
        start = self.edit_source.text().strip() or str(Path.home())
        path, _ = QFileDialog.getOpenFileName(self, "选择要预览的贴图", start, "PNG (*.png)")
        if not path:
            return
        chosen = Path(path)
        source_root = Path(self.edit_source.text().strip() or ".")
        try:
            rel = str(chosen.relative_to(source_root)).replace("\\", "/")
        except ValueError:
            rel = chosen.name
        # 先把搜索框收窄到这一个文件，保证下拉里能选中它
        self.edit_search.setText(chosen.stem)
        self.set_current_texture(rel)

    def _channel_path(self, rel: str, suffix: str) -> str:
        if not suffix:
            return rel
        base = rel
        for existing in ("_n.png", "_s.png", "_m.png"):
            if base.endswith(existing):
                base = base[: -len(existing)] + ".png"
                break
        return base[: -len(".png")] + suffix + ".png" if base.endswith(".png") else base + suffix + ".png"

    def refresh_preview(self) -> None:
        rel = self.current_texture()
        suffix = CHANNELS[self.combo_channel.currentIndex()][1]
        if not rel:
            self.lbl_preview_path.setText("（没有匹配的贴图，换个关键词试试）")
            for label, size_label in (
                (self.lbl_preview_src, self.lbl_preview_src_size),
                (self.lbl_preview_out, self.lbl_preview_out_size),
            ):
                label.setPixmap(QPixmap())
                label.setText("—")
                size_label.setText("—")
            return
        rel_channel = self._channel_path(rel, suffix)
        zh = ti.zh_label(rel_channel)
        short = rel_channel.replace("assets/minecraft/textures/", "")
        self.lbl_preview_path.setText(f"{zh} · {short}" if zh else short)
        source_root = Path(self.edit_source.text().strip() or "")
        dest_text = self.last_destination or self.edit_dest.text().strip()
        dest_root = Path(dest_text) if dest_text else None
        self._set_image(
            self.lbl_preview_src, self.lbl_preview_src_size,
            source_root / rel_channel if str(source_root) else None,
        )
        if dest_root is None or not dest_root.exists():
            self.lbl_preview_out.setPixmap(QPixmap())
            self.lbl_preview_out.setText("（派生包还没生成）")
            self.lbl_preview_out_size.setText("—")
        else:
            self._set_image(
                self.lbl_preview_out, self.lbl_preview_out_size,
                dest_root / rel_channel,
            )

    def _set_image(self, label: QLabel, size_label: QLabel, path: Path | None) -> None:
        if path is None or not str(path) or not path.exists():
            label.setPixmap(QPixmap())
            label.setText("（无此文件）")
            size_label.setText("—")
            return
        pix = QPixmap(str(path))
        if pix.isNull():
            label.setPixmap(QPixmap())
            label.setText("（无法读取）")
            size_label.setText(path.name)
            return
        width, height = pix.width(), pix.height()
        label.setPixmap(pix.scaled(PREVIEW_MAX, Qt.KeepAspectRatio, Qt.FastTransformation))
        label.setText("")
        label.setToolTip(f"{path}\n{width}×{height}")
        size_label.setText(f"{width}×{height}")

    # ------------------------------------------------------------ run
    def collect_targets(self) -> list[int]:
        """要跑的档位 = 勾选的预设档 + spin 手输值，去重后从大到小。

        从大到小排：先出大档，用户在等小档的时候就已经能拿大档进游戏试了。
        """
        targets = {self.px_for_divisor(d) for d in self.checked_divisors()}
        targets.add(self.spin_target.value())
        return sorted(targets, reverse=True)

    def run(self) -> None:
        if self.thread and self.thread.isRunning():
            return
        source_text = self.edit_source.text().strip()
        if not source_text or not Path(source_text).is_dir():
            QMessageBox.critical(self, "源地址无效", "请选择存在的源包目录")
            return
        targets = self.collect_targets()
        for target in targets:
            if self.source_resolution and target >= self.source_resolution:
                QMessageBox.critical(
                    self,
                    "不会缩小",
                    f"目标 {target}px 不小于源分辨率 {self.source_resolution}px。\n"
                    "本工具不做放大，请选更小的目标。",
                )
                return
        source = Path(source_text)
        dest_text = self.edit_dest.text().strip()
        multi = len(targets) > 1
        # 多档时一个手填目录装不下（256 和 512 会互相覆盖），改由引擎按目标自动命名
        dest = None if multi else (Path(dest_text) if dest_text else None)
        if dest and dest.exists() and dest.resolve() == source.resolve():
            QMessageBox.critical(self, "输出地址冲突", "输出目录不能与源目录相同")
            return

        self.stop_event.clear()
        self._target_queue = list(targets)
        self._batch_total = len(targets)
        self._batch_stats = []

        self.btn_run.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.btn_open.setEnabled(False)
        self.btn_zip.setEnabled(False)
        self.progress.setValue(0)
        self.lbl_status.setText("派生中…")
        self.statusBar().showMessage("派生中…")
        self.clear_log()
        self.tbl_changes.setRowCount(0)
        self.lbl_tbl_empty.setText("派生进行中…\n完成后这里会按文件列出新增 / 重采样 / 原样保留的结果")
        self.tbl_stack.setCurrentIndex(1)
        self.append_log(
            f"开始派生 {source.name} → {'、'.join(f'{t}px' for t in targets)}"
            + (f"（共 {len(targets)} 档）" if multi else ""),
            "ok",
        )
        if multi:
            self.append_log("多档派生：输出目录按目标自动命名（手填输出目录在本轮忽略）", "warn")
        self._start_next_target()

    def _source_meta(self) -> tuple[dict | None, dict | None]:
        return read_source_meta(Path(self.edit_source.text().strip()))

    def _build_params(self, target: int) -> dict:
        dest_text = self.edit_dest.text().strip()
        multi = self._batch_total > 1
        dest = None if multi else (Path(dest_text) if dest_text else None)
        if multi:
            # 多档时界面那个输出框本就被忽略；有默认根的话按档各自落在它下面，
            # 目录名仍沿用引擎的 1024x→Mx 命名，各档互不覆盖
            base = self._derive_base()
            if base is not None:
                src_path = Path(self.edit_source.text().strip())
                dest = base / spr.default_destination(src_path, target).name

        pack_format = self.spin_pack_format.value()
        min_format = self.spin_min.value()
        max_format = self.spin_max.value()
        extra_desc = ""
        fmt, matoge = self._source_meta()
        if isinstance(fmt, dict):
            # 镜像的格式区间就是目标版本的区间，直接沿用，别用 15/65/97 覆盖回去
            if isinstance(fmt.get("pack_format"), int):
                pack_format = fmt["pack_format"]
            if isinstance(fmt.get("min"), int):
                min_format = fmt["min"]
            if isinstance(fmt.get("max"), int):
                max_format = fmt["max"]
        if matoge:
            tv = str(matoge.get("target_version") or "")
            if tv:
                extra_desc = f"§e[{tv} 迁移镜像派生]"

        return dict(
            source=Path(self.edit_source.text().strip()),
            destination=dest,
            max_size=target,
            manifest_path=None,
            brand=self.edit_brand.text().strip() or "Matoge_Hibiki",
            version=self.edit_version.text().strip() or "1.0",
            version_range=self.edit_range.text().strip() or "1.14-26.3",
            pack_format=pack_format,
            min_format=min_format,
            max_format=max_format,
            prune=self.chk_prune.isChecked(),
            force=self.chk_force.isChecked(),
            workers=self.app_settings.get("workers") or None,
            fast=bool(self.app_settings.get("fast", True)),
            detail=self.chk_detail.isChecked(),
            keep_rules=self.keep_rules() or None,
            should_stop=self.stop_event.is_set,
            extra_desc=extra_desc,
        )

    def _start_next_target(self) -> None:
        if not self._target_queue:
            return
        # 上一档的 QThread/Worker 还在收尾就先等它退出：直接换掉 self.thread 会让旧对象
        # 失去唯一引用，running 状态下被 GC 会崩进程。退出后也留一份引用，别让 Python 回收。
        old_thread = getattr(self, "thread", None)
        old_worker = getattr(self, "worker", None)
        if old_thread is not None and old_thread.isRunning():
            old_thread.wait(5000)
        if old_thread is not None:
            self._retired.append((old_thread, old_worker))
        target = self._target_queue.pop(0)
        params = self._build_params(target)
        diag.audit("derive.start", target=target, source=str(params["source"]),
                   dest=str(params["destination"] or ""), force=params["force"],
                   prune=params["prune"], keep=len(self.keep_rules()))
        index = self._batch_total - len(self._target_queue)
        if self._batch_total > 1:
            self.lbl_status.setText(f"派生中… 第 {index}/{self._batch_total} 档 {target}px")
        self.append_log(
            f"参数（{target}px）：force={params['force']} prune={params['prune']} "
            f"workers={params['workers'] or 'auto'} fast={params['fast']} "
            f"keep={len(self.keep_rules())} 条"
        )
        self.progress.setValue(0)
        self.thread = QThread(self)
        self.worker = SyncWorker(params)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.progress.connect(self.on_progress)
        self.worker.log.connect(self.append_log)
        self.worker.finished.connect(self.on_finished)
        self.worker.failed.connect(self.on_failed)
        self.worker.finished.connect(self.thread.quit)
        self.worker.failed.connect(self.thread.quit)
        self.thread.start()

    def request_stop(self) -> None:
        """中止：置位后引擎在下一个检查点停下，已提交的文件会跑完。"""
        if not (self.thread and self.thread.isRunning()):
            return
        self.stop_event.set()
        self._target_queue.clear()
        self.btn_stop.setEnabled(False)
        self.lbl_status.setText("正在中止…（已提交的文件会跑完）")
        self.append_log("已请求中止，等这一批文件写完…", "warn")
        diag.audit("derive.stop")

    @Slot(int, int, str, int)
    def on_progress(self, index: int, total: int, rel: str, new_files: int) -> None:
        self.progress.setValue(int(index / max(total, 1) * 100))
        self.lbl_status.setText(f"[{index}/{total}] 新/改 {new_files} · {rel}")

    @Slot(dict)
    def _set_metric(self, key: str, text: str, bad: bool = False) -> None:
        label = getattr(self, "metric_widgets", {}).get(key)
        if label is None:
            return
        label.setText(text)
        label.setProperty("bad", "true" if bad else "false")
        label.setProperty("empty", "false")
        style = label.style()
        style.unpolish(label)
        style.polish(label)

    def on_finished(self, stats: dict) -> None:
        """一档跑完：先更新结果页，再决定接着跑下一档还是收尾。

        多档是串行跑的（同一个 QThread 位置换新 worker），不用队列线程池——
        每档都要写各自的清单与 pack.mcmeta，并行反而互相踩。
        """
        self.progress.setValue(100)
        self.last_destination = stats.get("destination") or self.last_destination
        self.btn_open.setEnabled(bool(self.last_destination))
        self.btn_zip.setEnabled(bool(self.last_destination) and Path(self.last_destination).is_dir())
        self._batch_stats.append(stats)
        self._show_stats(stats)

        if stats.get("cancelled"):
            self._target_queue.clear()
            self.btn_run.setEnabled(True)
            self.btn_stop.setEnabled(False)
            self.lbl_status.setText(
                f"已中止：本轮处理 {stats.get('processed', 0)}/{stats.get('files_total', 0)} 个文件"
            )
            self.statusBar().showMessage("已中止")
            self.append_log("已中止：未写清单，下次重跑会补做剩余文件", "warn")
            self._autosave_log(stats)
            return

        # 每档结束都落一次项目摘要：卡片上显示「目标 px · 时间 · 新改几个」
        if self.project is not None:
            self.save_project_state()
            self.store.touch(self.project, stats)
        self._autosave_log(stats)

        if self._target_queue:
            self.lbl_status.setText(f"完成 {stats['target']}px，接着跑下一档…")
            self._start_next_target()
            return

        self.btn_run.setEnabled(True)
        self.btn_stop.setEnabled(False)
        if self._batch_total > 1:
            changed = sum(s.get("new_changed", 0) for s in self._batch_stats)
            spent = sum(s.get("elapsed_seconds", 0) or 0 for s in self._batch_stats)
            self.lbl_status.setText(f"完成 {self._batch_total} 档：共新/改 {changed} 个 · {spent:.1f}s")
            self.append_log(
                f"全部完成：{self._batch_total} 档，合计新/改 {changed} 个，总耗时 {spent:.1f}s", "ok"
            )
        else:
            self.lbl_status.setText(
                f"完成：新/改 {stats['new_changed']} 个 · {stats['elapsed_seconds']}s"
            )
        # 「派生完成后」的动作在设置里配，默认什么都不做；多档只在最后一档后触发
        if self.app_settings.get("after_run") == "open":
            self.open_destination()
        # 自动打包：一批里每个输出目录各压一个 zip（排在后面，不挡结果页）
        if self.app_settings.get("pack_zip"):
            self._auto_pack_after_run()

    def _show_stats(self, stats: dict) -> None:
        """结果页：4 张指标卡 + 变更表 + 全部参数。单档多档共用，显示的是当前这档。"""
        suspects = stats.get("suspect_animation") or []
        kept_total = stats["preserved_png"] + stats["skipped_already_small"]
        failures = len(stats.get("failures") or [])
        self._set_metric("changed", str(stats["new_changed"]))
        self._set_metric("resized", str(stats["resized_png"]))
        self._set_metric("kept", str(kept_total))
        self._set_metric("elapsed", f"{stats.get('elapsed_seconds')}s", bad=failures > 0)
        rows = [
            ("源", stats["source"]),
            ("输出", stats["destination"]),
            ("源分辨率", f"{stats['source_resolution']} px"),
            ("目标", f"{stats['target']} px"),
            ("缩放比", str(stats["scale_ratio"])),
            ("文件总数", str(stats["files_total"])),
            ("新 / 改", str(stats["new_changed"])),
            ("重采样 PNG", str(stats["resized_png"])),
            ("功能型原样", str(stats["preserved_png"])),
            ("其中自定义不缩放", str(stats.get("preserved_custom", 0))),
            ("非 PNG 复制", str(stats["copied_non_png"])),
            ("未变化", str(stats["unchanged"])),
            ("已达目标未缩", str(stats["skipped_already_small"])),
            ("同步后缺失", str(len(stats["missing_after_sync"]))),
            ("源中已无", f"{len(stats['absent_in_source'])}（{'已删除' if stats['pruned'] else '未删除'}）"),
            ("可疑动画竖条", f"{len(suspects)}（未缩放，需人工判定）"),
            ("超限贴图", str(len(stats.get("oversized") or []))),
            ("失败文件", str(len(stats.get("failures") or []))),
            ("线程 / 快路径", f"{stats.get('workers')} / {'开' if stats.get('fast') else '关'}"),
            ("耗时", f"{stats.get('elapsed_seconds')} s"),
            ("清单", stats["manifest"]),
        ]
        self.params_box.btn_toggle.setText(f"全部参数（{len(rows)} 项）")
        self.table.setRowCount(len(rows))
        for r, (key, value) in enumerate(rows):
            self.table.setItem(r, 0, QTableWidgetItem(key))
            self.table.setItem(r, 1, QTableWidgetItem(value))

        changes = stats.get("changes") or []
        self.tbl_changes.setRowCount(len(changes))
        for r, entry in enumerate(changes):
            self.tbl_changes.setItem(r, 0, QTableWidgetItem(entry["rel"]))
            self.tbl_changes.setItem(r, 1, QTableWidgetItem(entry["from"]))
            self.tbl_changes.setItem(r, 2, QTableWidgetItem(f"{entry['to']}  ({entry['kind']})"))
        # 没有变更（全量命中缓存）时给一句解释，而不是一张空表
        if changes:
            self.tbl_stack.setCurrentIndex(0)
        else:
            self.lbl_tbl_empty.setText("本轮没有新增或改动的文件\n清单哈希全部命中，派生目录已经是最新的")
            self.tbl_stack.setCurrentIndex(1)

        for item in suspects[:20]:
            self.append_log(f"可疑竖条（未缩放）：{item}", "warn")
        for item in (stats.get("failures") or [])[:20]:
            self.append_log(f"失败：{item}", "error")

        self.reload_texture_list()
        self.tabs.setCurrentIndex(0)

    @Slot(str)
    def on_failed(self, message: str) -> None:
        self._target_queue.clear()
        self._batch_stats.clear()
        self.btn_run.setEnabled(True)
        self.btn_stop.setEnabled(False)
        self.lbl_status.setText("失败")
        self.progress.setValue(0)
        self.statusBar().showMessage("失败")
        self.append_log("执行失败：" + message.replace("\n", " | "), "error")
        self._autosave_log(None)
        QMessageBox.critical(self, "派生失败", message.splitlines()[0][:300])

    def _autosave_log(self, stats: dict | None) -> None:
        if not self.log_lines:
            return
        if not self.app_settings.get("autosave_log", True):
            return
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            tag = f"{stats['target']}x" if stats else "failed"
            path = LOG_DIR / f"derive_{time.strftime('%Y%m%d_%H%M%S')}_{tag}.txt"
            path.write_text("\n".join(self.log_lines) + "\n", encoding="utf-8")
            self.append_log(f"日志已保存：{path}")
        except OSError as exc:
            self.append_log(f"日志保存失败：{exc}", "warn")

    # ------------------------------------------------------------ 打包 zip
    def pack_zip(self) -> None:
        """把当前输出目录打成 zip（手点入口）。"""
        target = self.last_destination or self.edit_dest.text().strip()
        if not target or not Path(target).is_dir():
            QMessageBox.information(self, "提示", "输出目录还不存在，先派生一次")
            return
        suggested = packo.default_zip_path(target)
        path, _ = QFileDialog.getSaveFileName(
            self, "打包成 zip", str(suggested), "资源包 zip (*.zip)"
        )
        if not path:
            return
        zip_path = Path(path)
        if zip_path.suffix.lower() != ".zip":
            zip_path = zip_path.with_suffix(".zip")
        self._start_pack(Path(target), zip_path, auto=False)

    def _start_pack(self, pack_dir: Path, zip_path: Path, auto: bool = False) -> None:
        """起一个后台线程打包；已有线程在跑就排队（多档自动打包会连着来）。"""
        if self._pack_thread is not None and self._pack_thread.isRunning():
            self._pack_queue.append((Path(pack_dir), Path(zip_path), auto))
            self.append_log(f"打包排队：{zip_path.name}（前一个还没压完）")
            return
        diag.audit("pack.zip.start", src=str(pack_dir), dst=str(zip_path), auto=auto)
        self._pack_auto = auto
        self._pack_thread = QThread(self)
        self._pack_worker = ZipPackWorker(pack_dir, zip_path)
        self._pack_worker.moveToThread(self._pack_thread)
        self._pack_thread.started.connect(self._pack_worker.run)
        self._pack_worker.progress.connect(self._on_pack_progress)
        self._pack_worker.done.connect(self._on_pack_done)
        self._pack_worker.done.connect(self._pack_thread.quit)
        self._pack_thread.start()
        self.btn_zip.setEnabled(False)
        self.btn_run.setEnabled(False)
        self.lbl_status.setText(f"打包中… {zip_path.name}")
        self.statusBar().showMessage(f"打包中：{zip_path.name}")
        if not auto:
            self.append_log(f"开始打包：{pack_dir.name} → {zip_path}")

    @Slot(int, int, str)
    def _on_pack_progress(self, index: int, total: int, rel: str) -> None:
        self.progress.setValue(int(index / max(total, 1) * 100))
        self.lbl_status.setText(f"打包中 [{index}/{total}] {rel}")

    @Slot(dict)
    def _on_pack_done(self, info: dict) -> None:
        auto = getattr(self, "_pack_auto", False)
        self.btn_zip.setEnabled(True)
        self.btn_run.setEnabled(True)
        zip_path = info.get("path")
        if info.get("ok"):
            size_mb = (info.get("bytes") or 0) / 1048576
            self.lbl_status.setText(
                f"已打包 {info.get('files')} 个文件 · {size_mb:.1f} MB · {info.get('seconds')}s"
            )
            self.statusBar().showMessage(f"已打包：{zip_path}")
            self.append_log(
                f"已打包：{zip_path}（{info.get('files')} 个文件，{size_mb:.1f} MB，"
                f"{info.get('seconds')}s）",
                "ok",
            )
            diag.audit("pack.zip.done", dst=str(zip_path), files=info.get("files"),
                       bytes=info.get("bytes"), seconds=info.get("seconds"))
            if not auto:
                answer = QMessageBox.question(
                    self,
                    "打包完成",
                    f"已生成：\n{zip_path}\n\n{info.get('files')} 个文件 · {size_mb:.1f} MB\n"
                    "（zip 顶层就是 assets/ 与 pack.mcmeta，可以直接丢进 resourcepacks）\n\n"
                    "打开所在文件夹？",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.Yes,
                )
                if answer == QMessageBox.Yes:
                    QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(zip_path).parent)))
        else:
            cancelled = bool(info.get("cancelled"))
            message = str(info.get("error") or "未知原因")
            self.lbl_status.setText("打包已取消" if cancelled else "打包失败")
            self.statusBar().showMessage("打包已取消" if cancelled else "打包失败")
            self.append_log(("打包已取消：" if cancelled else "打包失败：") + message,
                            "warn" if cancelled else "error")
            if not cancelled:
                diag.audit("pack.zip.fail", dst=str(zip_path), error=message[:400])
                QMessageBox.warning(self, "打包失败", message.splitlines()[0][:300])
        self.progress.setValue(0 if not (self.thread and self.thread.isRunning()) else self.progress.value())
        # 队列里还排着就接着压（多档自动打包）
        if self._pack_queue:
            nxt_dir, nxt_zip, nxt_auto = self._pack_queue.pop(0)
            QTimer.singleShot(0, lambda: self._start_pack(nxt_dir, nxt_zip, nxt_auto))

    def _auto_pack_after_run(self) -> None:
        """设置里开了「派生完成后自动打包」时，把这批的每个输出目录都压成 zip。"""
        dests: list[str] = []
        for stats in self._batch_stats:
            dest = stats.get("destination")
            if dest and Path(dest).is_dir():
                dests.append(dest)
        if not dests:
            dest = self.last_destination
            if dest and Path(dest).is_dir():
                dests.append(dest)
        for dest in dests:
            self._start_pack(Path(dest), packo.default_zip_path(dest), auto=True)

    # ------------------------------------------------------------ misc
    def _busy_running(self) -> bool:
        """派生或打包线程是否还在跑（关窗口前问一句的判据）。"""
        for name in ("thread", "_pack_thread"):
            thread = getattr(self, name, None)
            try:
                if thread is not None and thread.isRunning():
                    return True
            except RuntimeError:  # 底层对象已销毁
                continue
        panel = getattr(self, "bedrock_panel", None)
        try:
            if panel is not None and panel.is_busy():
                return True
        except RuntimeError:
            pass
        return False

    def open_destination(self) -> None:
        target = self.last_destination or self.edit_dest.text().strip()
        if not target or not Path(target).is_dir():
            QMessageBox.information(self, "提示", "输出目录还不存在")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(target))

    def closeEvent(self, event) -> None:  # noqa: N802 — Qt 命名
        # 派生 / 打包正在跑：先问一句（默认「不关」），避免手滑把跑了一半的活掐掉
        if self._busy_running():
            answer = QMessageBox.question(
                self,
                "还在跑",
                "派生（或打包）还没跑完。\n\n"
                "现在关窗口会请求中止：已经写完的文件保留，但本轮不会写清单，"
                "下次重跑会把没做完的补上。\n\n仍要关闭？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                event.ignore()
                return
            diag.audit("window.close.during_run")
            try:
                self.stop_event.set()
                self._target_queue.clear()
                self.lbl_status.setText("正在中止…（等这一批文件写完）")
                QApplication.processEvents()
            except Exception:  # noqa: BLE001 — 界面控件可能已经半销毁
                pass
            thread = self.thread
            if thread is not None:
                try:
                    if thread.isRunning() and not thread.wait(15000):
                        self.append_log("派生线程 15s 内没停下，仍然关闭窗口", "warn")
                except RuntimeError:
                    pass
            pack_thread = self._pack_thread
            if pack_thread is not None:
                try:
                    # 打包没有取消位，只能等它把 .part 写完；超时就留 .part（不会被当成成品 zip）
                    pack_thread.wait(8000)
                except RuntimeError:
                    pass
        # 版本转化页可能在跑 QProcess，先问一句再关（界面里取消就整个不关）
        panel = getattr(self, "migrate_panel", None)
        if panel is not None and not panel.can_close():
            event.ignore()
            return
        # 版本转化页起的版本扫描 QThread 和日志句柄要在这里收尾，
        # 否则解释器退出阶段会崩（退出码 0xC0000409）
        if panel is not None:
            try:
                panel.shutdown()
            except Exception:  # noqa: BLE001
                pass
        # 基岩转换页自己的线程：正在转就先问一句，然后收尾
        bed = getattr(self, "bedrock_panel", None)
        if bed is not None:
            try:
                if not bed.can_close():
                    event.ignore()
                    return
                bed.shutdown()
            except Exception:  # noqa: BLE001
                pass
        # 关窗口前把当前项目配置落盘，否则改了目标/输出位置下次打开就丢了
        try:
            self.save_project_state()
        except Exception:  # noqa: BLE001
            pass
        self._save_geometry()
        # 摘掉全局事件过滤器（无边框窗口的拖动/拉伸），免得 offscreen 测试里残留下一个窗口
        try:
            QApplication.instance().removeEventFilter(self)
        except Exception:  # noqa: BLE001
            pass
        # 识别线程是 QThread 起的，关窗口时它还在扫包会让解释器退出阶段崩，
        # 等它自己收尾（正常 1–2 秒）。派生线程不等：强杀会写坏派生包。
        try:
            if self.detect_thread is not None and self.detect_thread.isRunning():
                self.detect_thread.quit()
                self.detect_thread.wait(3000)
        except Exception:  # noqa: BLE001
            pass
        # 看板缩略图线程池是非守护线程，不等它收尾会让关窗口卡住。
        try:
            self.gallery._visible_timer.stop()
            self.gallery.loader.shutdown()
        except Exception:  # noqa: BLE001
            pass
        # 包适配的版本扫描线程同样要收干净
        try:
            self._compat_timer.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            if self.compat_thread is not None and self.compat_thread.isRunning():
                self.compat_thread.quit()
                self.compat_thread.wait(3000)
        except Exception:  # noqa: BLE001
            pass
        # 版本转化页的版本扫描也起了后台线程，连日志句柄一起收掉
        try:
            self.migrate_panel.shutdown()
        except Exception:  # noqa: BLE001
            pass
        super().closeEvent(event)


def app_icon() -> QIcon:
    """应用图标：多尺寸 ico + 各档 png 都喂进同一个 QIcon。

    .ico 里的小尺寸帧 Qt 不一定都取，任务栏 16/24 像素那档容易糊，
    所以单独按尺寸 addFile 一遍。
    """
    base = HERE / "assets" / "icon"
    icon = QIcon()
    ico = base / "app.ico"
    if ico.is_file():
        icon.addFile(str(ico))
    for size in (16, 24, 32, 48, 64, 128, 256, 512, 1024):
        png = base / f"icon_{size}.png"
        if png.is_file():
            icon.addFile(str(png), QSize(size, size))
    if icon.isNull():
        for name in ("icon_256.png", "icon.png"):
            p = base / name
            if p.is_file():
                return QIcon(str(p))
    return icon


def _set_windows_app_id() -> None:
    """给进程一个自己的 AppUserModelID。

    不设的话 Windows 把窗口归到 pythonw.exe 名下：任务栏显示 Python 图标、
    悬停提示是 pythonw、也无法单独固定到任务栏。Windows 7 起就靠这个 ID 分组。
    """
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "MatogeHibiki.MatogeDerive"
        )
    except Exception:  # noqa: BLE001 — 拿不到就当没有，不影响启动
        pass


def main() -> int:
    # 任务栏分组/图标要在建窗口之前定好
    _set_windows_app_id()
    # QtWebEngine（关于页里的官网）要求共享 GL 上下文，必须在建 QApplication 之前设
    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)
    app = QApplication(sys.argv)
    app.setApplicationName("MatogeDerive")
    icon = app_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)
    # 字体在应用级设一次：QSS 不写 font-family，跟着系统 DPI 缩放走
    font = QFont(uitheme.ui_font_family())
    font.setPointSizeF(9.5)
    app.setFont(font)

    # 崩溃兜底要在建窗口之前装：窗口构造期出错也能留下日志
    window_ref: list = []

    def _context():
        win = window_ref[0] if window_ref else None
        if win is None:
            return "（窗口尚未创建）"
        try:
            return win.diagnose_context()
        except Exception:
            return "（上下文不可用）"

    def _on_crash(exc_type, exc_value, path):
        from PySide6.QtWidgets import QMessageBox

        text = f"{exc_type.__name__}: {exc_value}"
        detail = f"\n\n崩溃日志：{path}" if path else ""
        box = QMessageBox()
        box.setIcon(QMessageBox.Critical)
        box.setWindowTitle("出错了")
        box.setText("程序遇到一个没捕获的错误。")
        box.setInformativeText(text + detail)
        box.setDetailedText(
            f"可以把日志文件发给助手定位：\n{path}\n\n"
            "也可以在「设置 → 缓存与日志」里点「导出诊断包」。"
        )
        box.exec()

    diag.install(app, context_provider=_context, on_crash=_on_crash)
    diag.audit("app.start", pid=os.getpid())

    window = MainWindow()
    window_ref.append(window)
    window.show()
    code = app.exec()
    # Qt 6.12 把窗口留给解释器退出时才析构，偶尔会在 atexit 阶段触发
    # 0xC0000409（栈 cookie 校验失败）。自己按顺序收尾就不会走到那条路。
    try:
        window.close()
        window.deleteLater()
        app.processEvents()
        del window
        gc.collect()
        app.processEvents()
    except Exception:  # noqa: BLE001
        pass
    diag.audit("app.exit", code=code)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
