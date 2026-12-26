# -*- coding: utf-8 -*-
"""关于 / 官网：在软件里加载「材质领航」上的作者页。

这个页面只有一件事，但网络和浏览器内核都不听话，所以稳定性分四层兜：
1. 磁盘缓存 + 固定 UA：第二次打开只拉增量，站点也更容易走正常路由
2. 加载超时看门狗：12 秒还没好就主动停掉，别让用户对着白屏等
3. 失败自动重试一次：网络抖一下不至于直接掉到兜底页
4. 渲染进程崩溃自愈：Chromium 子进程偶发退出时自动重载，最多两次

QtWebEngine 只在这个模块 import，derive_app 那边延迟到点「关于」才加载。
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QProgressBar,
                               QPushButton, QVBoxLayout, QWidget)

if __package__ in (None, ""):  # 直接以脚本方式跑（python core/xxx.py）时先把根补进 sys.path
    import sys as _sys0
    from pathlib import Path as _p0
    _sys0.path.insert(0, str(_p0(__file__).resolve().parent.parent))

from paths import ROOT

# 作者页优先（两个作品都在上面）；首页作「首页」按钮目标
SITE_URL = "https://texnavi.com/matoge"
HOME_URL = "https://texnavi.com"
BRAND = "MatogeDerive"
TAGLINE = "材质创作专业软件"

# 缓存放在工具目录下，跟 logs / thumb_cache 并列，想清就删
CACHE_DIR = ROOT / "webcache"

# 用普通桌面 Chrome 的 UA：Chromium 默认 UA 里带 QtWebEngine 字样，
# 少数站点会因此走不同的路由或直接拦掉
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")

LOAD_TIMEOUT_MS = 12000
MAX_AUTO_RETRY = 1
MAX_CRASH_RELOAD = 2

FALLBACK = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<style>
  body{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;
       font:14px/1.8 "Microsoft YaHei UI","PingFang SC",sans-serif;
       background:#e8eef7;color:#15181e}
  .card{background:#fff;border:1px solid #e2e7ef;border-radius:14px;padding:26px 32px;
        max-width:540px;box-shadow:0 1px 3px rgba(16,24,40,.06)}
  h1{font-size:18px;margin:0 0 6px}
  .sub{color:#667085;font-size:12px;margin-bottom:16px}
  .row{font-size:13px;margin:4px 0}
  .row b{font-weight:600}
  code{font-family:Consolas,Menlo,monospace;font-size:12px;background:#f2f4f8;
       padding:2px 6px;border-radius:5px}
  .why{margin:14px 0 0;padding:10px 12px;background:#fff7e8;border:1px solid #f3ddb5;
       border-radius:9px;color:#8a5a00;font-size:12px}
  .tip{margin-top:14px;padding-top:12px;border-top:1px solid #eef1f6;color:#9aa3b2;font-size:12px}
</style></head><body><div class="card">
  <h1>MatogeDerive</h1>
  <div class="sub">材质创作专业软件 · 1024x 母包派生工具</div>
  <div class="row">作者：<b>Matoge</b></div>
  <div class="row">作者页：<code>texnavi.com/matoge</code></div>
  <div class="row">站点首页：<code>texnavi.com</code></div>
  <div class="why">{{REASON}}</div>
  <div class="tip">点上方「刷新」重试；也可以点「在浏览器打开」，用系统浏览器看。</div>
</div></body></html>"""

_PROFILE: QWebEngineProfile | None = None


def _internal(url: QUrl) -> bool:
    """本站链接（含图片 CDN）算内链，其它一律外部浏览器。"""
    host = (url.host() or "").lower()
    if not host:
        return url.scheme() in ("", "about")
    return host == "texnavi.com" or host.endswith(".texnavi.com")


class _Page(QWebEnginePage):
    """站外链接交给系统浏览器，站内链接留在窗口里。

    这两件事必须在这一层判断：页面里既有 `target="_blank"` 的链接（走
    newWindowRequested），也有普通 `<a href>`（走 acceptNavigationRequest），
    漏掉任何一条表现都是"点了没反应"。
    """

    def __init__(self, profile, parent=None) -> None:
        super().__init__(profile, parent)
        # 外链已经交给系统浏览器了，这里要记住"下一次导航别真的过去"
        self.block_next = ""

    def acceptNavigationRequest(self, url, nav_type, is_main_frame):  # noqa: N802 — Qt 命名
        if self.block_next and url.toString() == self.block_next:
            self.block_next = ""
            return False
        try:
            clicked = nav_type == QWebEnginePage.NavigationType.NavigationTypeLinkClicked
        except Exception:  # noqa: BLE001 — 老版本是扁平枚举
            clicked = nav_type == QWebEnginePage.NavigationTypeLinkClicked
        if clicked and is_main_frame and url.scheme() in ("http", "https"):
            if not _internal(url):
                QDesktopServices.openUrl(url)
                return False
        # mailto: / file: 之类不进浏览器内核，直接交给系统
        if is_main_frame and url.scheme() not in ("", "http", "https", "about", "data"):
            QDesktopServices.openUrl(url)
            return False
        return True


def shared_profile() -> QWebEngineProfile:
    """全局共用一个带磁盘缓存的 profile：反复开关对话框不会每次重新下载。"""
    global _PROFILE
    if _PROFILE is None:
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        profile = QWebEngineProfile("matoge-about")
        try:
            profile.setPersistentStoragePath(str(CACHE_DIR))
            profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.DiskHttpCache)
            profile.setHttpCacheMaximumSize(96 * 1024 * 1024)
            # 登录状态要留得住：早前是 NoPersistentCookies，网页里登录完一关窗口
            # cookie 就没了，下次进官网又是未登录（2026-12-24 用户报）
            profile.setPersistentCookiesPolicy(
                QWebEngineProfile.PersistentCookiesPolicy.AllowPersistentCookies)
        except Exception:  # noqa: BLE001 — 老版本 API 差异，退化成内存缓存
            pass
        profile.setHttpUserAgent(UA)
        _PROFILE = profile
    return _PROFILE


class AboutDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"关于 {BRAND}")
        self.setMinimumSize(760, 520)
        self.resize(1180, 820)
        if parent is not None and parent.styleSheet():
            self.setStyleSheet(parent.styleSheet())

        self._retries = 0
        self._crash_reloads = 0
        self._loading = False
        self._fallback_on = False
        # setHtml 出来的兜底页也会触发 loadFinished(ok=True)，
        # 用它标记"这次成功是本地页，不是官网"
        self._expect_fallback = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_header())

        # 顶部一条细进度条：加载时出现，完成后收起（不占布局高度）
        self.bar = QProgressBar(self)
        self.bar.setRange(0, 100)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(3)
        self.bar.setObjectName("loadBar")
        self.bar.hide()
        outer.addWidget(self.bar)

        self.view = QWebEngineView(self)
        self.page = _Page(shared_profile(), self)
        # 明确给页面一个不透明底色：默认透明合成时，父窗口每次重绘
        # （主窗有背景图 + 半透明档）都会连带 webview 一起刷，输入框里打字就闪
        self.page.setBackgroundColor(QColor("#ffffff"))
        self.view.setStyleSheet("QWebEngineView { background: #ffffff; border: none; }")
        self.view.setPage(self.page)
        outer.addWidget(self.view, 1)

        # 加载中的遮罩：贴着 webview 居中，加载完就藏
        self.veil = QLabel("正在连接「材质领航」…", self.view)
        self.veil.setAlignment(Qt.AlignCenter)
        self.veil.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.veil.setStyleSheet(
            "QLabel{color:#667085;font-size:13px;background:transparent;}")

        self.page.loadStarted.connect(self._on_started)
        self.page.loadProgress.connect(self.bar.setValue)
        self.page.loadFinished.connect(self._on_finished)
        self.page.renderProcessTerminated.connect(self._on_render_gone)
        self.page.newWindowRequested.connect(self._on_new_window)

        # 超时看门狗：网络卡住时 loadFinished 可能永远不来
        self.watchdog = QTimer(self)
        self.watchdog.setSingleShot(True)
        self.watchdog.timeout.connect(self._on_timeout)

        self._go(SITE_URL)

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
        self.lbl_state = QLabel(f"{TAGLINE} · 官方页面")
        self.lbl_state.setObjectName("headerSubtitle")
        bar.addWidget(self.lbl_state, 0, Qt.AlignVCenter)
        bar.addStretch(1)

        self.btn_home = QPushButton("首页")
        self.btn_home.setObjectName("headerButton")
        self.btn_home.setToolTip("回到「材质领航」首页")
        bar.addWidget(self.btn_home, 0, Qt.AlignVCenter)

        self.btn_reload = QPushButton("刷新")
        self.btn_reload.setObjectName("headerButton")
        bar.addWidget(self.btn_reload, 0, Qt.AlignVCenter)

        self.btn_browser = QPushButton("在浏览器打开")
        self.btn_browser.setObjectName("headerButton")
        bar.addWidget(self.btn_browser, 0, Qt.AlignVCenter)

        self.btn_close = QPushButton("关闭")
        self.btn_close.setObjectName("headerButton")
        bar.addWidget(self.btn_close, 0, Qt.AlignVCenter)

        self.btn_home.clicked.connect(lambda: self._go(HOME_URL))
        self.btn_reload.clicked.connect(self._reload)
        self.btn_browser.clicked.connect(self._open_external)
        self.btn_close.clicked.connect(self.close)
        return head

    # ------------------------------------------------------------ 加载
    def _go(self, url: str) -> None:
        self._fallback_on = False
        self._expect_fallback = False
        self._retries = 0
        self._begin_loading()
        self.view.setUrl(QUrl(url))

    def _begin_loading(self) -> None:
        self._loading = True
        self.bar.setValue(0)
        self.bar.show()
        self.veil.setText("正在连接「材质领航」…")
        self.veil.show()
        self.veil.raise_()
        self.lbl_state.setText(f"{TAGLINE} · 正在加载")
        self.btn_reload.setEnabled(False)
        self.watchdog.start(LOAD_TIMEOUT_MS)

    def _end_loading(self, note: str) -> None:
        self._loading = False
        self.watchdog.stop()
        self.bar.hide()
        self.veil.hide()
        self.lbl_state.setText(f"{TAGLINE} · {note}")
        self.btn_reload.setEnabled(True)

    def _on_started(self) -> None:
        self._loading = True
        self.bar.show()

    def _on_finished(self, ok: bool) -> None:
        if ok:
            if self._expect_fallback:
                self._expect_fallback = False
                self._fallback_on = True
                self._end_loading("官网没连上，已显示本地说明页")
                return
            self._retries = 0
            self._fallback_on = False
            self._end_loading("官方页面")
            return
        # 第一次失败先自己再试一遍，很多是 DNS / TLS 的一次性抖动
        if self._retries < MAX_AUTO_RETRY and not self._fallback_on:
            self._retries += 1
            self.veil.setText("连接失败，正在重试…")
            self.veil.show()
            self.veil.raise_()
            QTimer.singleShot(1200, lambda: self.view.setUrl(QUrl(SITE_URL)))
            return
        self._show_fallback("页面没有加载成功（连接被重置或被拒绝）。")

    def _on_timeout(self) -> None:
        if not self._loading:
            return
        self.view.stop()
        self._show_fallback(f"等了 {LOAD_TIMEOUT_MS // 1000} 秒还没加载完，已停止重试。")

    def _on_render_gone(self, status, code) -> None:
        """Chromium 渲染进程退出：自动重载，别让用户看到一片灰。"""
        if self._crash_reloads < MAX_CRASH_RELOAD:
            self._crash_reloads += 1
            self._end_loading(f"渲染进程重启（第 {self._crash_reloads} 次），正在重载")
            QTimer.singleShot(600, lambda: self.view.setUrl(QUrl(SITE_URL)))
            return
        self._show_fallback("浏览器内核反复退出，这一页先停掉，避免影响主程序。"
                            "建议点「在浏览器打开」用系统浏览器看。")

    def _on_new_window(self, request) -> None:
        """target=_blank 的链接：站内同窗口打开，站外交给系统浏览器。

        无论走哪条路都必须 openIn 收尾，否则 Chromium 会一直挂着这次点击
        —— 表现就是"点了没反应"。
        """
        try:
            url = request.requestedUrl()
        except Exception:  # noqa: BLE001
            url = QUrl(SITE_URL)
        if not _internal(url):
            QDesktopServices.openUrl(url)
            # 让紧接着的导航被 acceptNavigationRequest 拦掉，页面停在原地
            try:
                self.page.block_next = url.toString()
            except Exception:  # noqa: BLE001
                pass
        request.openIn(self.page)

    # ------------------------------------------------------------ 兜底
    def _show_fallback(self, reason: str) -> None:
        self._fallback_on = True
        self._expect_fallback = True
        self._end_loading("没连上官网")
        html = FALLBACK.replace("{{REASON}}", reason)
        self.view.setHtml(html, QUrl(HOME_URL))

    def _reload(self) -> None:
        if self._fallback_on:
            self._expect_fallback = False
            self._go(SITE_URL)
            return
        url = self.view.url().toString() or SITE_URL
        self._go(url if url.startswith("http") else SITE_URL)

    def _open_external(self) -> None:
        url = self.view.url().toString() or SITE_URL
        if not url.startswith("http"):
            url = SITE_URL
        QDesktopServices.openUrl(QUrl(url))

    # ------------------------------------------------------------ 布局钩子
    def resizeEvent(self, event) -> None:  # noqa: N802 — Qt 命名
        super().resizeEvent(event)
        if self.veil.isVisible():
            self.veil.setGeometry(0, 0, self.view.width(), self.view.height())

    def showEvent(self, event) -> None:  # noqa: N802 — Qt 命名
        super().showEvent(event)
        if self.veil.isVisible():
            self.veil.setGeometry(0, 0, self.view.width(), self.view.height())
