# -*- coding: utf-8 -*-
"""「基岩转换」页：Java LabPBR 包 → 基岩版灵动视效（Vibrant Visuals）包 / .mcpack。

这页跟「尺寸转化」「版本转化」并列，是第三条分发线：同一份母版，
Java 端吃 `_s`/`_n` 双文件，基岩端吃 `_mers.tga`/`_normal.tga` + texture_set.json。
页面本身只负责收集参数、跑线程、报统计，换算全在 bedrock_convert.py。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QDoubleSpinBox,
    QSpinBox,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

import core.bedrock_convert as bc
import core.bedrock_verify as bv
import store.settings_store as sset
if __package__ in (None, ""):  # 直接以脚本方式跑（python core/xxx.py）时先把根补进 sys.path
    import sys as _sys0
    from pathlib import Path as _p0
    _sys0.path.insert(0, str(_p0(__file__).resolve().parent.parent))

from paths import ROOT  # noqa: E402  包化后统一用根锚点
# 超过这个边长就不建议直接转：基岩包会被未压缩 TGA 撑到几个 G
BIG_SIDE_HINT = 512

# 增量清单：一份包一个文件，按「输出目录」区分，换分辨率不会互相污染
MANIFEST_DIR = ROOT / "manifests"

# 换算口径版本：加一档口径（默认值变了）就 +1，老项目记忆会自动迁到新默认
TUNE_VERSION = 4


def _elide_middle(text: str, limit: int = 34) -> str:
    """中间省略：包名头部多是作者/主题，尾部才是尺寸和游戏版本。"""
    text = str(text)
    if len(text) <= limit:
        return text
    head = limit // 2
    tail = limit - head - 1
    return f"{text[:head]}…{text[-tail:]}"


def manifest_path(pack_name: str) -> Path:
    safe = re.sub(r'[\\/:*?"<>|]', "_", str(pack_name or "pack")).strip() or "pack"
    return MANIFEST_DIR / f"{safe}.bedrock.json"


def load_manifest(path: Path, out_dir: Path) -> dict:
    """读上一轮清单；输出目录换了就当没有（尺寸档各有各的产物）。"""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if str(data.get("out") or "") != str(out_dir):
        return {}
    return data


def save_manifest(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _open_folder(path: Path) -> None:
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices

    if path.is_dir():
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


class BedrockWorker(QObject):
    """在子线程里跑 convert_pack；结果通过 done 回到主线程。"""

    progress = Signal(int, int, str)
    done = Signal(dict)

    def __init__(self, source: Path, out_dir: Path, options: dict, pack_name: str,
                 description: str, manifest: dict | None = None):
        super().__init__()
        self.source = source
        self.out_dir = out_dir
        self.options = options
        self.pack_name = pack_name
        self.description = description
        self.manifest = manifest
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    @Slot()
    def run(self) -> None:
        started = time.time()
        try:
            info = bc.convert_pack(
                self.source,
                self.out_dir,
                pack_name=self.pack_name,
                description=self.description,
                options=self.options,
                manifest=self.manifest,
                progress=lambda i, t, k: self.progress.emit(i, t, k),
                should_stop=lambda: self._stop,
            )
        except Exception as exc:  # noqa: BLE001 — 线程里抛异常会静默死掉
            info = {
                "ok": False,
                "converted": 0,
                "with_normal": 0,
                "no_spec": 0,
                "skipped": 0,
                "failures": [f"{type(exc).__name__}: {exc}"],
                "up_scaled": 0,
                "bit16": 0,
                "cancelled": False,
                "skip_detail": {},
                "out_dir": self.out_dir,
            }
        info["elapsed"] = round(time.time() - started, 1)
        info["manifest"] = self.manifest
        self.done.emit(info)


class ReverseWorker(QObject):
    """在子线程里跑 reverse_pack（基岩 VV → Java LabPBR）。"""

    progress = Signal(int, int, str)
    done = Signal(dict)

    def __init__(self, source: Path, out_dir: Path, pack_name: str, options: dict):
        super().__init__()
        self.source = source
        self.out_dir = out_dir
        self.pack_name = pack_name
        self.options = options

    @Slot()
    def run(self) -> None:
        import traceback

        import core.bedrock_reverse as br
        started = time.time()
        try:
            info = br.reverse_pack(
                self.source, self.out_dir, pack_name=self.pack_name,
                options=self.options,
                progress=lambda i, t, k: self.progress.emit(i, t, k),
            )
        except Exception as exc:  # noqa: BLE001 — 线程里抛异常会静默死掉
            info = {"ok": False, "out_dir": self.out_dir, "converted": 0,
                    "with_normal": 0, "with_spec": 0, "skipped": 0,
                    "failures": [f"{type(exc).__name__}: {exc}"],
                    "unmapped": [], "cancelled": False, "total": 0,
                    "trace": traceback.format_exc()}
        info["elapsed"] = round(time.time() - started, 1)
        self.done.emit(info)


class BedrockPanel(QWidget):
    """基岩转换面板（挂在主窗 QStackedWidget 的第 4 页）。"""

    finished = Signal(dict)     # 主窗拿去做项目记录 / 卡片摘要 / 审计
    options_changed = Signal(dict)   # 换算选项改了：主窗按项目记住，下次打开还原

    def __init__(self, parent=None, settings=None, project_dir: str = ""):
        super().__init__(parent)
        self.settings = settings
        self.project_dir = project_dir
        self._home = ""            # 基岩转化根目录（项目文件夹\基岩转化 或 设置里的默认）
        self._thread: QThread | None = None
        self._worker: BedrockWorker | None = None
        self.last_out: Path | None = None
        self.last_info: dict = {}
        self._busy = False
        # 源包框打字防抖：算默认输出要读包名/尺寸
        self._guess_timer = QTimer(self)
        self._guess_timer.setSingleShot(True)
        self._guess_timer.setInterval(180)
        self._guess_timer.timeout.connect(self._guess_out)
        self._build()

    # ---------------------------------------------------------------- 构界面
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(10)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)

        grid.addWidget(QLabel("源包（Java 母版）"), 0, 0)
        self.edit_src = QLineEdit()
        self.edit_src.setPlaceholderText("带 assets/minecraft/textures 的 Java 资源包目录")
        self.edit_src.textChanged.connect(self._on_src_changed)
        grid.addWidget(self.edit_src, 0, 1)
        btn_src = QPushButton("浏览…")
        btn_src.setFixedWidth(76)
        btn_src.clicked.connect(self._browse_src)
        grid.addWidget(btn_src, 0, 2)

        # 快捷源：母版 / 已派生的小尺寸包 / 迁移出的镜像包，一键切过去
        # （先把 1024 派生成 256 再转基岩，通道图与基色同源，不会二次重采样）
        self.combo_preset = QComboBox()
        self.combo_preset.setMinimumWidth(210)
        self.combo_preset.setToolTip("当前项目里现成的源包：母版、已派生的尺寸包、迁移版本包")
        self.combo_preset.addItem("（先选源包）", "")   # 没有项目时不是空白框
        self.combo_preset.currentIndexChanged.connect(self._on_preset_changed)
        grid.addWidget(self.combo_preset, 0, 3)

        grid.addWidget(QLabel("输出到"), 1, 0)
        self.edit_out = QLineEdit()
        self.edit_out.setPlaceholderText("基岩包根目录（不存在会自动建）")
        grid.addWidget(self.edit_out, 1, 1)
        btn_out = QPushButton("浏览…")
        btn_out.setFixedWidth(76)
        btn_out.clicked.connect(self._browse_out)
        grid.addWidget(btn_out, 1, 2)
        grid.setColumnStretch(1, 1)

        param_card = QWidget()
        param_card.setObjectName("cardPanel")
        param_card.setAttribute(Qt.WA_StyledBackground, True)
        card = QVBoxLayout(param_card)
        card.setContentsMargins(14, 12, 14, 12)
        card.setSpacing(8)
        card.addLayout(grid)

        # 第二行：换算口径
        tune = QGridLayout()
        tune.setHorizontalSpacing(10)
        tune.setVerticalSpacing(8)

        # 日常只动这四个：输出尺寸 / 自发光铺法 / 金属上限 / 增量
        tune.addWidget(QLabel("输出尺寸"), 0, 0)
        self.combo_scale = QComboBox()
        self.combo_scale.addItem("跟随源分辨率", 0)
        for side in (512, 256, 128, 64):
            self.combo_scale.addItem(f"缩到 {side}x", side)
        self.combo_scale.setToolTip(
            "基岩的 _mers/_normal 是不压缩 TGA，1024x 一张 4MB；\n"
            "整个 1024 包转出来会到几个 G，实机也吃不动，建议 256x 起步")
        self.combo_scale.currentIndexChanged.connect(self._on_scale_changed)
        tune.addWidget(self.combo_scale, 0, 1)

        tune.addWidget(QLabel("自发光铺法"), 0, 2)
        self.combo_emis = QComboBox()
        self.combo_emis.addItem("铺满发光面（贴近基岩官方口径）", "fill")
        self.combo_emis.addItem("逐像素（原样搬 A 通道）", "pixel")
        self.combo_emis.setToolTip(
            "基岩的自发光是「这个材质整体发光」，LabPBR 是逐像素发光强度。\n"
            "逐像素搬过去时火把只有火苗亮、木棍全黑，看着像不发光；\n"
            "铺满 = 发光像素占比 ≥2% 时整图按这些像素的 P90 铺平（火把/萤石/南瓜灯明显变正常）。")
        tune.addWidget(self.combo_emis, 0, 3)

        tune.addWidget(QLabel("金属上限"), 1, 0)
        self.spin_metal_max = QSpinBox()
        self.spin_metal_max.setRange(0, 255)
        self.spin_metal_max.setValue(230)
        self.spin_metal_max.setFixedWidth(64)
        self.spin_metal_max.setToolTip(
            "基岩里金属度 1.0 就是彻底镜面，全给 255 会让整包「处处金属反光」。\n"
            "230（≈90%）让金属保留一点漫反射和自身颜色，官方样本也在这个量级。\n"
            "设成 0 等于整套材质都不判金属。")
        cap_holder = QWidget()
        cap_row = QHBoxLayout(cap_holder)
        cap_row.setContentsMargins(0, 0, 0, 0)
        cap_row.addWidget(self.spin_metal_max)
        cap_row.addStretch(1)
        tune.addWidget(cap_holder, 1, 1)

        self.chk_inc = QCheckBox("增量：只转改过的贴图")
        self.chk_inc.setChecked(True)
        self.chk_inc.setToolTip(
            "按「大小 + mtime_ns」认源文件：没动过且三件套都还在的组直接跳过。\n"
            "换算选项（自发光/SSS/法线/尺寸）一变就自动整包重转。")
        tune.addWidget(self.chk_inc, 1, 2, 1, 2)

        self.chk_adv = QCheckBox("高级选项（口径微调，平时不用碰）")
        tune.addWidget(self.chk_adv, 2, 0, 1, 4)

        # ---- 高级：只在需要时展开，收起的默认值就是标定好的口径 ----
        self.adv_box = QWidget()
        adv = QVBoxLayout(self.adv_box)
        adv.setContentsMargins(0, 2, 0, 0)
        adv.setSpacing(8)

        adv_row1 = QHBoxLayout()
        adv_row1.setSpacing(10)
        adv_row1.addWidget(QLabel("自发光上限"))
        self.spin_emis = QSpinBox()
        self.spin_emis.setRange(0, 100)
        self.spin_emis.setValue(16)
        self.spin_emis.setSuffix(" / 100")
        self.spin_emis.setFixedWidth(90)
        self.spin_emis.setToolTip(
            "LabPBR 的 A 通道除 255（保留值）外映射到自发光强度；\n"
            "官方 MERS 里火把 38、萤石 41、火焰 9，满值 255 只有信标/红石灯，\n"
            "所以默认只给到 16%，需要更亮再往上调")
        adv_row1.addWidget(self.spin_emis)
        adv_row1.addSpacing(18)
        self.chk_normal = QCheckBox("导出法线（重建 Z）")
        self.chk_normal.setChecked(True)
        self.chk_normal.setToolTip("LabPBR 的 _n.B 存的是 AO，基岩要真 Z，必须重算；关掉只出 color + mers")
        adv_row1.addWidget(self.chk_normal)
        adv_row1.addSpacing(12)
        self.chk_sss = QCheckBox("导出次表面散射（SSS）")
        self.chk_sss.setChecked(True)
        self.chk_sss.setToolTip("LabPBR 的 B 通道 ≥65 视作 SSS 强度；草侧会自动强制为 0")
        adv_row1.addWidget(self.chk_sss)
        adv_row1.addStretch(1)
        adv.addLayout(adv_row1)

        adv_row2 = QHBoxLayout()
        adv_row2.setSpacing(10)
        self.chk_flip = QCheckBox("翻转法线 G（DirectX ↔ OpenGL）")
        self.chk_flip.setChecked(False)
        self.chk_flip.setToolTip("LabPBR 与基岩 VV 同为 DirectX（Y−），一般不要翻；只有源包来自 GL 管线才勾")
        adv_row2.addWidget(self.chk_flip)
        adv_row2.addSpacing(12)
        self.chk_normal_png = QCheckBox("法线输出 PNG")
        self.chk_normal_png.setChecked(False)
        self.chk_normal_png.setToolTip(
            "勾上后 `_normal` 写 PNG，不勾仍是自写的 32bpp TGA（历史口径）。\n"
            "PNG 体积小很多（基岩按 texture_set 里不带扩展名的名字找文件，两种都认），\n"
            "MERS 不受影响、仍是 TGA——那张的 A=0 像素 RGB 有语义，TGA 才保证不被预乘。")
        adv_row2.addSpacing(18)
        self.chk_metal_family = QCheckBox("按名字补判金属")
        self.chk_metal_family.setChecked(True)
        self.chk_metal_family.setToolTip(
            "有些包把金属的 G 写成真实 F0（下界合金块 G=88），按 G≥230 严格判会漏成非金属。\n"
            "勾上后名字命中 iron/gold/copper/netherite/铁砧/锅/漏斗/钟… 且 G 中位数不像非金属 F0 时整图判金属。")
        adv_row2.addWidget(self.chk_metal_family)
        adv_row2.addSpacing(12)
        self.chk_emis_metal = QCheckBox("发光不判金属")
        self.chk_emis_metal.setChecked(True)
        self.chk_emis_metal.setToolTip(
            "不少包把自发光图的 G 也写成 255（信标、红石火把、末影水晶、釉陶），\n"
            "严格阈值下整块会变成镜面黑玻璃。勾上后发光像素一律按非金属处理。")
        adv_row2.addWidget(self.chk_emis_metal)
        adv_row2.addStretch(1)
        adv.addLayout(adv_row2)

        bake_row = QHBoxLayout()
        bake_row.setSpacing(8)
        self.chk_bake = QCheckBox("烘焙视差高度进法线")
        self.chk_bake.setToolTip(
            "基岩的 heightmap 视差基本吃不上，同一套材质过去会「贴平」。\n"
            "勾上后把 _n 的 A（视差高度）量化成等高线、求坡度、混回 RGB 法线，\n"
            "用光照交代高差。注意这是假冒视差：轮廓不随视角位移，斜看会露馅。")
        bake_row.addWidget(self.chk_bake)
        bake_row.addSpacing(10)
        self.combo_bake_mode = QComboBox()
        self.combo_bake_mode.addItem("连续高度", "smooth")
        self.combo_bake_mode.addItem("台阶化", "stair")
        self.combo_bake_mode.setToolTip(
            "连续高度（默认）：直接拿 A 的曲面求坡度，石材/木纹这类自然高度就这样。\n"
            "台阶化：先把 A 量化成几级台阶再求坡，只适合本来就是分层结构的图，\n"
            "用在曲面素材上会切出一圈圈等高线，缩到 128 会碎成麻点。")
        bake_row.addWidget(self.combo_bake_mode)
        bake_row.addSpacing(10)
        bake_row.addWidget(QLabel("层数"))
        self.spin_bake_levels = QSpinBox()
        self.spin_bake_levels.setRange(2, 16)
        self.spin_bake_levels.setValue(5)
        self.spin_bake_levels.setFixedWidth(64)
        self.spin_bake_levels.setToolTip(
            "只对「台阶化」有效：少=台阶落差大、层次明显，多=碎")
        bake_row.addWidget(self.spin_bake_levels)
        bake_row.addSpacing(10)
        bake_row.addWidget(QLabel("坡度"))
        self.spin_bake_strength = QSpinBox()
        self.spin_bake_strength.setRange(0, 100)
        self.spin_bake_strength.setValue(30)
        self.spin_bake_strength.setFixedWidth(72)
        self.spin_bake_strength.setToolTip(
            "坡度增益，与高度图转法线同一口径，坡度是叠加到原法线上的。\n"
            "实测（128x 连续模式）：40 ≈ 平均倾角 26–40°，80 ≈ 35–45°，\n"
            "160 之后趋于饱和（再拉只在很陡的边上继续变硬）。觉得游戏里平就往上加。")
        bake_row.addWidget(self.spin_bake_strength)
        bake_row.addSpacing(8)
        self.chk_ao = QCheckBox("色图 AO")
        self.chk_ao.setChecked(True)
        self.chk_ao.setToolTip(
            "把高度场的遮蔽乘进色图：缝隙/凹槽变暗。基岩没有独立 AO 通道，\n"
            "而法线只改光照方向——想要「凹进去」的深度感主要靠这个。\n"
            "会改动色图像素（平均压暗约 8%）。")
        bake_row.addWidget(self.chk_ao)
        self.spin_ao = QDoubleSpinBox()
        self.spin_ao.setRange(0.0, 1.0)
        self.spin_ao.setSingleStep(0.05)
        self.spin_ao.setDecimals(2)
        self.spin_ao.setValue(0.45)
        self.spin_ao.setFixedWidth(92)
        self.spin_ao.setToolTip("AO 强度：0.45 平均压暗 8%，0.8 更狠，超过 0.8 容易脏")
        bake_row.addWidget(self.spin_ao)
        bake_row.addSpacing(12)
        self.btn_bake_preview = QPushButton("预览…")
        self.btn_bake_preview.setFixedWidth(72)
        self.btn_bake_preview.setToolTip(
            "拿源包里真实的一张 _n，拖层数/坡度实时看「原法线 vs 合并后」，\n"
            "调满意了点「用这组参数」把数值带回这里")
        self.btn_bake_preview.clicked.connect(self.preview_bake)
        bake_row.addWidget(self.btn_bake_preview)
        bake_row.addSpacing(12)
        self.chk_verify = QCheckBox("转完自动自检")
        self.chk_verify.setChecked(True)
        self.chk_verify.setToolTip(
            "扫一遍产物：manifest 有没有 capabilities:[\"pbr\"]、texture_set 声明的文件是否都在、\n"
            "MERS 与基色尺寸是否一致，再抽 8 组看金属/粗糙/法线数值。只报告，不改产物。")
        bake_row.addWidget(self.chk_verify)
        bake_row.addStretch(1)
        self.chk_bake.toggled.connect(self._sync_bake_enabled)
        self.combo_bake_mode.currentIndexChanged.connect(self._sync_bake_enabled)
        bake_row.setContentsMargins(0, 0, 0, 0)
        adv.addLayout(bake_row)

        # 烘焙的第二行：梯度算子 + 合成方式。默认 scharr / 叠加 = 历史口径，
        # 换档只影响「烘焙出来的法线长什么样」，不动换算与命名。
        bake_row2 = QHBoxLayout()
        bake_row2.setSpacing(8)
        bake_row2.addSpacing(22)
        bake_row2.addWidget(QLabel("梯度"))
        self.combo_bake_op = QComboBox()
        self.combo_bake_op.addItem("scharr（精细，默认）", "scharr")
        self.combo_bake_op.addItem("sobel（折中）", "sobel")
        self.combo_bake_op.addItem("simple（四邻域，最省）", "simple")
        self.combo_bake_op.setToolTip(
            "求坡度的梯度算子，三种都归一到真实数学梯度，换算子坡度不变、只变细节：\n"
            "scharr 旋转对称性最好、对碎噪最稳（默认）；simple 是 Paramal 那个四邻域，\n"
            "单像素噪声会直接进法线，适合本来就干净的高清图。")
        bake_row2.addWidget(self.combo_bake_op)
        bake_row2.addSpacing(16)
        bake_row2.addWidget(QLabel("合成"))
        self.combo_bake_blend = QComboBox()
        self.combo_bake_blend.addItem("叠加（默认）", "add")
        self.combo_bake_blend.addItem("overlay（保细部）", "overlay")
        self.combo_bake_blend.setToolTip(
            "坡度与原法线怎么合成：\n"
            "叠加：坡度直接加到法线切平面，倾角天花板高、层高感强（历史口径）。\n"
            "overlay：拿原法线当基底做 overlay，原法线的明暗中线决定这一笔是压还是提，\n"
            "细部保留更多、层高比叠加弱一点。")
        bake_row2.addWidget(self.combo_bake_blend)
        bake_row2.addStretch(1)
        bake_row2.setContentsMargins(0, 0, 0, 0)
        adv.addLayout(bake_row2)
        self._sync_bake_enabled(False)
        self.adv_box.setVisible(False)
        self.chk_adv.toggled.connect(self.adv_box.setVisible)

        for widget in (self.combo_scale, self.spin_emis,
                       self.chk_sss, self.chk_normal, self.chk_flip, self.chk_normal_png,
                       self.combo_emis, self.spin_metal_max, self.chk_metal_family,
                       self.chk_emis_metal,
                       self.chk_bake, self.combo_bake_mode,
                       self.combo_bake_op, self.combo_bake_blend,
                       self.spin_bake_levels, self.spin_bake_strength,
                       self.chk_ao, self.spin_ao):
            if isinstance(widget, QComboBox):
                widget.currentIndexChanged.connect(self._emit_options)
            elif isinstance(widget, QCheckBox):
                widget.toggled.connect(self._emit_options)
            else:
                widget.valueChanged.connect(self._emit_options)

        tune.setColumnStretch(1, 1)
        tune.setColumnStretch(3, 1)
        card.addLayout(tune)
        card.addWidget(self.adv_box)

        self.lbl_hint = QLabel("")
        self.lbl_hint.setObjectName("pageSubtitle")
        self.lbl_hint.setWordWrap(True)
        card.addWidget(self.lbl_hint)
        root.addWidget(param_card)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.btn_run = QPushButton("开始转换")
        self.btn_run.setObjectName("primaryButton")
        self.btn_run.setMinimumHeight(32)
        self.btn_run.clicked.connect(self.run)
        self.btn_stop = QPushButton("中止")
        self.btn_stop.setMinimumHeight(32)
        self.btn_stop.setFixedWidth(76)
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self.stop)
        self.btn_open_out = QPushButton("打开输出目录")
        self.btn_open_out.setMinimumHeight(32)
        self.btn_open_out.setEnabled(False)
        self.btn_open_out.clicked.connect(self._open_out)
        self.btn_mcpack = QPushButton("打包 .mcpack")
        self.btn_mcpack.setMinimumHeight(32)
        self.btn_mcpack.setEnabled(False)
        self.btn_mcpack.setToolTip("把转好的目录压成 .mcpack：手机/平板上双击就能导入，不用解压")
        self.btn_mcpack.clicked.connect(self.make_mcpack)
        self.btn_verify = QPushButton("自检")
        self.btn_verify.setMinimumHeight(32)
        self.btn_verify.setEnabled(False)
        self.btn_verify.setToolTip("只读检查：结构（manifest/texture_set/尺寸）+ 8 组数值抽样，不改任何文件")
        self.btn_verify.clicked.connect(self.verify_now)
        self.btn_install = QPushButton("装到基岩")
        self.btn_install.setMinimumHeight(32)
        self.btn_install.setEnabled(True)
        self.btn_install.setToolTip(
            "把产物目录复制到基岩版开发包目录（development_resource_packs），\n"
            "装上就能进游戏看效果。目标目录在设置 → 保存位置里改。")
        self.btn_install.clicked.connect(self.install_to_bedrock)
        self.btn_publish = QPushButton("发布")
        self.btn_publish.setMinimumHeight(32)
        self.btn_publish.setEnabled(False)
        self.btn_publish.setToolTip(
            "把产物目录 + .mcpack 归档到发布落点（默认 03_材质工作区\\发布\\bedrock\\<格式版本>），\n"
            "同名旧版先删。落点可在设置 → 保存位置 → 基岩版接管 里改。")
        self.btn_publish.clicked.connect(self.publish)
        self.btn_reverse = QPushButton("反向还原")
        self.btn_reverse.setMinimumHeight(32)
        self.btn_reverse.setToolTip(
            "把基岩 VV 包还原成 Java LabPBR 包：_mers 反解成 _s（粗糙 / 金属 / SSS / 自发光），\n"
            "_normal 补回 B=255，目录与名字按映射反查回 block/、oak_log。")
        self.btn_reverse.clicked.connect(self.reverse_pack_once)
        bar.addWidget(self.btn_run)
        bar.addWidget(self.btn_stop)
        bar.addStretch(1)
        bar.addWidget(self.btn_verify)
        bar.addWidget(self.btn_install)
        bar.addWidget(self.btn_open_out)
        bar.addWidget(self.btn_mcpack)
        # 低频且方向相反的两个动作收进菜单：留在按钮条上容易误点
        self.btn_more = QToolButton()
        self.btn_more.setText("更多")
        self.btn_more.setMinimumHeight(32)
        self.btn_more.setPopupMode(QToolButton.InstantPopup)
        self.btn_more.setToolTip("发布归档 / 反向还原（基岩 → Java）")
        menu = QMenu(self.btn_more)
        act_publish = menu.addAction("发布归档…")
        act_publish.setToolTip("把产物 + .mcpack 归档到发布落点")
        act_publish.setEnabled(False)          # 转出产物前没得发布
        act_publish.triggered.connect(self.publish)
        menu.addSeparator()
        act_reverse = menu.addAction("反向还原（基岩 → Java）…")
        act_reverse.setToolTip("把基岩 VV 包还原成 Java LabPBR 包")
        act_reverse.triggered.connect(self.reverse_pack_once)
        self.btn_more.setMenu(menu)
        self._act_publish = act_publish
        self._act_reverse = act_reverse
        bar.addWidget(self.btn_more)
        root.addLayout(bar)

        status_row = QHBoxLayout()
        status_row.setSpacing(10)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(True)
        self.progress.setFormat("%p%")
        self.progress.setMinimumHeight(18)
        self.lbl_state = QLabel("就绪")
        self.lbl_state.setObjectName("pageSubtitle")
        self.lbl_state.setMinimumWidth(280)
        status_row.addWidget(self.progress, 1)
        status_row.addWidget(self.lbl_state, 0)
        root.addLayout(status_row)

        stats = QHBoxLayout()
        stats.setSpacing(10)
        self._metric_labels: dict[str, QLabel] = {}
        for key, title in (
            ("converted", "已转基色"),
            ("with_normal", "带法线"),
            ("unchanged", "未变跳过"),
            ("skipped", "跳过"),
            ("failures", "失败"),
        ):
            # 复用尺寸页那套指标卡（metricCard/metricValue），两页口气一致，
            # 也不再出现纯 QLabel 被压成两行的情况
            box = QFrame()
            box.setObjectName("metricCard")
            box.setMinimumWidth(104)
            lay = QVBoxLayout(box)
            lay.setContentsMargins(12, 8, 12, 8)
            lay.setSpacing(2)
            val = QLabel("—")
            val.setObjectName("metricValue")
            cap = QLabel(title)
            cap.setObjectName("metricTitle")
            cap.setWordWrap(False)
            lay.addWidget(val)
            lay.addWidget(cap)
            stats.addWidget(box)
            self._metric_labels[key] = val
        stats.addStretch(1)
        root.addLayout(stats)

        log_card = QWidget()
        log_card.setObjectName("cardPanel")
        log_card.setAttribute(Qt.WA_StyledBackground, True)
        log_layout = QVBoxLayout(log_card)
        log_layout.setContentsMargins(14, 12, 14, 12)
        log_layout.setSpacing(6)
        title = QLabel("运行日志")
        title.setObjectName("fieldLabel")
        log_layout.addWidget(title)
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setPlaceholderText("转换进度、跳过原因与失败清单会显示在这里")
        log_layout.addWidget(self.log, 1)
        root.addWidget(log_card, 1)

        self._sync_hint()

    # ---------------------------------------------------------------- 外部接口
    def set_source(self, path: str) -> None:
        path = str(path or "").strip()
        if not path or self.is_busy():
            return
        if self.edit_src.text().strip() != path:
            self.edit_src.setText(path)
        self._guess_timer.start()

    def set_home(self, path: str) -> None:
        """基岩转化根：项目文件夹\\基岩转化，或设置里的默认基岩转化地址。"""
        path = str(path or "").strip()
        if path == self._home:
            return
        self._home = path
        self._guess_timer.start()

    def set_presets(self, items: list[str]) -> None:
        """主窗给的现成源包列表（母版 + 派生 + 迁移），第一项是母版。"""
        self.combo_preset.blockSignals(True)
        self.combo_preset.clear()
        for path in items:
            p = Path(str(path))
            label = p.name or str(p)
            side = ""
            for token in ("4096x", "2048x", "1024x", "512x", "256x", "128x", "64x"):
                if token in label:
                    side = f" · {token}"
                    break
            if p.name == Path(self.edit_src.text().strip() or "\0").name:
                side += "（当前）"
            # 包名动辄三四十个字符，直接塞进去会把下拉撑到半屏宽：中间省略，
            # 完整路径挂 tooltip（尾部带版本号，是要认的那截，所以掐中间）
            full = f"{label}{side}"
            self.combo_preset.addItem(_elide_middle(full), str(p))
            self.combo_preset.setItemData(self.combo_preset.count() - 1, str(p), Qt.ItemDataRole.ToolTipRole)
        if not items:   # 没有项目时留个说明位，空着看着像坏了
            self.combo_preset.addItem("（先选源包）", "")
        # 默认选中与当前源同名的项：否则下拉是空白框，用户看不出这里能换源
        current = Path(self.edit_src.text().strip() or "\0").name
        picked = -1
        for i in range(self.combo_preset.count()):
            data = str(self.combo_preset.itemData(i) or "")
            if data and Path(data).name == current:
                picked = i
                break
        self.combo_preset.setCurrentIndex(picked if picked >= 0 else (-1 if items else 0))
        self.combo_preset.blockSignals(False)

    def _on_preset_changed(self, index: int) -> None:
        if index < 0:
            return
        path = str(self.combo_preset.itemData(index) or "")
        if path and path != self.edit_src.text().strip():
            self.edit_src.setText(path)
            self._say(f"源包切到 {path}")

    def set_project_dir(self, path: str) -> None:
        self.project_dir = str(path or "")
        self._guess_timer.start()

    def is_busy(self) -> bool:
        return self._thread is not None and self._thread.isRunning()

    def can_close(self) -> bool:
        if not self.is_busy():
            return True
        answer = QMessageBox.question(
            self,
            "基岩转换还在进行",
            "关闭会中止这次转换。已经写好的贴图会保留，完整包要重跑一遍才齐。继续关闭吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return False
        self.stop()
        if self._thread is not None:
            self._thread.wait(8000)
        return True

    def shutdown(self) -> None:
        if self.is_busy():
            self.stop()
        thread = self._thread
        if thread is not None and thread.isRunning():
            thread.wait(8000)

    # ---------------------------------------------------------------- 输入
    def _browse_src(self) -> None:
        start = self.edit_src.text().strip() or self.project_dir or str(Path.home())
        path = QFileDialog.getExistingDirectory(self, "选择 Java 资源包目录", start)
        if path:
            self.edit_src.setText(path)

    def _browse_out(self) -> None:
        start = self.edit_out.text().strip() or self._home or self.project_dir or str(Path.home())
        path = QFileDialog.getExistingDirectory(self, "选择输出目录", start)
        if path:
            self.edit_out.setText(path)

    def _open_out(self) -> None:
        target = Path(self.edit_out.text().strip() or "")
        if not target.is_dir() and self.last_out is not None:
            target = self.last_out
        _open_folder(target)

    def _on_src_changed(self, _text: str) -> None:
        self._guess_out()
        self._sync_hint()

    def _sync_hint(self) -> None:
        src = Path(self.edit_src.text().strip() or ".")
        biggest = _pack_max_side(src)
        cap = int(self.combo_scale.currentData() or 0)
        if biggest and biggest > BIG_SIDE_HINT and not cap:
            self.lbl_hint.setText(
                f"这份包最大贴图 {biggest}x：基岩的 _mers/_normal 是不压缩 TGA，"
                f"{biggest}x 一张 4 MB，整包会到几个 G。建议「缩到 256x」再转。")
        else:
            self.lbl_hint.setText(
                "转换不动画面：只把 LabPBR 的四通道语义改写成基岩的 MERS + texture_set.json。"
                "设备要支持灵动视效（1.21.30+）才看得到金属/粗糙度/自发光。")

    def _guess_out(self) -> None:
        """按源包名 + 尺寸算默认输出目录（用户改过输出框就不动它）。"""
        # 关窗时排队中的 tick 可能落在 panel 已经 deleteLater 之后（表现为
        # "Signal source has been deleted" 噪声），直接吞掉即可
        try:
            self._guess_out_impl()
        except RuntimeError:
            pass

    def _guess_out_impl(self) -> None:
        src_text = self.edit_src.text().strip()
        if not src_text:
            if not self.edit_out.text().strip():
                self.edit_out.setText(self._default_out(Path("pack"), 0))
            return
        src = Path(src_text)
        cap = int(self.combo_scale.currentData() or 0)
        # 只有输出框还是「上次自动算出来的」才覆盖，避免冲掉用户手填的路径
        current = self.edit_out.text().strip()
        if not current or current == self._auto_out:
            self._auto_out = self._default_out(src, cap)
            self.edit_out.setText(self._auto_out)

    _auto_out = ""

    def _default_out(self, src: Path, cap: int) -> str:
        root = self._home or (str(Path(self.project_dir) / "基岩转化") if self.project_dir else "")
        if not root:
            return ""
        name = src.name or "pack"
        side = f"{cap}x" if cap else (f"{_pack_max_side(src)}x" if _pack_max_side(src) else "")
        label = f"{name} [Bedrock]"
        if side:
            label += f" {side}"
        return str(Path(root) / label)

    def apply_options(self, opts: dict) -> None:
        """按项目记住的选项还原控件（打开项目时调，不触发 options_changed）。"""
        if not isinstance(opts, dict) or not opts:
            return
        opts, migrated = self._upgraded(opts)
        widgets = (self.combo_scale, self.spin_emis,
                   self.chk_sss, self.chk_normal, self.chk_flip, self.chk_normal_png,
                   self.combo_emis, self.spin_metal_max, self.chk_metal_family,
                   self.chk_emis_metal,
                   self.chk_bake, self.combo_bake_mode,
                   self.combo_bake_op, self.combo_bake_blend,
                   self.spin_bake_levels, self.spin_bake_strength,
                   self.chk_ao, self.spin_ao)
        for widget in widgets:
            widget.blockSignals(True)
        try:
            # 金属判定已收敛成唯一口径（G≥230 + 上限 + 两条兜底），
            # 老项目里存的 f0 / none 不再有界面入口，统一按 cut 转
            scale = int(opts.get("downscale_to") or 0)
            for i in range(self.combo_scale.count()):
                if int(self.combo_scale.itemData(i) or 0) == scale:
                    self.combo_scale.setCurrentIndex(i)
                    break
            if opts.get("emissive_scale") is not None:
                self.spin_emis.setValue(int(round(float(opts["emissive_scale"]) * 100)))
            self.chk_sss.setChecked(bool(opts.get("sss", True)))
            self.chk_normal.setChecked(bool(opts.get("normal", True)))
            self.chk_flip.setChecked(bool(opts.get("flip_y", False)))
            self.chk_normal_png.setChecked(bool(opts.get("normal_png", False)))
            emode = str(opts.get("emissive_mode") or "pixel")
            for i in range(self.combo_emis.count()):
                if str(self.combo_emis.itemData(i) or "") == emode:
                    self.combo_emis.setCurrentIndex(i)
                    break
            if opts.get("metal_max") is not None:
                self.spin_metal_max.setValue(int(round(float(opts["metal_max"]))))
            self.chk_metal_family.setChecked(bool(opts.get("metal_family", True)))
            self.chk_emis_metal.setChecked(bool(opts.get("emissive_not_metal", True)))
            bake = opts.get("bake") or {}
            if isinstance(bake, dict):
                self.chk_bake.setChecked(bool(bake.get("on", False)))
                bmode = str(bake.get("mode") or "smooth")
                for i in range(self.combo_bake_mode.count()):
                    if str(self.combo_bake_mode.itemData(i) or "") == bmode:
                        self.combo_bake_mode.setCurrentIndex(i)
                        break
                for combo, want in ((self.combo_bake_op, str(bake.get("operator") or "scharr")),
                                    (self.combo_bake_blend, str(bake.get("blend_mode") or "add"))):
                    for i in range(combo.count()):
                        if str(combo.itemData(i) or "") == want:
                            combo.setCurrentIndex(i)
                            break
                if bake.get("levels"):
                    self.spin_bake_levels.setValue(int(bake["levels"]))
                if bake.get("strength") is not None:
                    self.spin_bake_strength.setValue(int(round(float(bake["strength"]))))
                if bake.get("ao") is not None:
                    self.chk_ao.setChecked(float(bake["ao"]) > 0)
                    self.spin_ao.setValue(min(1.0, max(0.0, float(bake["ao"]))))
            self._sync_bake_enabled(self.chk_bake.isChecked())
        finally:
            for widget in widgets:
                widget.blockSignals(False)
        # 注意：这里不 emit options_changed。apply_options 是在打开项目的中途调的，
        # 往上抛会让主窗立刻回写项目、并在关窗阶段踩到已释放的信号源。
        # _options() 始终带 tune_ver，用户下一次动控件就把迁移结果顺带落盘。

    def _upgraded(self, opts: dict) -> tuple[dict, bool]:
        """老口径记忆一次性迁到当前口径（只动这几项，其余原样）。

        v2：自发光默认「铺满发光面」（逐像素搬过去火把只有火苗亮）、
            金属上限 230（255 在基岩里等于处处镜面）、按名字补判金属默认开。
        v3：坡度从「插值」改成「叠加」（不再冲掉原法线细部）并把默认值上调——
            老记忆里的 6 层 / 增益 14 留着只会「看不出来」。
        v4：高度处理默认改「连续」（素材的 A 多是平滑曲面，台阶化会切出一圈圈
            等高线、缩到 128 碎成麻点），倒角 0.6、坡度 40；老记忆一律跟进。
        """
        data = dict(opts)
        try:
            ver = int(data.get("tune_ver") or 1)
        except (TypeError, ValueError):
            ver = 1
        if ver >= TUNE_VERSION:
            return data, False
        if ver < 2:
            data["emissive_mode"] = "fill"
            data["metal_max"] = 230.0
            data["metal_family"] = True
            data["bake"] = data.get("bake") or {}
        if ver < 3:
            if str(data.get("emissive_mode") or "") != "fill":
                data["emissive_mode"] = "fill"     # v2 落盘的还是旧默认 pixel
            bake = data.get("bake")
            if isinstance(bake, dict):
                bake = dict(bake)
                bake["blend"] = 1.0
                if int(bake.get("levels") or 0) in (0, 6):
                    bake["levels"] = 5
                if float(bake.get("strength") or 0.0) <= 14.0:
                    bake["strength"] = 30.0
                data["bake"] = bake
        if ver < 4:
            bake = data.get("bake")
            if isinstance(bake, dict):
                bake = dict(bake)
                bake["soft"] = 0.6
                if str(bake.get("mode") or "smooth") != "smooth":
                    bake["mode"] = "smooth"
                if float(bake.get("strength") or 0.0) < 40.0:
                    bake["strength"] = 40.0
                data["bake"] = bake
        data["tune_ver"] = TUNE_VERSION
        return data, True

    def _emit_options(self, *_args) -> None:
        self.options_changed.emit(self._options())

    def _options(self) -> dict:
        return {
            "tune_ver": TUNE_VERSION,
            "metal": "cut",
            "emissive_scale": self.spin_emis.value() / 100.0,
            "sss": self.chk_sss.isChecked(),
            "normal": self.chk_normal.isChecked(),
            "flip_y": self.chk_flip.isChecked(),
            "normal_png": self.chk_normal_png.isChecked(),
            "downscale_to": int(self.combo_scale.currentData() or 0),
            "emissive_mode": str(self.combo_emis.currentData() or "pixel"),
            "metal_max": float(self.spin_metal_max.value()),
            "metal_family": self.chk_metal_family.isChecked(),
            "emissive_not_metal": self.chk_emis_metal.isChecked(),
            "bake": {
                "on": self.chk_bake.isChecked(),
                "mode": str(self.combo_bake_mode.currentData() or "smooth"),
                "levels": self.spin_bake_levels.value(),
                "soft": 0.6,
                "strength": float(self.spin_bake_strength.value()),
                "blend": 1.0,
                "quant_height": True,
                "auto_range": True,
                "edge": 2.0,
                "operator": str(self.combo_bake_op.currentData() or "scharr"),
                "blend_mode": str(self.combo_bake_blend.currentData() or "add"),
                "ao": (float(self.spin_ao.value()) if self.chk_ao.isChecked() else 0.0),
                "ao_radius": 2.0,
            },
        }

    def _on_scale_changed(self, _index: int = 0) -> None:
        self._sync_hint()
        self._guess_out()

    def _sync_bake_enabled(self, on: bool | None = None) -> None:
        """层数只对台阶化有意义；坡度两种模式都要（转换中一律禁用）。"""
        if on is None:
            on = self.chk_bake.isChecked()
        busy = bool(getattr(self, "_busy", False))
        stair = str(self.combo_bake_mode.currentData() or "smooth") == "stair"
        self.spin_bake_levels.setEnabled(bool(on) and stair and not busy)
        self.spin_bake_strength.setEnabled(bool(on) and not busy)
        self.combo_bake_mode.setEnabled(bool(on) and not busy)
        self.combo_bake_op.setEnabled(bool(on) and not busy)
        self.combo_bake_blend.setEnabled(bool(on) and not busy)
        self.chk_ao.setEnabled(bool(on) and not busy)
        self.spin_ao.setEnabled(bool(on) and self.chk_ao.isChecked() and not busy)

    # ---------------------------------------------------------------- 跑
    def run(self) -> None:
        if self.is_busy():
            return
        src = Path(self.edit_src.text().strip() or "")
        if not (src / "assets" / "minecraft" / "textures").is_dir():
            QMessageBox.warning(
                self, "源包不对",
                "这个目录里找不到 assets/minecraft/textures。\n"
                "要选 Java 资源包的包根（里面有 assets、pack.mcmeta 那一层）。")
            return
        out_text = self.edit_out.text().strip()
        if not out_text:
            QMessageBox.warning(self, "缺输出目录", "先给一个输出目录（默认是「项目文件夹\\基岩转化」）。")
            return
        out_dir = Path(out_text)
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.warning(self, "建不了输出目录", f"{out_dir}\n{exc}")
            return

        self.progress.setValue(0)
        self._clear_metrics()
        self.log.clear()
        self._say(f"开始：{src}")
        self._say(f"输出：{out_dir}")
        self._say(f"选项：{self._options()}")

        # 清单按「输出目录名」存：同一个源包转 256x / 128x 是两份产物，各自的
        # 增量依据不能混（以前按源包名存，切尺寸档就把上一档的清单挤掉了）
        self._manifest_file = manifest_path(out_dir.name or src.name)
        manifest = load_manifest(self._manifest_file, out_dir) if self.chk_inc.isChecked() else {}
        if manifest:
            self._say(f"增量：读上一轮清单，{len(manifest.get('groups') or {})} 组在册")
        elif self.chk_inc.isChecked():
            self._say("增量：没有可用清单（首次或换了输出目录），这轮全转")

        self._thread = QThread(self)
        # 包名跟「实际输出尺寸」走，而不是跟源包名走：
        #   默认输出目录本来就是「源包名 [Bedrock] 256x」，直接拿目录名最省事；
        #   但用户可能手填一个不带尺寸的目录（比如 D:\out\南柯），那时补上尺寸，
        #   否则游戏里 256x 和 128x 两个包会显示成同一个名字。
        cap = int(self.combo_scale.currentData() or 0)
        label = out_dir.name or src.name
        if "[Bedrock]" not in label:
            label = f"{label} [Bedrock]"
        if cap and not re.search(rf"(?<!\d){cap}x", label):
            label = f"{label} {cap}x"
        self._worker = BedrockWorker(
            src, out_dir, self._options(), pack_name=label, description="",
            # 必须传 dict（哪怕是空的）：convert_pack 只在 manifest 不是 None 时回填清单，
            # 首轮传 None 就会「转完没留下次复用的依据」，增量永远启不来
            manifest=manifest)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.progress.connect(self._on_progress)
        self._worker.done.connect(self._on_done)
        self._set_busy(True)
        self.lbl_state.setText("转换中…")
        self._thread.start()

    def stop(self) -> None:
        if self._worker is not None:
            self._worker.stop()
            self.lbl_state.setText("正在中止…")
            self._say("收到中止请求，正在收尾当前这一张")

    def _on_progress(self, index: int, total: int, key: str) -> None:
        if total:
            self.progress.setValue(min(100, round(index * 100 / total)))
        if index == 1 or index % 25 == 0:
            self.lbl_state.setText(f"转换中 {index}/{total}")
            self._say(f"[{index}/{total}] {key}")

    def _on_done(self, info: dict) -> None:
        if self._thread is not None:
            self._thread.quit()
            self._thread.wait(3000)
        self._set_busy(False)
        self.last_info = info
        self.last_out = Path(str(info.get("out_dir") or self.edit_out.text().strip()))
        self.progress.setValue(100 if info.get("ok") else self.progress.value())
        self._fill_metrics(info)
        for reason, count in sorted((info.get("skip_detail") or {}).items(), key=lambda kv: -kv[1]):
            self._say(f"跳过 {count} 组 · {reason}")
        for fail in (info.get("failures") or [])[:20]:
            self._say(f"失败 {fail}", level="bad")
        self._save_manifest_after(info)
        if info.get("cancelled"):
            self.lbl_state.setText("已中止")
            self._say("已中止：写好的贴图保留，重跑会覆盖补齐")
        elif info.get("ok"):
            self.lbl_state.setText(f"完成 · {info.get('converted', 0)} 组 · {info.get('elapsed', 0)}s")
            self._say(f"完成：{info.get('converted', 0)} 组，其中带法线 {info.get('with_normal', 0)}，"
                      f"跳过 {info.get('skipped', 0)}，耗时 {info.get('elapsed', 0)}s")
        else:
            self.lbl_state.setText("失败")
            self._say("转换失败，看上面的失败清单", level="bad")
        self.btn_open_out.setEnabled(self.last_out is not None and self.last_out.is_dir())
        self.btn_mcpack.setEnabled(bool(info.get("ok")) and self.last_out is not None)
        self.btn_verify.setEnabled(self.last_out is not None and self.last_out.is_dir())
        self.btn_install.setEnabled(self.last_out is not None and self.last_out.is_dir())
        ready = self.last_out is not None and self.last_out.is_dir()
        self.btn_publish.setEnabled(ready)
        self._act_publish.setEnabled(ready)
        self._auto_verify(info)
        self.finished.emit(info)

    def _save_manifest_after(self, info: dict) -> None:
        """只有整轮成功才落清单：中止/失败的中途状态不能拿来当下次的"未变"依据。"""
        data = info.get("manifest")
        if not data or not info.get("ok") or info.get("cancelled"):
            return
        data = dict(data)
        data["out"] = str(self.last_out or info.get("out_dir") or "")
        data["at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        data["source"] = self.edit_src.text().strip()
        try:
            save_manifest(getattr(self, "_manifest_file", manifest_path("pack")), data)
        except OSError as exc:
            self._say(f"清单没写进去：{exc}", level="bad")

    # ---------------------------------------------------------------- 自检
    def verify_now(self) -> bool:
        """只读自检当前输出目录；返回是否没有结构性错误。"""
        target = self.last_out or (Path(self.edit_out.text().strip()) if self.edit_out.text().strip() else None)
        if target is None or not Path(target).is_dir():
            QMessageBox.information(self, "还没转", "先转出一个包再自检。")
            return False
        self._say(f"自检 {target} …")
        try:
            result = bv.verify_pack(target)
        except Exception as exc:  # noqa: BLE001 — 自检自身出错不能连累界面
            self._say(f"自检失败：{type(exc).__name__}: {exc}", level="bad")
            return False
        for line in bv.report_lines(result):
            bad = line.startswith("✗")
            self._say(line, level="bad" if bad else "info")
        fails, warns = result.get("fails", 0), result.get("warns", 0)
        self._last_verify = result
        if fails:
            self.lbl_state.setText(f"自检发现 {fails} 处结构问题")
        elif warns:
            self.lbl_state.setText(f"自检通过（{warns} 条提示）")
        else:
            self.lbl_state.setText("自检通过")
        return bool(result.get("ok"))

    def _auto_verify(self, info: dict) -> None:
        if not self.chk_verify.isChecked() or info.get("cancelled") or not info.get("ok"):
            return
        # 延到事件循环下一轮：先把「完成」刷出来、让主窗记完账，再跑这 1~2 秒的自检
        QTimer.singleShot(0, self.verify_now)

    # ---------------------------------------------------------------- 装进基岩
    @staticmethod
    def _default_install_dir() -> Path | None:
        """Windows 基岩版的开发包目录（装进去在游戏里能直接看到）。"""
        base = os.environ.get("LOCALAPPDATA")
        if not base:
            return None
        cand = (Path(base) / "Packages" / "Microsoft.MinecraftUWP_8wekyb3d8bbwe" / "LocalState"
                / "games" / "com.mojang" / "development_resource_packs")
        return cand if cand.is_dir() else None

    def _install_dir(self) -> Path | None:
        raw = ""
        if self.settings is not None:
            try:
                raw = str(self.settings.get("default_bedrock_install") or "").strip()
            except Exception:  # noqa: BLE001
                raw = ""
        if raw and Path(raw).is_dir():
            return Path(raw)
        return self._default_install_dir()

    def install_to_bedrock(self) -> None:
        """把产物目录复制到基岩开发包目录（同名先删，再整份复制）。"""
        if self.last_out is None or not self.last_out.is_dir():
            QMessageBox.information(self, "还没转", "先把包转出来再装。")
            return
        target = self._install_dir()
        if target is None:
            picked = QFileDialog.getExistingDirectory(
                self, "选基岩版开发包目录（development_resource_packs，选到这一层）")
            if not picked:
                return
            target = Path(picked)
            if self.settings is not None:
                try:
                    self.settings.set("default_bedrock_install", str(target))
                except Exception:  # noqa: BLE001
                    pass
        dest = target / self.last_out.name
        self._say(f"装到 {dest} …")
        try:
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(self.last_out, dest)
        except OSError as exc:
            self._say(f"装不上：{exc}", level="bad")
            QMessageBox.warning(self, "装不进基岩目录",
                                f"{exc}\n\n如果游戏正开着，先关掉再试（目录被占用）。")
            return
        self._say(f"已装入 {dest}（{sum(1 for _ in dest.rglob('*') if _.is_file())} 个文件）")
        self.lbl_state.setText("已装进基岩开发目录")

    # ---------------------------------------------------------------- 发布
    def _publish_root(self) -> Path:
        """发布落点根：设置里手填的优先，否则按开发盘结构推（…\\发布\\bedrock），再拼格式版本。"""
        raw = ""
        if self.settings is not None:
            try:
                raw = str(self.settings.get("default_bedrock_publish") or "").strip()
            except Exception:  # noqa: BLE001
                raw = ""
        root = Path(raw) if raw else Path(sset.app_default_bedrock_publish())
        return root / str(bc.PACK_FORMAT)

    @staticmethod
    def _side_of(out: Path) -> str:
        """从产物目录名里认尺寸档：认不出就归到 follow-src。"""
        name = Path(out).name
        for token in ("4096x", "2048x", "1024x", "512x", "256x", "128x", "64x", "32x", "16x"):
            if token in name:
                return token
        return "follow-src"

    def _publish_note(self, dest: Path, mcpack: Path | None, ver: str) -> str:
        """发布说明：包名 / 格式版本 / manifest / 组数 / 自检结论 / 口径 / 源包。"""
        tex = dest / "textures"
        colors = mers = normals = sets = 0
        for path in tex.rglob("*"):
            if not path.is_file():
                continue
            low = path.name.lower()
            if low.endswith(".texture_set.json"):
                sets += 1
            elif low.endswith((".tga", ".png", ".jpg")):
                stem = Path(path).stem.lower()
                if stem.endswith("_mers"):
                    mers += 1
                elif stem.endswith("_normal"):
                    normals += 1
                else:
                    colors += 1
        opt = self._options()
        lines = [
            f"# {dest.name}",
            "",
            f"- 发布时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
            f"- 目标格式：Bedrock {bc.PACK_FORMAT}（manifest format_version 2，"
            f"min_engine_version 1.21.30）",
            f"- manifest 版本：{ver}",
            f"- 尺寸档：{self._side_of(dest)}",
            f"- 贴图组：{colors} 基色 / {mers} MERS / {normals} 法线 / {sets} texture_set",
        ]
        verify = getattr(self, "_last_verify", None) or {}
        if verify:
            if verify.get("fails"):
                lines.append(f"- 自检：**{verify.get('fails')} 处结构问题**（见程序日志）")
            else:
                warn = verify.get("warns") or 0
                lines.append(f"- 自检：通过" + (f"（{warn} 条数值提示）" if warn else ""))
        else:
            lines.append("- 自检：本轮没跑（可回软件点「自检」）")
        lines += [
            f"- 转换口径：金属 {opt.get('metal')} / 自发光 {opt.get('emissive_scale'):.2f} / "
            f"SSS {'开' if opt.get('sss') else '关'} / 法线 {'开' if opt.get('normal') else '关'} / "
            f"翻 G {'开' if opt.get('flip_y') else '关'} / 法线格式 "
            f"{'PNG' if opt.get('normal_png') else 'TGA'} / 缩到 {opt.get('downscale_to') or '跟随源'}",
            "- 视差补偿：" + (
                f"已烘焙（层数 {(opt.get('bake') or {}).get('levels')} / 坡度 "
                f"{(opt.get('bake') or {}).get('strength')}，梯度 "
                f"{(opt.get('bake') or {}).get('operator') or 'scharr'}，合成 "
                f"{'overlay' if (opt.get('bake') or {}).get('blend_mode') == 'overlay' else '叠加'}，"
                f"高度台阶化）"
                if (opt.get("bake") or {}).get("on") else "关闭（原法线直出）"),
            f"- 引擎口径版本：{bc.PIPELINE_VERSION}",
            f"- 源包：{self.edit_src.text().strip() or '（未记录）'}",
        ]
        if mcpack is not None and mcpack.is_file():
            lines.append(f"- 安装包：{mcpack.name}（{mcpack.stat().st_size / 1048576:.1f} MB，"
                         f"移动端双击导入）")
        lines.append("")
        lines.append("> 由 MatogeDerive 生成。数值提示（warn）只是参考带，放行与否由作者拍板。")
        return "\n".join(lines) + "\n"

    def preview_bake(self) -> None:
        """拿源包里真实的一张 `_n` 试烘焙参数，调满意了把层数/坡度带回来。"""
        from ui.bake_preview import BakePreviewDialog

        src = self.edit_src.text().strip()
        if not src or not Path(src).is_dir():
            QMessageBox.information(self, "烘焙预览", "先在「源包」里选一个 Java 资源包目录。")
            return
        dlg = BakePreviewDialog(
            self, pack_dir=src,
            levels=self.spin_bake_levels.value(),
            soft=0.6, strength=self.spin_bake_strength.value(), blend=1.0,
            side=int(self.combo_scale.currentData() or 0),
            mode=str(self.combo_bake_mode.currentData() or "smooth"),
            operator=str(self.combo_bake_op.currentData() or "scharr"),
            blend_mode=str(self.combo_bake_blend.currentData() or "add"))
        if dlg.exec() == QDialog.Accepted:
            levels, strength = dlg.values()
            self.spin_bake_levels.setValue(levels)
            self.spin_bake_strength.setValue(strength)
            self.chk_bake.setChecked(True)
            self._say(f"烘焙参数取自预览：{levels} 层 / 坡度 {strength}（预览里看到的坡度即实转口径）")

    def publish(self) -> None:
        """把产物目录 + .mcpack + 发布说明归档到 <根>/<格式版本>/<尺寸档>/。"""
        if self.last_out is None or not self.last_out.is_dir():
            QMessageBox.information(self, "还没转", "先把包转出来再发布。")
            return
        dest_root = self._publish_root() / self._side_of(self.last_out)
        self._say(f"发布到 {dest_root} …")
        try:
            dest_root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self._say(f"发布目录建不出来：{exc}", level="bad")
            QMessageBox.warning(self, "发布失败", f"建不出发布目录：\n{dest_root}\n\n{exc}")
            return
        dest = dest_root / self.last_out.name
        try:
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(self.last_out, dest)
            pack = bc.make_mcpack(dest, dest_root / (self.last_out.name + ".mcpack"))
        except Exception as exc:  # noqa: BLE001
            self._say(f"发布失败：{type(exc).__name__}: {exc}", level="bad")
            QMessageBox.warning(self, "发布失败", f"{type(exc).__name__}: {exc}")
            return
        ver = "?"
        try:
            ver = ".".join(str(x) for x in (json.loads((dest / "manifest.json").read_text(encoding="utf-8"))
                                            ["header"]["version"]))
        except (OSError, ValueError, KeyError):
            pass
        note = dest_root / f"{self.last_out.name}.md"
        try:
            note.write_text(self._publish_note(
                dest, dest_root / (self.last_out.name + ".mcpack"), ver), encoding="utf-8")
        except OSError as exc:
            self._say(f"发布说明没写出来：{exc}", level="bad")
        self._say(f"已发布 {dest}（manifest {ver}，.mcpack {pack['bytes'] / 1048576:.1f} MB）")
        self._say(f"发布说明：{note.name}")
        self.lbl_state.setText(f"已发布 manifest {ver}")

    # ---------------------------------------------------------------- 反向
    def reverse_pack_once(self) -> None:
        """选一个基岩包 → 还原成 Java LabPBR 包（不问选项，全按正向口径反解）。"""
        if self.is_busy():
            return
        last = getattr(self, "_last_reverse_src", "")
        src_text = QFileDialog.getExistingDirectory(
            self, "选要还原的基岩资源包（含 manifest.json、textures）",
            last or str(self.last_out or Path(self.edit_out.text().strip() or str(Path.home()))))
        if not src_text:
            return
        src = Path(src_text)
        if not (src / "textures").is_dir():
            QMessageBox.warning(self, "不是基岩包", "这个目录里没有 textures。\n选基岩包根（manifest.json 那一层）。")
            return
        out_text = QFileDialog.getExistingDirectory(
            self, "还原到哪个目录（会新建一个 Java 包）",
            str(src.parent))
        if not out_text:
            return
        out_dir = Path(out_text) / f"{src.name} [Java]"
        self._last_reverse_src = str(src)
        self.log.clear()
        self.progress.setValue(0)
        self._clear_metrics()
        self._say(f"反向还原：{src}")
        self._say(f"输出：{out_dir}")
        self._thread = QThread(self)
        self._worker = ReverseWorker(src, out_dir, pack_name=src.name, options={})
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.progress.connect(self._on_progress)
        self._worker.done.connect(self._on_reverse_done)
        self._set_busy(True)
        self.lbl_state.setText("反向还原中…")
        self._thread.start()

    def _on_reverse_done(self, info: dict) -> None:
        if self._thread is not None:
            self._thread.quit()
            self._thread.wait(3000)
        self._set_busy(False)
        out = Path(str(info.get("out_dir") or ""))
        self.progress.setValue(100 if info.get("ok") else self.progress.value())
        # 只填反向真正有意义的几张卡；「未变跳过 / 尺寸对齐」反向没有这概念，保持 —
        for key, val in (("converted", info.get("converted", 0)),
                         ("with_normal", info.get("with_normal", 0)),
                         ("skipped", info.get("skipped", 0)),
                         ("failures", len(info.get("failures") or []))):
            label = self._metric_labels.get(key)
            if label is not None:
                label.setText(str(val))
                label.setProperty("bad", key == "failures" and bool(val))
                _repolish(label)
        for fail in (info.get("failures") or [])[:20]:
            self._say(f"失败 {fail}", level="bad")
        if info.get("ok"):
            self.lbl_state.setText(f"已还原 · {info.get('converted', 0)} 组 · {info.get('elapsed', 0)}s")
            self._say(f"还原完成：{info.get('converted', 0)} 组，带 _s {info.get('with_spec', 0)}，"
                      f"带 _n {info.get('with_normal', 0)}，跳过 {info.get('skipped', 0)}，"
                      f"耗时 {info.get('elapsed', 0)}s")
            if info.get("armor_skipped"):
                self._say(f"跳过 {info.get('armor_skipped')} 组 models/armor"
                          "（两侧分层命名不同，硬逆只会出错结构，请回原包取）")
            miss = info.get("unmapped") or []
            if miss:
                self._say(f"有 {len(miss)} 组名字反查不到（同名输出）："
                          + "、".join(miss[:6]) + ("…" if len(miss) > 6 else ""))
            self._say("口径提示：金属 F0 只回 0/230 两档、自发光按 0.16 还原，"
                      "要精确值请回原 Java 包核对。")
        else:
            self.lbl_state.setText("反向失败")
            self._say("反向还原失败，看上面的失败清单", level="bad")
        if out.is_dir():
            self.last_out = out
            self.btn_open_out.setEnabled(True)

    def make_mcpack(self) -> None:
        if self.last_out is None or not self.last_out.is_dir():
            QMessageBox.information(self, "还没转", "先把包转出来再打包。")
            return
        # 不能用 with_suffix：包名里本身带「2026.12.10」，会把 .10 当后缀换掉
        default = str(self.last_out) + ".mcpack"
        path, _ = QFileDialog.getSaveFileName(
            self, "保存 .mcpack", default, "Minecraft 基岩包 (*.mcpack)")
        if not path:
            return
        if not path.lower().endswith(".mcpack"):
            path += ".mcpack"
        self._say(f"打包 {path} …")
        try:
            pack = bc.make_mcpack(self.last_out, Path(path))
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "打包失败", f"{type(exc).__name__}: {exc}")
            self._say(f"打包失败 {exc}", level="bad")
            return
        self._say(f"打包完成：{pack['files']} 个文件，{pack['bytes'] / 1048576:.1f} MB")

    # ---------------------------------------------------------------- 杂
    def _set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        self.btn_reverse.setEnabled(not busy)
        self._act_reverse.setEnabled(not busy)
        self.btn_more.setEnabled(not busy)
        self._act_publish.setEnabled(not busy and self.last_out is not None
                                      and self.last_out.is_dir())
        self.btn_run.setEnabled(not busy)
        self.btn_stop.setEnabled(busy)
        self.combo_preset.setEnabled(not busy)
        for widget in (self.edit_src, self.edit_out, self.chk_adv, self.combo_scale,
                       self.spin_emis, self.chk_sss, self.chk_normal, self.chk_flip, self.chk_normal_png,
                       self.combo_emis, self.spin_metal_max, self.chk_metal_family,
                       self.chk_emis_metal, self.chk_bake, self.chk_ao, self.spin_ao,
                       self.chk_inc, self.chk_verify):
            widget.setEnabled(not busy)
        self._sync_bake_enabled()

    def _clear_metrics(self) -> None:
        for label in self._metric_labels.values():
            label.setText("—")
            label.setProperty("bad", False)
            _repolish(label)

    def _fill_metrics(self, info: dict) -> None:
        values = {
            "converted": info.get("converted", 0),
            "with_normal": info.get("with_normal", 0),
            "no_spec": info.get("no_spec", 0),
            "unchanged": info.get("unchanged", 0),
            "skipped": info.get("skipped", 0),
            "up_scaled": info.get("up_scaled", 0),
            "failures": len(info.get("failures") or []),
        }
        for key, val in values.items():
            label = self._metric_labels.get(key)
            if label is None:
                continue
            label.setText(str(val))
            label.setProperty("bad", key == "failures" and bool(val))
            _repolish(label)

    def _say(self, text: str, level: str = "info") -> None:
        prefix = {"info": "· ", "bad": "！", "good": "✓ "}.get(level, "· ")
        self.log.append(prefix + text)


def _repolish(widget: QWidget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)


def _pack_max_side(src: Path) -> int:
    """粗读一份 Java 包的最大贴图边长（只读 pack.png 与几张代表图，不扫全包）。"""
    tex = src / "assets" / "minecraft" / "textures"
    if not tex.is_dir():
        return 0
    from PIL import Image

    biggest = 0
    checked = 0
    for path in tex.rglob("*.png"):
        if path.stem.endswith(("_s", "_n")):
            continue
        try:
            with Image.open(path) as im:
                biggest = max(biggest, max(im.size))
        except OSError:
            continue
        checked += 1
        if checked >= 12:      # 采样够判断量级，不必扫 3000 张
            break
    return biggest
