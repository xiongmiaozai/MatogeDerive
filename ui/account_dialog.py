# -*- coding: utf-8 -*-
"""软件自己的账号窗口（不是把网站页面塞进来）。

三层关系，别混：
1. 软件账号 = 本机的一份档案（`account.json`，存 token + 昵称）＋ 顶栏上的身份
2. 账号凭据 = texnavi 的账号。软件不存密码，只拿站点签发的 token
3. 放行权在站点：默认走「设备码授权」——软件显示 6 位码，你去网站确认，
   网站决定授权给不给（这正好是"网站能检测到软件账号、选择是否放行"）

游客：本地派生 / 版本迁移 / 导出 / 预览全部不需要登录，软件不加任何本地限制；
登录只用于站点侧能力（投稿、个人主页、创作者申请）。

站点还没开通账号接口时，这里所有网络调用都会得到「站点还没开通账号接口」，
软件保持游客态照常用。
"""

from __future__ import annotations

import sys

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

import store.account_api as accapi
import store.account_store as accstore
import store.mc_identity as mcident
import ui.theme as uitheme
BRAND = "账号"
DEFAULT_BASE = accapi.DEFAULT_BASE


class _Sig(QObject):
    done = Signal(object)
    failed = Signal(str, str)


class _Call(QRunnable):
    """把一次网络调用丢到线程池，结果用信号回主线程。"""

    def __init__(self, fn) -> None:
        super().__init__()
        self.fn = fn
        self.signals = _Sig()

    def run(self) -> None:
        try:
            result = self.fn()
        except accapi.ApiError as exc:
            self._emit(self.signals.failed, exc.kind, exc.friendly())
        except mcident.McError as exc:
            self._emit(self.signals.failed, exc.kind, exc.friendly())
        except Exception as exc:  # noqa: BLE001 — 兜底，别让异常吃掉线程
            self._emit(self.signals.failed, "error", str(exc))
        else:
            self._emit(self.signals.done, result)

    @staticmethod
    def _emit(signal, *args) -> None:
        """窗口已经关掉时信号宿主可能先没了，这里吞掉，别在后台线程炸栈。"""
        try:
            signal.emit(*args)
        except RuntimeError:
            pass


def _avatar_text(name: str) -> str:
    name = (name or "?").strip()
    return name[0].upper() if name else "?"


class AccountDialog(QDialog):
    """三页：游客入口 / 等待网站确认 / 已登录。"""

    state_changed = Signal(str)   # "" 未知 / "游客" / 昵称

    def __init__(self, parent=None, base: str = "") -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{BRAND} · 与「材质领航」同一个账号")
        self.setMinimumSize(560, 470)
        self.resize(620, 520)
        if parent is not None and parent.styleSheet():
            self.setStyleSheet(parent.styleSheet())

        self.pool = QThreadPool.globalInstance()
        self._calls: list[_Call] = []      # 留住引用，否则跑完就被回收
        self._base = accapi.normalize_base(base or DEFAULT_BASE)
        self._data = accstore.load()
        self._mc = mcident.load()
        self._device: dict = {}
        self._poll_count = 0

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(3000)
        self._poll_timer.timeout.connect(self._poll_device)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_header())

        self.pages = QStackedWidget(self)
        self.page_guest = self._build_guest()
        self.page_device = self._build_device()
        self.page_done = self._build_done()
        self.page_mc = self._build_mc()
        for page in (self.page_guest, self.page_device, self.page_done,
                     self.page_mc):
            self.pages.addWidget(page)
        outer.addWidget(self.pages, 1)

        self._refresh()

    # ------------------------------------------------------------ 顶栏
    def _build_header(self) -> QWidget:
        head = QWidget()
        head.setObjectName("pageHeader")
        head.setAttribute(Qt.WA_StyledBackground, True)
        bar = QHBoxLayout(head)
        bar.setContentsMargins(18, 11, 14, 11)
        bar.setSpacing(10)

        title = QLabel(BRAND)
        title.setObjectName("headerTitle")
        bar.addWidget(title, 0, Qt.AlignVCenter)
        sep = QWidget()
        sep.setFixedSize(1, 18)
        sep.setStyleSheet("background: rgba(255,255,255,.26);")
        bar.addWidget(sep, 0, Qt.AlignVCenter)

        self.lbl_state = QLabel("游客")
        self.lbl_state.setObjectName("headerSubtitle")
        bar.addWidget(self.lbl_state, 0, Qt.AlignVCenter)
        bar.addStretch(1)

        # 两套身份互不影响：左边是站点账号（投稿/主页），这个是 Minecraft 正版身份
        self.btn_mc = QPushButton("Minecraft 身份")
        self.btn_mc.setObjectName("headerButton")
        self.btn_mc.setToolTip("填自己的正版玩家名，显示皮肤头像和 UUID（只是查公开资料，不需要密码）")
        self.btn_mc.clicked.connect(self._show_mc)
        bar.addWidget(self.btn_mc, 0, Qt.AlignVCenter)

        self.btn_close = QPushButton("关闭")
        self.btn_close.setObjectName("headerButton")
        self.btn_close.clicked.connect(self.accept)
        bar.addWidget(self.btn_close, 0, Qt.AlignVCenter)
        return head

    # ------------------------------------------------------------ 页 1：游客
    def _build_guest(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(22, 18, 22, 18)
        outer.setSpacing(12)

        intro = QLabel("本地功能不需要账号，游客可以直接用。想投稿、有个人主页，就登同一个「材质领航」账号。")
        intro.setObjectName("hintLabel")
        intro.setWordWrap(True)
        outer.addWidget(intro)

        # 状态如实写在界面上：软件侧做完了，卡在外部（站点接口 / Azure 应用）
        pending = QLabel(
            "账号功能待定：软件这边已经做好，等两件外部的事——\n"
            "· 站点开通 5 个账号接口（契约见 docs/account-api.md）\n"
            "· Minecraft 正版登录要一个 Azure 客户端 ID（portal.azure.com 注册，免费）\n"
            "两件事没到位之前这里是游客态，本机派生 / 迁移 / 预览不受任何影响。"
        )
        pending.setObjectName("hintLabel")
        pending.setWordWrap(True)
        pending.setStyleSheet("color:#b25e00;")
        outer.addWidget(pending)

        # 方式一：设备码（推荐，网站侧控制放行）
        card1 = QFrame()
        card1.setObjectName("cardPanel")
        v1 = QVBoxLayout(card1)
        v1.setContentsMargins(14, 12, 14, 12)
        v1.setSpacing(6)
        t1 = QLabel("在网站上确认（推荐）")
        t1.setObjectName("projectTitle")
        v1.addWidget(t1)
        d1 = QLabel("软件给出 6 位码，你在网站输一次；网站确认后这台电脑才算登录。"
                    "不在软件里输密码。")
        d1.setObjectName("hintLabel")
        d1.setWordWrap(True)
        v1.addWidget(d1)
        self.btn_device = QPushButton("获取 6 位码")
        self.btn_device.setObjectName("primaryButton")
        self.btn_device.clicked.connect(self._start_device)
        row1 = QHBoxLayout()
        row1.addWidget(self.btn_device)
        row1.addStretch(1)
        v1.addLayout(row1)
        outer.addWidget(card1)

        # 方式二：邮箱密码
        card2 = QFrame()
        card2.setObjectName("cardPanel")
        v2 = QVBoxLayout(card2)
        v2.setContentsMargins(14, 12, 14, 12)
        v2.setSpacing(6)
        t2 = QLabel("用邮箱密码直接登录")
        t2.setObjectName("projectTitle")
        v2.addWidget(t2)
        d2 = QLabel("密码只在你点登录时发给站点一次，不写进本机文件。")
        d2.setObjectName("hintLabel")
        d2.setWordWrap(True)
        v2.addWidget(d2)

        self.edit_email = QLineEdit()
        self.edit_email.setPlaceholderText("邮箱")
        self.edit_pwd = QLineEdit()
        self.edit_pwd.setPlaceholderText("密码")
        self.edit_pwd.setEchoMode(QLineEdit.Password)
        self.edit_pwd.returnPressed.connect(self._login_password)
        v2.addWidget(self.edit_email)
        v2.addWidget(self.edit_pwd)
        row2 = QHBoxLayout()
        self.btn_login = QPushButton("登录")
        self.btn_login.setObjectName("primaryButton")
        self.btn_login.clicked.connect(self._login_password)
        self.btn_register = QPushButton("去官网注册")
        self.btn_register.setObjectName("ghostButton")
        self.btn_register.clicked.connect(self._open_register)
        row2.addWidget(self.btn_login)
        row2.addWidget(self.btn_register)
        row2.addStretch(1)
        v2.addLayout(row2)
        outer.addWidget(card2)

        self.lbl_err = QLabel("")
        self.lbl_err.setObjectName("hintLabel")
        self.lbl_err.setWordWrap(True)
        outer.addWidget(self.lbl_err)

        outer.addStretch(1)
        self.lbl_base = QLabel("")
        self.lbl_base.setObjectName("hintLabel")
        self.lbl_base.setWordWrap(True)
        outer.addWidget(self.lbl_base)
        return page

    # ------------------------------------------------------------ 页 2：设备码
    def _build_device(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(22, 22, 22, 22)
        v.setSpacing(12)
        v.addStretch(1)

        tip = QLabel("把这串码填到网站，确认授权后这里会自动变成已登录")
        tip.setObjectName("hintLabel")
        tip.setAlignment(Qt.AlignCenter)
        v.addWidget(tip)

        self.lbl_code = QLabel("------")
        self.lbl_code.setAlignment(Qt.AlignCenter)
        self.lbl_code.setStyleSheet(
            "font-size:34px;font-weight:700;letter-spacing:8px;")
        v.addWidget(self.lbl_code)

        self.lbl_device_state = QLabel("正在申请…")
        self.lbl_device_state.setObjectName("hintLabel")
        self.lbl_device_state.setAlignment(Qt.AlignCenter)
        self.lbl_device_state.setWordWrap(True)
        v.addWidget(self.lbl_device_state)

        row = QHBoxLayout()
        row.addStretch(1)
        self.btn_copy = QPushButton("复制码")
        self.btn_copy.clicked.connect(self._copy_code)
        self.btn_open_verify = QPushButton("打开确认页")
        self.btn_open_verify.setObjectName("primaryButton")
        self.btn_open_verify.clicked.connect(self._open_verify)
        self.btn_cancel_device = QPushButton("取消")
        self.btn_cancel_device.setObjectName("ghostButton")
        self.btn_cancel_device.clicked.connect(self._cancel_device)
        for btn in (self.btn_copy, self.btn_open_verify, self.btn_cancel_device):
            row.addWidget(btn)
        row.addStretch(1)
        v.addLayout(row)
        v.addStretch(1)
        return page

    # ------------------------------------------------------------ 页 3：已登录
    def _build_done(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(22, 22, 22, 22)
        v.setSpacing(12)
        v.addStretch(1)

        row = QHBoxLayout()
        row.addStretch(1)
        self.lbl_avatar = QLabel("?")
        self.lbl_avatar.setAlignment(Qt.AlignCenter)
        self.lbl_avatar.setFixedSize(64, 64)
        row.addWidget(self.lbl_avatar)
        row.addStretch(1)
        v.addLayout(row)

        self.lbl_who = QLabel("")
        self.lbl_who.setAlignment(Qt.AlignCenter)
        self.lbl_who.setStyleSheet("font-size:19px;font-weight:700;")
        v.addWidget(self.lbl_who)

        self.lbl_sub = QLabel("")
        self.lbl_sub.setObjectName("hintLabel")
        self.lbl_sub.setAlignment(Qt.AlignCenter)
        self.lbl_sub.setWordWrap(True)
        v.addWidget(self.lbl_sub)

        row2 = QHBoxLayout()
        row2.addStretch(1)
        self.btn_profile = QPushButton("打开我的主页")
        self.btn_profile.setObjectName("primaryButton")
        self.btn_profile.clicked.connect(self._open_profile)
        self.btn_logout = QPushButton("退出登录")
        self.btn_logout.setObjectName("dangerButton")
        self.btn_logout.clicked.connect(self._logout)
        for btn in (self.btn_profile, self.btn_logout):
            row2.addWidget(btn)
        row2.addStretch(1)
        v.addLayout(row2)
        v.addStretch(1)
        return page

    # ------------------------------------------------------------ 页 4：Minecraft 身份
    def _build_mc(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(22, 18, 22, 18)
        outer.setSpacing(12)

        back = QHBoxLayout()
        self.btn_mc_back = QPushButton("← 返回站点账号")
        self.btn_mc_back.setObjectName("ghostButton")
        self.btn_mc_back.clicked.connect(self._back_to_account)
        back.addWidget(self.btn_mc_back)
        back.addStretch(1)
        outer.addLayout(back)

        intro = QLabel("填自己的正版玩家名，软件去 Mojang 查公开资料：皮肤头像和正版 UUID。"
                       "不用密码、不用登录——它只证明「这个名字对应哪个账号」，"
                       "不代表这个号是你的。")
        intro.setObjectName("hintLabel")
        intro.setWordWrap(True)
        outer.addWidget(intro)

        mc_pending = QLabel(
            "微软账号登录（能证明“这号是你的”）待定：要一个 Azure 应用的客户端 ID。"
            "没拿到之前，这里只能按名字查公开档案（皮肤 + UUID），不需要密码。")
        mc_pending.setObjectName("hintLabel")
        mc_pending.setWordWrap(True)
        mc_pending.setStyleSheet("color:#b25e00;")
        outer.addWidget(mc_pending)

        card = QFrame()
        card.setObjectName("cardPanel")
        cv = QVBoxLayout(card)
        cv.setContentsMargins(14, 12, 14, 12)
        cv.setSpacing(8)
        title = QLabel("正版玩家名")
        title.setObjectName("projectTitle")
        cv.addWidget(title)
        row = QHBoxLayout()
        self.edit_mc_name = QLineEdit()
        self.edit_mc_name.setPlaceholderText("区分大小写，例如 Notch")
        self.edit_mc_name.setMaxLength(16)
        self.edit_mc_name.returnPressed.connect(self._lookup_mc)
        self.btn_mc_lookup = QPushButton("查询")
        self.btn_mc_lookup.setObjectName("primaryButton")
        self.btn_mc_lookup.clicked.connect(self._lookup_mc)
        row.addWidget(self.edit_mc_name, 1)
        row.addWidget(self.btn_mc_lookup, 0)
        cv.addLayout(row)
        outer.addWidget(card)

        # 结果卡：有身份才显示，避免空壳占位
        self.mc_result = QFrame()
        self.mc_result.setObjectName("cardPanel")
        rv = QVBoxLayout(self.mc_result)
        rv.setContentsMargins(14, 12, 14, 12)
        rv.setSpacing(8)

        head_row = QHBoxLayout()
        head_row.setSpacing(14)
        self.lbl_mc_head = QLabel()
        self.lbl_mc_head.setFixedSize(96, 96)
        self.lbl_mc_head.setAlignment(Qt.AlignCenter)
        head_row.addWidget(self.lbl_mc_head, 0, Qt.AlignTop)

        info = QVBoxLayout()
        info.setSpacing(3)
        self.lbl_mc_name = QLabel("—")
        self.lbl_mc_name.setStyleSheet("font-size:19px;font-weight:700;")
        info.addWidget(self.lbl_mc_name)
        self.lbl_mc_uuid = QLabel("")
        self.lbl_mc_uuid.setObjectName("hintLabel")
        self.lbl_mc_uuid.setTextInteractionFlags(Qt.TextSelectableByMouse)
        info.addWidget(self.lbl_mc_uuid)
        self.lbl_mc_note = QLabel("")
        self.lbl_mc_note.setObjectName("hintLabel")
        self.lbl_mc_note.setWordWrap(True)
        info.addWidget(self.lbl_mc_note)
        info.addStretch(1)
        head_row.addLayout(info, 1)
        rv.addLayout(head_row)

        btns = QHBoxLayout()
        self.btn_mc_copy = QPushButton("复制 UUID")
        self.btn_mc_copy.clicked.connect(self._copy_mc_uuid)
        self.btn_mc_skin = QPushButton("打开皮肤页")
        self.btn_mc_skin.setObjectName("ghostButton")
        self.btn_mc_skin.clicked.connect(self._open_mc_skin)
        self.btn_mc_clear = QPushButton("清除")
        self.btn_mc_clear.setObjectName("ghostButton")
        self.btn_mc_clear.clicked.connect(self._clear_mc)
        for btn in (self.btn_mc_copy, self.btn_mc_skin, self.btn_mc_clear):
            btns.addWidget(btn)
        btns.addStretch(1)
        rv.addLayout(btns)
        outer.addWidget(self.mc_result)

        self.lbl_mc_err = QLabel("")
        self.lbl_mc_err.setObjectName("hintLabel")
        self.lbl_mc_err.setWordWrap(True)
        outer.addWidget(self.lbl_mc_err)

        outer.addStretch(1)
        return page

    def _show_mc(self) -> None:
        self.lbl_mc_err.setText("")
        self._refresh_mc()
        self.pages.setCurrentWidget(self.page_mc)
        self.edit_mc_name.setFocus()

    def _back_to_account(self) -> None:
        self._refresh()
        if self.pages.currentWidget() is self.page_mc:
            self.pages.setCurrentWidget(self.page_guest)

    def _lookup_mc(self) -> None:
        name = self.edit_mc_name.text().strip()
        if not name:
            self.lbl_mc_err.setText("● 先填一个玩家名")
            return
        self.btn_mc_lookup.setEnabled(False)
        self.btn_mc_lookup.setText("查询中…")
        self.lbl_mc_err.setText("")
        self._call(lambda: mcident.lookup(name), self._mc_found, self._mc_failed)

    def _mc_found(self, info) -> None:
        self.btn_mc_lookup.setEnabled(True)
        self.btn_mc_lookup.setText("查询")
        self.lbl_mc_err.setText("")
        skin_url = str((info or {}).get("skin_url") or "")
        if skin_url:
            self._call(lambda: mcident.head_png(skin_url),
                       lambda _b: self._mc_saved(info),
                       lambda _k, _m: self._mc_saved(info))
        else:
            self._mc_saved(info)

    def _mc_saved(self, info) -> None:
        self._mc = mcident.save(info or {})
        self._refresh_mc()
        self.lbl_mc_err.setText("● 已记住这台电脑用的正版身份（随时可以清除）")

    def _mc_failed(self, kind: str, message: str) -> None:
        self.btn_mc_lookup.setEnabled(True)
        self.btn_mc_lookup.setText("查询")
        self.lbl_mc_err.setText(f"● {message}")

    def _copy_mc_uuid(self) -> None:
        uuid = str(getattr(self, "_mc", {}).get("uuid_dashed") or "")
        if uuid:
            QGuiApplication.clipboard().setText(uuid)
            self.lbl_mc_err.setText("● UUID 已复制：" + uuid)

    def _open_mc_skin(self) -> None:
        name = str(getattr(self, "_mc", {}).get("name") or "")
        if name:
            QDesktopServices.openUrl(
                QUrl(f"https://namemc.com/profile/{name}"))

    def _clear_mc(self) -> None:
        mcident.clear()
        self._mc = mcident.load()
        self.edit_mc_name.clear()
        self.lbl_mc_err.setText("")
        self._refresh_mc()

    def _refresh_mc(self) -> None:
        self._mc = mcident.load()
        has = mcident.has_identity(self._mc)
        self.mc_result.setVisible(has)
        if not has:
            return
        name = str(self._mc.get("name") or "")
        self.lbl_mc_name.setText(name or "—")
        self.lbl_mc_uuid.setText(str(self._mc.get("uuid_dashed") or ""))
        self.lbl_mc_note.setText(
            "皮肤模型：" + ("细臂（Alex）" if self._mc.get("slim") else "经典（Steve）"))
        if mcident.HEAD_PNG.is_file():
            pix = QPixmap(str(mcident.HEAD_PNG))
            if not pix.isNull():
                self.lbl_mc_head.setPixmap(
                    pix.scaled(96, 96, Qt.KeepAspectRatio, Qt.SmoothTransformation))
                self.lbl_mc_head.setStyleSheet("border-radius:8px;")
        else:
            self.lbl_mc_head.setText(name[:1].upper() if name else "?")
            self.lbl_mc_head.setStyleSheet("font-size:28px;font-weight:700;")
        if not self.edit_mc_name.text().strip():
            self.edit_mc_name.setText(name)

    # ------------------------------------------------------------ 网络
    def _call(self, fn, on_done, on_fail) -> None:
        call = _Call(fn)
        call.signals.done.connect(on_done)
        call.signals.failed.connect(on_fail)
        self._calls.append(call)
        # 只清已经跑完的，别把还在跑的那条回收掉（那会把它的信号宿主一起删了）
        if len(self._calls) > 40:
            keep = []
            for item in self._calls[-20:]:
                keep.append(item)
            self._calls = keep
        self.pool.start(call)

    def _fail(self, kind: str, message: str) -> None:
        self.lbl_err.setText(f"● {message}")
        if kind == "unavailable":
            self.lbl_err.setText(
                f"● {message}——现在的地址是 {self._base}。"
                "站点开放接口后这里会直接可用；本机其它功能不受影响。")
        self.btn_device.setEnabled(True)
        self.btn_login.setEnabled(True)

    # ------------------------------------------------------------ 设备码
    def _start_device(self) -> None:
        self.btn_device.setEnabled(False)
        self.lbl_err.setText("正在向站点申请授权码…")
        self.pages.setCurrentWidget(self.page_device)
        self.lbl_code.setText("------")
        self.lbl_device_state.setText("正在申请…")
        self._call(lambda: accapi.device_code(self._base),
                   self._got_device, self._device_failed)

    def _got_device(self, info) -> None:
        self._device = info or {}
        self._poll_count = 0
        self.lbl_code.setText(str(self._device.get("user_code") or "------"))
        self.lbl_device_state.setText("等待网站在确认…（会自动检查）")
        interval = int(self._device.get("interval") or 3)
        self._poll_timer.start(max(2, interval) * 1000)
        self._open_verify()
        self.btn_device.setEnabled(True)

    def _device_failed(self, kind: str, message: str) -> None:
        self.pages.setCurrentWidget(self.page_guest)
        self._fail(kind, message)

    def _poll_device(self) -> None:
        code = str(self._device.get("device_code") or "")
        if not code:
            self._poll_timer.stop()
            return
        self._poll_count += 1
        limit = int(self._device.get("expires_in") or 300)
        if self._poll_count * 3 > limit:
            self._poll_timer.stop()
            self.lbl_device_state.setText("这串码过期了，重新获取一次")
            return
        self._call(lambda: accapi.device_token(self._base, code),
                   self._device_polled, self._device_poll_failed)

    def _device_polled(self, result) -> None:
        if result is None:
            self.lbl_device_state.setText("还没确认…在网站上点一下允许")
            return
        self._poll_timer.stop()
        self._complete_login(result)

    def _device_poll_failed(self, kind: str, message: str) -> None:
        self._poll_timer.stop()
        self.lbl_device_state.setText(f"● {message}")
        self.pages.setCurrentWidget(self.page_guest)
        self._fail(kind, message)

    def _cancel_device(self) -> None:
        self._poll_timer.stop()
        self._device = {}
        self.pages.setCurrentWidget(self.page_guest)

    def _copy_code(self) -> None:
        code = str(self._device.get("user_code") or "")
        if code:
            QGuiApplication.clipboard().setText(code)
            self.lbl_device_state.setText("已复制，去网站填上就行")

    def _open_verify(self) -> None:
        url = str(self._device.get("verify_url") or (self._base + "/device"))
        QDesktopServices.openUrl(QUrl(url))

    # ------------------------------------------------------------ 密码登录
    def _login_password(self) -> None:
        email = self.edit_email.text().strip()
        pwd = self.edit_pwd.text()
        if not email or not pwd:
            self.lbl_err.setText("● 邮箱和密码都要填")
            return
        self.btn_login.setEnabled(False)
        self.lbl_err.setText("正在登录…")
        self._call(lambda: accapi.login_password(self._base, email, pwd),
                   self._complete_login, self._login_failed)

    def _login_failed(self, kind: str, message: str) -> None:
        self.btn_login.setEnabled(True)
        if kind == "unauthorized":
            message = "邮箱或密码不对"
        self._fail(kind, message)

    # ------------------------------------------------------------ 登录成功
    def _complete_login(self, result) -> None:
        token = str((result or {}).get("access_token") or "")
        user = dict((result or {}).get("user") or {})
        self._data = accstore.save(token, user, self._base)
        self.edit_pwd.clear()
        self.lbl_err.setText("")
        self._refresh()
        name = str(user.get("name") or user.get("nickname") or "已登录")
        self.state_changed.emit(name)

    def _logout(self) -> None:
        token = str(self._data.get("token") or "")
        accstore.clear()
        self._data = accstore.load()
        self._refresh()
        self.state_changed.emit("游客")
        if token:
            self._call(lambda: accapi.logout(self._base, token),
                       lambda _r: None, lambda _k, _m: None)

    # ------------------------------------------------------------ 渲染
    def _refresh(self) -> None:
        signed = accstore.signed_in(self._data)
        user = dict(self._data.get("user") or {})
        name = str(user.get("name") or user.get("nickname") or "")
        self.lbl_base.setText(f"账号服务：{self._base}")
        if signed:
            self.lbl_state.setText(f"已登录 · {name or '已登录'}")
            self.lbl_avatar.setText(_avatar_text(name or "?"))
            # 头像跟着主窗的强调色走，别用写死的蓝——界面上只有一种强调色
            parent = self.parent()
            accent = str(getattr(parent, "_accent", "") or "blue")
            theme = str(getattr(parent, "_theme", "dark"))
            color = uitheme.accent_base(theme, accent)
            try:
                r, g, b = uitheme._hex_to_rgb(color)
                fg = "#0b1220" if (0.299 * r + 0.587 * g + 0.114 * b) > 150 else "#ffffff"
            except (ValueError, IndexError):
                fg = "#ffffff"
            self.lbl_avatar.setStyleSheet(
                f"background:{color};color:{fg};border-radius:32px;"
                f"font-size:24px;font-weight:700;")
            self.lbl_who.setText(name or "已登录")
            email = str(user.get("email") or "")
            self.lbl_sub.setText(email or str(user.get("id") or ""))
            self.pages.setCurrentWidget(self.page_done)
        else:
            self.lbl_state.setText("游客")
            self.pages.setCurrentWidget(self.page_guest)
        self._refresh_mc()
        return

    def is_logged_in(self) -> bool:
        return accstore.signed_in(self._data)

    # ------------------------------------------------------------ 跳转
    def _open_register(self) -> None:
        QDesktopServices.openUrl(QUrl(self._base + "/creators"))

    def _open_profile(self) -> None:
        user = dict(self._data.get("user") or {})
        slug = str(user.get("slug") or user.get("name") or "")
        url = f"{self._base}/{slug}" if slug else self._base
        QDesktopServices.openUrl(QUrl(url))

    def closeEvent(self, event) -> None:  # noqa: N802
        self._poll_timer.stop()
        super().closeEvent(event)


if __name__ == "__main__":  # 单窗口调试
    from PySide6.QtWidgets import QApplication

    app = QApplication(sys.argv)
    dlg = AccountDialog()
    dlg.state_changed.connect(lambda s: print("state:", s))
    dlg.show()
    sys.exit(app.exec())
