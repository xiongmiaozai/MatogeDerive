# -*- coding: utf-8 -*-
"""「导入 zip」对话框：选目标目录 → 后台解压 → 给出可用作源包的目录。

解压在后台线程（QThread + Worker）里跑：一个 1024 母包 zip 解出来几千个文件、
几百 MB，不能卡界面。优先调本机 Bandizip 命令行，没有/失败回退 zipfile，
具体逻辑在 pack_import.py。
"""
from __future__ import annotations

import traceback
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

import core.pack_import as packi
class ZipExtractWorker(QObject):
    """后台解压一个 zip 到指定目录。"""

    done = Signal(dict)

    def __init__(self, zip_path: Path, project_dir: Path) -> None:
        super().__init__()
        self.zip_path = zip_path
        self.project_dir = project_dir

    @Slot()
    def run(self) -> None:
        try:
            self.done.emit(packi.import_zip(self.zip_path, self.project_dir))
        except Exception:  # noqa: BLE001 — 任何异常都当失败回报，别让线程静默死掉
            self.done.emit(
                {
                    "ok": False,
                    "tool": "",
                    "files": 0,
                    "error": traceback.format_exc(limit=3),
                    "pack_root": None,
                    "project_dir": self.project_dir,
                }
            )


class ZipImportDialog(QDialog):
    """导入 zip：显示 zip 信息、挑一个导入目录、跑解压。

    跑完 `info` 里带 `pack_root`（可直接当源包的目录）与 `project_dir`（项目文件夹）。
    """

    def __init__(
        self,
        parent,
        zip_path: Path,
        target_dir: Path,
        source_hint: str = "",
        has_default_root: bool | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("导入 zip 资源包")
        self.setModal(True)
        self.resize(620, 320)
        if parent is not None and parent.styleSheet():
            self.setStyleSheet(parent.styleSheet())
        self.zip_path = Path(zip_path)
        self.thread: QThread | None = None
        self.worker: ZipExtractWorker | None = None
        self.info: dict = {}
        self._source_hint = source_hint
        self._has_default_root = has_default_root
        self._build()
        self._fill(target_dir)

    # ------------------------------------------------------------ 界面
    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 12)
        outer.setSpacing(10)

        row_zip = QHBoxLayout()
        row_zip.setSpacing(8)
        lbl_zip = QLabel("zip 文件")
        lbl_zip.setMinimumWidth(64)
        self.edit_zip = QLineEdit()
        self.edit_zip.setReadOnly(True)
        self.btn_pick_zip = QPushButton("换一个…")
        self.btn_pick_zip.setFixedWidth(80)
        row_zip.addWidget(lbl_zip)
        row_zip.addWidget(self.edit_zip, 1)
        row_zip.addWidget(self.btn_pick_zip)
        outer.addLayout(row_zip)

        row_dir = QHBoxLayout()
        row_dir.setSpacing(8)
        lbl_dir = QLabel("导入到")
        lbl_dir.setMinimumWidth(64)
        self.edit_dir = QLineEdit()
        self.edit_dir.setMinimumHeight(28)
        self.btn_pick_dir = QPushButton("浏览…")
        self.btn_pick_dir.setFixedWidth(64)
        row_dir.addWidget(lbl_dir)
        row_dir.addWidget(self.edit_dir, 1)
        row_dir.addWidget(self.btn_pick_dir)
        outer.addLayout(row_dir)

        self.lbl_engine = QLabel("")
        self.lbl_engine.setObjectName("hintLabel")
        self.lbl_engine.setWordWrap(True)
        outer.addWidget(self.lbl_engine)

        self.lbl_how = QLabel(
            "解压到「导入到」，再自动找出真正的包根（外层多套一层同名目录会提平，"
            "落盘就是 <导入到>\\{assets, pack.mcmeta}）。"
            "导入完会直接建一个项目，项目文件夹就是「导入到」。"
        )
        self.lbl_how.setObjectName("hintLabel")
        self.lbl_how.setWordWrap(True)
        outer.addWidget(self.lbl_how)

        self.chk_remember = QCheckBox("把这一层目录记为默认保存地址（设置 → 保存位置），下次导入直接用")
        if self._has_default_root is None:
            # 兼容老调用：hint 以「设置」开头 = 用户明确设过默认地址
            self._has_default_root = str(self._source_hint or "").startswith("设置")
        self.chk_remember.setChecked(not self._has_default_root)
        self.chk_remember.setToolTip(
            "勾上后：设置里的「默认保存地址」= 「导入到」往上第三级（形如 <默认保存地址>\\源包\\<包名>），\n"
            "之后 ZIP 导入默认落在 <默认保存地址>\\源包\\<zip 名>，新建项目也用它当项目文件夹根。"
        )
        outer.addWidget(self.chk_remember)

        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        outer.addWidget(self.progress)

        self.lbl_state = QLabel("准备就绪")
        self.lbl_state.setObjectName("hintLabel")
        self.lbl_state.setWordWrap(True)
        outer.addWidget(self.lbl_state)

        outer.addStretch(1)

        row = QHBoxLayout()
        row.addStretch(1)
        self.btn_cancel = QPushButton("取消")
        self.btn_start = QPushButton("开始导入")
        self.btn_start.setObjectName("primaryButton")
        self.btn_start.setMinimumWidth(96)
        row.addWidget(self.btn_cancel)
        row.addWidget(self.btn_start)
        outer.addLayout(row)

        self.btn_start.clicked.connect(self._start)
        self.btn_cancel.clicked.connect(self._on_cancel)
        self.btn_pick_zip.clicked.connect(self._pick_zip)
        self.btn_pick_dir.clicked.connect(self._pick_dir)

    def _fill(self, target_dir: Path) -> None:
        self.edit_zip.setText(str(self.zip_path))
        parts = [f"解压工具：{self._engine_text()}"]
        try:
            size_mb = self.zip_path.stat().st_size / 1048576
            parts.insert(0, f"压缩包 {size_mb:.1f} MB")
        except OSError:
            pass
        hint = str(self._source_hint or "").strip()
        if hint:
            parts.append(f"导入位置来自：{hint}")
        self.lbl_engine.setText("　·　".join(parts))
        self.edit_dir.setText(str(target_dir))

    @staticmethod
    def _engine_text() -> str:
        bz = packi.find_bandizip()
        if bz is not None:
            return f"本机 Bandizip（{bz}），失败会回退内置解压"
        return "内置解压（本机没找到 Bandizip 的 bz.exe）"

    # ------------------------------------------------------------ 交互
    def _pick_zip(self) -> None:
        start = str(self.zip_path.parent if self.zip_path.parent.is_dir() else Path.home())
        path, _ = QFileDialog.getOpenFileName(self, "选择资源包 zip", start, "资源包 (*.zip);;所有文件 (*.*)")
        if not path:
            return
        old_stem = packi.archive_stem(self.zip_path)
        cur = Path(self.edit_dir.text().strip()) if self.edit_dir.text().strip() else None
        self.zip_path = Path(path)
        # 目录还是按旧 zip 名推出来的，就跟着改名；用户手改过的保持原样
        if cur is None or cur.name == old_stem:
            # 当前值形如 <默认保存地址>\源包\<旧名>，退回到「默认保存地址」再按新 zip 名重算
            base = cur.parent.parent if (cur and cur.parent.name == "源包") else (cur.parent if cur else None)
            self.edit_dir.setText(str(packi.default_project_dir(self.zip_path, base)))
        self._fill(Path(self.edit_dir.text().strip() or self.zip_path.parent))

    def _pick_dir(self) -> None:
        start = self.edit_dir.text().strip() or str(Path.home())
        path = QFileDialog.getExistingDirectory(self, "选择导入目录", start)
        if path:
            self.edit_dir.setText(path)

    @property
    def remember_as_default(self) -> bool:
        return self.chk_remember.isChecked()

    def import_target(self) -> Path:
        """用户最终选定的导入目录（「导入到」框里的值）。"""
        return Path(self.edit_dir.text().strip())

    def _set_busy(self, busy: bool) -> None:
        for widget in (self.edit_dir, self.btn_pick_zip, self.btn_pick_dir):
            widget.setEnabled(not busy)
        self.btn_start.setEnabled(not busy)
        self.btn_start.setText("正在导入…" if busy else "开始导入")
        if busy:
            self.progress.setRange(0, 0)  # 不确定进度：转圈
        else:
            self.progress.setRange(0, 1)
            self.progress.setValue(0 if not self.info else 1)

    def _start(self) -> None:
        target_text = self.edit_dir.text().strip()
        if not target_text:
            QMessageBox.warning(self, "还没有导入位置", "填一个导入目录，或者点「浏览…」选一个。")
            return
        target = Path(target_text)
        if not packi.is_archive(self.zip_path):
            QMessageBox.warning(self, "不是 zip", f"「{self.zip_path}」不是 .zip 文件。")
            return
        if target.exists() and any(target.iterdir()):
            answer = QMessageBox.question(
                self,
                "目录里已有内容",
                f"「{target}」里已经有东西了。同名文件会被覆盖，继续吗？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
        self._set_busy(True)
        self.lbl_state.setText("正在解压…（大包要一会儿，界面不会卡）")
        self.thread = QThread(self)
        self.worker = ZipExtractWorker(self.zip_path, target)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.done.connect(self._on_done)
        self.worker.done.connect(self.thread.quit)
        self.thread.start()

    def _on_cancel(self) -> None:
        if self.thread is not None and self.thread.isRunning():
            answer = QMessageBox.question(
                self,
                "正在解压",
                "现在取消会中断解压，已解出的文件会留在「源包」里。继续取消？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
            # Bandizip 是独立进程，Qt 杀不掉它；这里只是不再等结果，先关窗
            self.lbl_state.setText("已取消（后台解压可能还在收尾）")
        self.reject()

    @Slot(dict)
    def _on_done(self, info: dict) -> None:
        self.info = dict(info or {})
        self._set_busy(False)
        if self.info.get("ok"):
            files = self.info.get("files") or 0
            self.lbl_state.setText(
                f"完成：{self.info.get('tool')} 解压 {files} 个文件，包根 {self.info.get('pack_root')}"
            )
            self.accept()
        else:
            self.lbl_state.setText("失败：" + str(self.info.get("error") or "未知原因"))
            QMessageBox.warning(self, "导入失败", str(self.info.get("error") or "未知原因"))

    def closeEvent(self, event) -> None:  # noqa: N802 — Qt 命名
        thread = self.thread
        if thread is not None:
            try:
                if thread.isRunning():
                    thread.quit()
                    thread.wait(3000)
            except RuntimeError:
                pass
            self.thread = None
        super().closeEvent(event)
