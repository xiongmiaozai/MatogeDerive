"""「生成其它 MC 版本」对话框：选游戏位置 → 自动识别版本 → 预检 / 生成镜像。

不重写迁移逻辑：直接调同目录的 version_adapt.py，把它的输出灌进日志。
界面上只做三件事——选源包、选目标版本（自动从 jar 认出来）、确认输出目录。
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

from PySide6.QtCore import QObject, QThread, QTimer, Qt, QProcess, QSettings, Signal, QUrl
from PySide6.QtGui import QDesktopServices, QTextCursor
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

import core.version_catalog as vcat
import store.diagnostics as diag
if __package__ in (None, ""):  # 直接以脚本方式跑（python core/xxx.py）时先把根补进 sys.path
    import sys as _sys0
    from pathlib import Path as _p0
    _sys0.path.insert(0, str(_p0(__file__).resolve().parent.parent))

from paths import ROOT  # noqa: E402  包化后统一用根锚点
HERE = ROOT
# 包化后 version_adapt.py 在 core/ 里，子进程调它要按新路径拼
ADAPT = ROOT / "core" / "version_adapt.py"
REPORTS = HERE / "reports"
LOG_DIR = HERE / "logs"

PROG_RE = re.compile(r"\[进度\]\s*(\d+)/(\d+)")
STAGE_RE = re.compile(r"\[阶段\]\s*(.+)")


def _describe_exit(code: int) -> str:
    """QProcess 的退出码语义，避免界面上只显示一个数字。"""
    if code == 0:
        return "正常结束"
    if code == 2:
        return "参数/路径问题（源包或 jar 不存在、缺 --out）"
    if code < 0:
        return "被强制结束（点了停止或异常崩溃）"
    return "运行出错"


def _open_folder(path: Path) -> None:
    if path.is_dir():
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


# 这些名字都是"放包的容器"，不是包本身。填成它们就等于把包内容铺在容器上。
CONTAINER_NAMES = {"发布", "release", "releases", "assets", "minecraft", "versions",
                   "resourcepacks", "resourcepack", "03_材质工作区"}


def validate_output(source: Path, out: Path) -> tuple[bool, str]:
    """输出目录的层级检查。返回 (能不能写, 说明)。

    真实事故：输出目录被填成 `03_材质工作区\\发布`，3000 MB 的镜像直接铺在发布根上，
    发布目录本身变成了一个包（`发布\\assets`、`发布\\pack.mcmeta` 就是那次留下的）。
    这里把这类层级错误拦在写盘之前。
    """
    if out.name.lower() in CONTAINER_NAMES:
        return False, f"「{out.name}」是放包的容器，不是包目录本身。应该在它下面再建一层 <版本>\\<包名>。"
    try:
        src = source.resolve()
        dst = out.resolve()
    except OSError:
        return True, ""
    if dst == src:
        return False, "输出目录不能等于源包目录，那会把母包自己覆盖掉。"
    if src.is_relative_to(dst):
        return False, f"输出目录（{dst}）是源包的上级，写进去会把包内容铺在母包外面。"
    if dst.is_relative_to(src):
        return False, f"输出目录在源包里面（{dst}），会把包写进母包自己身上。"
    if (out / "assets").is_dir() and (out.parent / "assets").is_dir():
        return False, "输出目录和它的上级都带 assets，层级放错了。"
    parent_name = out.parent.name
    if not re.fullmatch(r"\d+(\.\d+)+.*", parent_name):
        return True, f"注意：上级目录「{parent_name}」不像 MC 版本号，确认这就是最终的包目录。"
    return True, ""


ALL_LABEL = "★ 全部已知游戏位置（合并列出）"


def _python_exe() -> str:
    """用 python.exe 而不是 pythonw.exe：要收 stdout。"""
    exe = Path(sys.executable)
    plain = exe.with_name("python.exe")
    return str(plain if plain.exists() else exe)


# 包目录名末尾的版本标记，形如 " [26.2]"；重复迁移时替换掉旧的，不叠加
VERSION_TAG = re.compile(r"\s*\[[0-9][^\]]*\]\s*$")


def decorated_name(name: str, version: str) -> str:
    """包目录名后面带上对应的游戏版本，例如 `Matoge_Hibiki 1024x … 1.2 [26.2]`。

    版本目录已经表达了版本，但包名自带一份更好认：拖进 resourcepacks 后、
    以及事后回头看文件管理器时，都不用靠父目录猜。
    """
    base = VERSION_TAG.sub("", name).rstrip()
    return f"{base} [{version}]" if version else base


def guess_output(source: Path, version: str) -> Path:
    """按发布结构推输出目录：...\\发布\\1.20.1\\<包名> → ...\\发布\\<版本>\\<包名> [<版本>]。

    父目录不是版本号（不叫 1.20.1 之类）时，退到父目录下的 <版本>/<包名>。
    """
    if not source.name:
        return Path()
    leaf = decorated_name(source.name, version)
    parent = source.parent
    grand = parent.parent
    if re.fullmatch(r"\d+(\.\d+)+.*", parent.name) and grand:
        return grand / version / leaf
    return parent / version / leaf


class VersionScanThread(QThread):
    """后台扫版本目录。

    `vcat.scan_many` 要把所有候选位置都走一遍（含 libraries、mods 这种大目录），
    实测 0.6s 起——放在界面线程里点「版本转化」就会肉眼卡一下。
    """

    done = Signal(list)
    failed = Signal(str)

    def __init__(self, root_text: str, parent=None):
        super().__init__(parent)
        self.root_text = root_text

    def run(self) -> None:  # noqa: D102 — QThread 约定
        try:
            if self.root_text == ALL_LABEL:
                items = vcat.scan_many(vcat.candidate_roots())
            elif self.root_text and Path(self.root_text).exists():
                items = vcat.scan_versions(Path(self.root_text))
            else:
                items = []
            self.done.emit(items)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


class MigratePanel(QWidget):
    """「版本转化」页：把母包重排成别的 MC 版本。

    原本是个 QDialog，2026-12-24 按「三个窗口：项目 / 尺寸转化 / 版本转化」改成
    可以直接挂进主窗 QStackedWidget 的一页；`MigrateDialog` 留成薄壳给命令行调试。
    """

    def __init__(self, parent=None, settings: QSettings | None = None, source_pack: str = ""):
        super().__init__(parent)
        self.settings = settings
        self.items: list[dict] = []
        self.proc: QProcess | None = None
        self._applying = False
        self._cancelled = False
        self._log_handle = None
        self._log_path: Path | None = None
        self._roots_loaded = False
        self._scan_summary = ""
        self._scan_thread: VersionScanThread | None = None
        self._scan_token = 0
        # 默认落点（主窗按「项目文件夹\版本转化」或设置里的默认版本转化地址给）
        self._home = ""
        # 源包框打字用的防抖：每次 setText 都会触发 textChanged，
        # 里面要读包算输出目录，连着触发会很顿
        self._guess_timer = QTimer(self)
        self._guess_timer.setSingleShot(True)
        self._guess_timer.setInterval(180)
        self._guess_timer.timeout.connect(self._guess_out)
        self._build()
        # 不在构造时扫版本目录：这一页在软件启动时就建好了，扫盘会拖慢冷启动，
        # 等第一次真正显示（或壳里显式 ensure_roots）再扫
        if source_pack:
            self.set_source(source_pack)

    def ensure_roots(self) -> None:
        """首次需要版本列表时才扫游戏目录。"""
        if not self._roots_loaded:
            self._roots_loaded = True
            self._load_roots()

    def wait_versions(self, timeout_ms: int = 10000) -> bool:
        """阻塞等版本扫描落地（只给测试和命令行壳用；主界面永远异步不阻塞）。

        扫描在 QThread 里跑，结果走信号回主线程，所以这里边转事件循环边等。
        """
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        deadline = time.time() + timeout_ms / 1000.0
        while time.time() < deadline:
            if app is not None:
                app.processEvents()
            if self.items:
                if app is not None:
                    app.processEvents()
                return True
            time.sleep(0.03)
        return bool(self.items)

    def showEvent(self, event) -> None:  # noqa: N802 — Qt 命名
        super().showEvent(event)
        self.ensure_roots()

    # ---------------------------------------------------------------- 外部接口
    def set_source(self, path: str) -> None:
        """主窗切到本页时把当前项目的源包同步过来（跑迁移时不打断）。"""
        path = str(path or "").strip()
        if not path or self.is_busy():
            return
        if self.edit_src.text().strip() != path:
            self.edit_src.setText(path)
        # textChanged 那边已经防抖了，这里只把计时器踢一下，别同步算
        self._schedule_guess_out()

    def _schedule_guess_out(self) -> None:
        """延后 180ms 再算输出目录：打字/切页时不要每次都去读包。"""
        self._guess_timer.start()

    def set_home(self, path: str) -> None:
        """默认落点：主窗给的 <项目文件夹>\\版本转化 或设置里的默认版本转化地址。

        留空 = 沿用旧规则（发布目录按版本命名）。设了之后输出 = <path>\\<版本目录名>。
        """
        path = str(path or "").strip()
        if path == self._home:
            return
        self._home = path
        self._schedule_guess_out()

    def is_busy(self) -> bool:
        return self.proc is not None and self.proc.state() != QProcess.NotRunning

    def can_close(self) -> bool:
        """主窗要关掉时问一句：正在迁移就确认后再杀。"""
        if not self.is_busy():
            return True
        answer = QMessageBox.question(
            self,
            "迁移还在进行",
            "关闭会中止这次迁移。已写入的文件会保留、账本不写。继续关闭吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return False
        self._cancelled = True
        self.proc.kill()
        self.proc.waitForFinished(3000)
        return True

    def shutdown(self) -> None:
        """退出前的收尾：日志句柄要关，不然最后几行丢在缓冲里。"""
        thread = getattr(self, "_scan_thread", None)
        if thread is not None:
            try:
                if thread.isRunning():
                    # VersionScanThread.run() 是纯阻塞的扫盘函数，不跑事件循环，
                    # quit() 对它无效，只能等它自然扫完；等不到就强杀，
                    # 否则 QThread 带着运行中的线程被析构会让进程 abort（0xC0000409）
                    if not thread.wait(8000):
                        thread.terminate()
                        thread.wait(2000)
            except RuntimeError:
                pass  # 线程已跑完并被 Qt 回收，底层对象没了，没什么可等的
            self._scan_thread = None
        handle = getattr(self, "_log_handle", None)
        if handle is not None:
            try:
                handle.close()
            except OSError:
                pass
            self._log_handle = None

    # ---------------------------------------------------------------- 界面
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(10)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)

        # 源包
        grid.addWidget(QLabel("源包（母版）"), 0, 0)
        self.edit_src = QLineEdit()
        self.edit_src.setPlaceholderText("1024x 母包目录")
        self.edit_src.textChanged.connect(self._schedule_guess_out)
        grid.addWidget(self.edit_src, 0, 1)
        btn_src = QPushButton("浏览…")
        btn_src.setFixedWidth(76)
        btn_src.clicked.connect(self._browse_src)
        grid.addWidget(btn_src, 0, 2)

        # 游戏位置
        grid.addWidget(QLabel("游戏位置"), 1, 0)
        self.combo_root = QComboBox()
        self.combo_root.setEditable(True)
        self.combo_root.setMinimumWidth(420)
        self.combo_root.currentIndexChanged.connect(lambda _: self._scan_versions())
        grid.addWidget(self.combo_root, 1, 1)
        btn_root = QPushButton("浏览…")
        btn_root.setFixedWidth(76)
        btn_root.clicked.connect(self._browse_root)
        grid.addWidget(btn_root, 1, 2)

        # 目标版本
        grid.addWidget(QLabel("目标版本"), 2, 0)
        self.combo_ver = QComboBox()
        self.combo_ver.currentIndexChanged.connect(self._on_version_changed)
        grid.addWidget(self.combo_ver, 2, 1)
        self.btn_rescan = QPushButton("重新扫描")
        self.btn_rescan.setFixedWidth(76)
        self.btn_rescan.clicked.connect(self._scan_versions)
        grid.addWidget(self.btn_rescan, 2, 2)

        # 输出目录
        grid.addWidget(QLabel("输出到"), 3, 0)
        self.edit_out = QLineEdit()
        self.edit_out.setPlaceholderText("目标镜像包的完整目录（不存在会自动建）")
        grid.addWidget(self.edit_out, 3, 1)
        btn_out = QPushButton("浏览…")
        btn_out.setFixedWidth(76)
        btn_out.clicked.connect(self._browse_out)
        grid.addWidget(btn_out, 3, 2)

        grid.setColumnStretch(1, 1)

        # 参数收进一张卡：跟「尺寸转化」页的分组卡片保持同一种视觉语法
        param_card = QWidget()
        param_card.setObjectName("cardPanel")
        param_card.setAttribute(Qt.WA_StyledBackground, True)
        card_layout = QVBoxLayout(param_card)
        card_layout.setContentsMargins(14, 12, 14, 12)
        card_layout.setSpacing(8)
        card_layout.addLayout(grid)

        self.lbl_hint = QLabel("")
        self.lbl_hint.setObjectName("pageSubtitle")
        self.lbl_hint.setWordWrap(True)
        card_layout.addWidget(self.lbl_hint)
        root.addWidget(param_card)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.btn_check = QPushButton("预检（不动文件）")
        self.btn_check.setMinimumHeight(32)
        self.btn_check.clicked.connect(lambda: self._run(apply=False))
        self.btn_apply = QPushButton("生成镜像包")
        self.btn_apply.setObjectName("primaryButton")
        self.btn_apply.setMinimumHeight(32)
        self.btn_apply.clicked.connect(lambda: self._run(apply=True))
        self.btn_stop = QPushButton("停止")
        self.btn_stop.setMinimumHeight(32)
        self.btn_stop.setFixedWidth(76)
        self.btn_stop.setEnabled(False)
        self.btn_stop.setToolTip("中止本次迁移：已写入的文件保留，账本不写，下次重跑会覆盖补齐")
        self.btn_stop.clicked.connect(self._stop)
        self.btn_open_out = QPushButton("打开输出目录")
        self.btn_open_out.setMinimumHeight(32)
        self.btn_open_out.setEnabled(False)
        self.btn_open_out.clicked.connect(lambda: _open_folder(Path(self.edit_out.text().strip())))
        bar.addWidget(self.btn_check)
        bar.addWidget(self.btn_apply)
        bar.addWidget(self.btn_stop)
        bar.addStretch(1)
        bar.addWidget(self.btn_open_out)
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
        self.lbl_state.setMinimumWidth(240)
        status_row.addWidget(self.progress, 1)
        status_row.addWidget(self.lbl_state, 0)
        root.addLayout(status_row)

        # 日志也放卡里，跟参数区一样是一块有边的区域，不再是裸文本框
        log_card = QWidget()
        log_card.setObjectName("cardPanel")
        log_card.setAttribute(Qt.WA_StyledBackground, True)
        log_layout = QVBoxLayout(log_card)
        log_layout.setContentsMargins(14, 12, 14, 12)
        log_layout.setSpacing(6)
        log_title = QLabel("运行日志")
        log_title.setObjectName("fieldLabel")
        log_layout.addWidget(log_title)
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setPlaceholderText("预检结果与生成进度会显示在这里")
        log_layout.addWidget(self.log, 1)
        root.addWidget(log_card, 1)

    # ---------------------------------------------------------------- 数据
    def _load_roots(self) -> None:
        self.combo_root.blockSignals(True)
        self.combo_root.clear()
        last = ""
        if self.settings is not None:
            last = str(self.settings.value("migrate/root", "") or "")
        self.combo_root.addItem(ALL_LABEL)
        roots = [str(p) for p in vcat.candidate_roots()]
        if last and last not in roots and Path(last).is_dir():
            roots.insert(0, last)
        for item in roots:
            self.combo_root.addItem(item)
        self.combo_root.blockSignals(False)
        self._scan_versions()

    def _scan_versions(self) -> None:
        """起后台线程扫版本目录；扫盘期间界面立刻可用，结果回来再填。"""
        text = self.combo_root.currentText().strip()
        self._scan_token += 1
        token = self._scan_token
        self.items = []
        self.combo_ver.blockSignals(True)
        self.combo_ver.clear()
        self.combo_ver.addItem("正在识别版本目录…")
        self.combo_ver.blockSignals(False)
        self.combo_ver.setEnabled(False)
        self.btn_rescan.setEnabled(False)
        self.lbl_hint.setText("正在识别版本目录…")
        if text and text != ALL_LABEL and Path(text).exists() and self.settings is not None:
            self.settings.setValue("migrate/root", text)

        thread = VersionScanThread(text, self)
        thread.done.connect(lambda items, t=token: self._fill_versions(items, t))
        thread.failed.connect(lambda msg, t=token: self._scan_failed(msg, t))
        thread.finished.connect(thread.deleteLater)
        self._scan_thread = thread
        thread.start()

    def _scan_failed(self, message: str, token: int) -> None:
        if token != self._scan_token:
            return
        self.combo_ver.setEnabled(True)
        self.btn_rescan.setEnabled(True)
        self.combo_ver.blockSignals(True)
        self.combo_ver.clear()
        self.combo_ver.blockSignals(False)
        self.lbl_hint.setText(f"扫版本目录失败：{message}")

    def _fill_versions(self, items: list, token: int) -> None:
        if token != self._scan_token:
            return  # 用户又换了目录，这批结果作废
        self.combo_ver.setEnabled(True)
        self.btn_rescan.setEnabled(True)
        self.items = list(items or [])
        self.combo_ver.blockSignals(True)
        self.combo_ver.clear()
        usable = 0
        for item in self.items:
            label = vcat.label_of(item)
            self.combo_ver.addItem(label)
            idx = self.combo_ver.count() - 1
            self.combo_ver.setItemData(idx, item, Qt.UserRole)
            if not item["jar"] or not item["version_id"]:
                # 没有 jar 的条目留着让人看见（知道这个目录没东西），但选不了
                model_item = self.combo_ver.model().item(idx)
                if model_item is not None:
                    model_item.setEnabled(False)
            else:
                usable += 1
        self.combo_ver.blockSignals(False)
        self.lbl_hint.setText(
            f"识别到 {len(self.items)} 个版本目录，其中 {usable} 个可用。" if self.items else "这个位置下没有找到版本目录。"
        )
        # 概要单独留一份：切换版本时下面那句 mismatch 提示会覆盖 lbl_hint，
        # 不能把「识别到几个」直接冲掉
        self._scan_summary = self.lbl_hint.text()
        # 默认选第一个可用的
        for i in range(self.combo_ver.count()):
            data = self.combo_ver.itemData(i, Qt.UserRole)
            if data and data.get("jar") and data.get("version_id"):
                self.combo_ver.setCurrentIndex(i)
                break
        self._on_version_changed()
        self._schedule_guess_out()

    def current_item(self) -> dict | None:
        data = self.combo_ver.currentData(Qt.UserRole)
        return data if isinstance(data, dict) else None

    def _on_version_changed(self) -> None:
        item = self.current_item()
        base = getattr(self, "_scan_summary", "")
        if item and item["mismatch"]:
            note = (f"注意：这个目录叫「{item['folder']}」，但 jar 里写的是 {item['version_id']}——按 jar 内容算，"
                    f"别被目录名骗了。")
            self.lbl_hint.setText(f"{base}\n{note}" if base else note)
        elif base:
            self.lbl_hint.setText(base)
        self._guess_out()

    def _guess_out(self) -> None:
        src = self.edit_src.text().strip()
        item = self.current_item()
        if not src or not item or not item["version_id"]:
            return
        target = guess_output(Path(src), item["version_id"])
        if not target.name:
            return
        if self._home:
            # 有默认落点就只借旧规则的目录名，父目录换成默认落点
            target = Path(self._home) / target.name
        self.edit_out.setText(str(target))

    # ---------------------------------------------------------------- 浏览
    def _browse_src(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择源包（1024x 母包）", self.edit_src.text().strip() or str(HERE))
        if path:
            self.edit_src.setText(path)

    def _browse_root(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择游戏位置（.minecraft 或 versions 目录）", self.combo_root.currentText().strip())
        if path:
            self.combo_root.setEditText(path)
            self._scan_versions()

    def _browse_out(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择输出目录", self.edit_out.text().strip() or str(HERE))
        if path:
            self.edit_out.setText(path)

    # ---------------------------------------------------------------- 执行
    def _run(self, apply: bool) -> None:
        if self.proc is not None:
            return
        src = Path(self.edit_src.text().strip())
        item = self.current_item()
        out_text = self.edit_out.text().strip()
        if not src.is_dir():
            self._say("源包目录不存在：" + str(src), "err")
            return
        if not item or not item.get("jar"):
            self._say("先选一个能读到 jar 的目标版本。", "err")
            return
        if apply and not out_text:
            self._say("输出目录不能为空。", "err")
            return

        version = item["version_id"]
        REPORTS.mkdir(exist_ok=True)
        args = [
            "-u",                      # 不缓冲：日志要一行一行到界面
            str(ADAPT),
            "--source", str(src),
            "--jar", item["jar"],
            "--target-version", version,
            "--report", str(REPORTS / f"{version}_迁移预检.txt"),
            "--json", str(REPORTS / f"{version}_迁移计划.json"),
        ]
        if apply:
            args += ["--apply", "--out", out_text]
            out_path = Path(out_text)
            ok, msg = validate_output(src, out_path)
            if not ok:
                self._say("输出目录不对：" + msg, "err")
                self.lbl_state.setText("输出目录不对")
                QMessageBox.warning(self, "输出目录不对", msg)
                return
            if msg:
                self._say(msg, "warn")
            # 落盘前先确认：输出目录里已有东西就会被合并/覆盖
            if out_path.is_dir() and any(out_path.iterdir()):
                answer = QMessageBox.question(
                    self,
                    "输出目录不是空的",
                    f"{out_path}\n\n这个目录里已经有文件。生成会覆盖同名文件，并按上次账本清理残留。继续吗？",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                if answer != QMessageBox.Yes:
                    return

        self._applying = apply
        self._cancelled = False
        self.log.clear()
        self._say(("生成镜像：" if apply else "预检：") + f"{src.name} → {version}（格式 {item['pack_resource']}）")
        self._say(" ".join([Path(_python_exe()).name] + args))
        # 落一份日志：迁移出问题时要能事后翻，而不是只在界面上滚过去
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        self._log_path = LOG_DIR / f"migrate_{time.strftime('%Y%m%d_%H%M%S')}_{version}.txt"
        try:
            self._log_handle = self._log_path.open("a", encoding="utf-8")
            self._log_handle.write(f"# {time.strftime('%Y-%m-%d %H:%M:%S')} "
                                   f"{'apply' if apply else 'check'} {version}\n")
            self._log_handle.write(f"# {' '.join(args)}\n")
            self._log_handle.flush()
        except OSError:
            self._log_handle = None
        diag.audit("migrate.start", mode="apply" if apply else "check", version=version,
                   jar=item["jar"], source=str(src), out=out_text)
        self._set_busy(True)
        self.progress.setRange(0, 0)   # 还没拿到总数，先转圈
        self.lbl_state.setText("启动中…")
        if apply:
            self.btn_open_out.setEnabled(False)

        proc = QProcess(self)
        proc.setProgram(_python_exe())
        proc.setArguments(args)
        proc.setWorkingDirectory(str(HERE))
        proc.setProcessChannelMode(QProcess.MergedChannels)
        proc.readyReadStandardOutput.connect(self._drain)
        proc.finished.connect(self._on_finished)
        proc.errorOccurred.connect(self._on_error)
        self.proc = proc
        proc.start()

    def _on_error(self, err) -> None:
        self._say(f"启动失败：{err}", "err")
        self.lbl_state.setText("启动失败")
        self._reset()

    def _drain(self) -> None:
        if self.proc is None:
            return
        chunk = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        if not chunk:
            return
        handle = getattr(self, "_log_handle", None)
        if handle is not None:
            try:
                handle.write(chunk)
                handle.flush()
            except OSError:
                pass
        self.log.moveCursor(QTextCursor.End)
        self.log.insertPlainText(chunk)
        self.log.moveCursor(QTextCursor.End)
        # 顺手把引擎的阶段/进度行翻译成状态栏与进度条
        for line in chunk.splitlines():
            m = PROG_RE.search(line)
            if m:
                self._set_progress(int(m.group(1)), int(m.group(2)))
                continue
            m = STAGE_RE.search(line)
            if m:
                self.lbl_state.setText(m.group(1).strip())

    def _set_progress(self, done: int, total: int) -> None:
        if total <= 0:
            return
        if self.progress.maximum() != 100:
            self.progress.setRange(0, 100)
        pct = max(0, min(100, int(done * 100 / total)))
        self.progress.setValue(pct)
        self.lbl_state.setText(f"写入中 {done}/{total}")

    def _stop(self) -> None:
        """中止：直接结束进程。已写入的文件保留，账本不写，下次重跑覆盖补齐。"""
        if self.proc is None:
            return
        answer = QMessageBox.question(
            self,
            "停止迁移",
            "停止后已写入的文件会保留，账本不会写；下次重跑会覆盖同名文件并继续补齐。\n确定停止吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self._cancelled = True
        self.lbl_state.setText("正在停止…")
        self.btn_stop.setEnabled(False)
        self.proc.kill()

    def _on_finished(self, code: int, _status) -> None:
        self._drain()
        handle = getattr(self, "_log_handle", None)
        if handle is not None:
            try:
                handle.write(f"\n# 退出码 {code}{'（已停止）' if self._cancelled else ''}\n")
                handle.close()
            except OSError:
                pass
            self._log_handle = None
        diag.audit("migrate.done", code=code, cancelled=self._cancelled,
                   log=str(getattr(self, "_log_path", "") or ""))
        out = Path(self.edit_out.text().strip())
        self.progress.setRange(0, 100)
        if self._cancelled:
            self.progress.setValue(0)
            self.lbl_state.setText("已停止")
            self._say("已停止。已写入的文件保留、账本未写——下次重跑会覆盖同名文件并补齐缺的。", "err")
        elif code == 0:
            self.progress.setValue(100)
            self.lbl_state.setText("完成")
            if self._applying:
                self._say(f"完成。镜像包已生成：{out}", "ok")
                self._say("拿它去派生小分辨率即可（把源包指到这个镜像目录）。", "ok")
                self.btn_open_out.setEnabled(out.is_dir())
            else:
                self._say("预检通过，报告已存到 reports/。", "ok")
        else:
            self.progress.setValue(0)
            self.lbl_state.setText("失败")
            self._say(f"失败（退出码 {code}：{_describe_exit(code)}）。看上面的报错。", "err")
        self._reset()

    def _reset(self) -> None:
        if self.proc is not None:
            self.proc.deleteLater()
            self.proc = None
        self._set_busy(False)

    def _set_busy(self, busy: bool) -> None:
        """运行中锁住所有参数——中途改路径就说不清这次跑的是哪个包了。"""
        for widget in (self.edit_src, self.combo_root, self.combo_ver, self.edit_out, self.btn_rescan):
            widget.setEnabled(not busy)
        self.btn_check.setEnabled(not busy)
        self.btn_apply.setEnabled(not busy)
        self.btn_stop.setEnabled(busy)

    def _say(self, text: str, level: str = "info") -> None:
        color = {"ok": "#2f9e6e", "err": "#c0392b", "warn": "#b8860b"}.get(level, "")
        if color:
            self.log.append(f'<span style="color:{color}">{text}</span>')
        else:
            self.log.append(text)


class MigrateDialog(QDialog):
    """兼容壳：命令行调试和旧测试仍按 `MigrateDialog(...).exec()` 用。

    主界面不再走弹窗（三个窗口里的「版本转化」页直接挂的是 MigratePanel），
    这里只是给 MigratePanel 套一层窗口，并把属性/方法转发出去。
    """

    def __init__(self, parent=None, source_pack: str = "", settings: QSettings | None = None):
        super().__init__(parent)
        self.setWindowTitle("生成其它 MC 版本")
        self.setMinimumSize(820, 600)
        self.panel = MigratePanel(self, settings, source_pack)
        self.panel.ensure_roots()
        # 壳是给命令行调试/旧测试用的：构造完就该拿到版本列表，等扫描落地
        self.panel.wait_versions(10000)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.panel)
        if parent is not None and parent.styleSheet():
            self.setStyleSheet(parent.styleSheet())

    def __getattr__(self, name: str):
        # 只在自身没这个属性时转发给 panel（proc / combo_ver / _run 等）
        panel = self.__dict__.get("panel")
        if panel is not None:
            return getattr(panel, name)
        raise AttributeError(name)

    def reject(self) -> None:
        if not self.panel.can_close():
            return
        super().reject()

    def closeEvent(self, event) -> None:
        if not self.panel.can_close():
            event.ignore()
            return
        self.panel.shutdown()
        super().closeEvent(event)


if __name__ == "__main__":  # 单独打开调试：python migrate_dialog.py <源包>
    from PySide6.QtWidgets import QApplication

    app = QApplication(sys.argv)
    src = sys.argv[1] if len(sys.argv) > 1 else ""
    MigrateDialog(None, src).exec()
