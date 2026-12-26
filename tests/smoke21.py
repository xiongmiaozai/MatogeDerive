# -*- coding: utf-8 -*-
"""链接分流回归：站内留窗口、站外交系统浏览器、target=_blank 不能挂住。

不 show 窗口，只验证判定与接线，避免真去下载页面。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import Qt, QUrl
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWidgets import QApplication

# QtWebEngine 硬要求：必须在 QApplication 之前设
QApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)

import ui.about_dialog as A
opened: list[str] = []
A.QDesktopServices.openUrl = staticmethod(lambda u: opened.append(u.toString()))

app = QApplication.instance() or QApplication(sys.argv)

page = A._Page(A.shared_profile())
LINK = QWebEnginePage.NavigationType.NavigationTypeLinkClicked
TYPED = QWebEnginePage.NavigationType.NavigationTypeTyped

checks: list[tuple[str, bool]] = []


def check(name: str, cond: bool) -> None:
    checks.append((name, cond))


# 1. 站外链（普通 <a>，同窗口）→ 拦下 + 系统浏览器
opened.clear()
ok = page.acceptNavigationRequest(QUrl("https://www.bilibili.com/video/BV1xx"), LINK, True)
check("站外 a 标签被拦下（不离开官网）", ok is False)
check("站外 a 标签交给系统浏览器", opened == ["https://www.bilibili.com/video/BV1xx"])

# 2. 站内链 → 放行
opened.clear()
ok = page.acceptNavigationRequest(QUrl("https://texnavi.com/creators"), LINK, True)
check("站内链留在窗口内", ok is True)
check("站内链不弹外部浏览器", opened == [])

# 3. 子域算站内
check("子域算站内", A._internal(QUrl("https://cdn.texnavi.com/a.png")) is True)
check("站外域不算站内", A._internal(QUrl("https://evil-texnavi.com/a")) is False)

# 4. 地址栏式导航（用户自己输入的）不拦
opened.clear()
ok = page.acceptNavigationRequest(QUrl("https://example.com"), TYPED, True)
check("非点击式导航不被改写", ok is True and opened == [])

# 5. _blank 外链：先登记 block_next，让随后那次导航被吃掉
opened.clear()
page.block_next = "https://www.bilibili.com/x"
ok = page.acceptNavigationRequest(QUrl("https://www.bilibili.com/x"), TYPED, True)
check("_blank 外链的后续导航被吃掉", ok is False and page.block_next == "")

# 6. mailto 交给系统
opened.clear()
page.acceptNavigationRequest(QUrl("mailto:a@b.c"), LINK, True)
check("mailto 交给系统", opened == ["mailto:a@b.c"])

# 7. 对话框接线：进度条 / 遮罩 / 看门狗 / 默认地址
dlg = A.AboutDialog(None)
check("关于页有加载进度条", dlg.bar.objectName() == "loadBar")
check("关于页有超时看门狗", dlg.watchdog.isSingleShot())
check("关于页有加载遮罩", dlg.veil.text().startswith("正在连接"))
check("关于页默认加载作者页", dlg.view.url().toString().startswith(A.SITE_URL))
# 8. 兜底页：setHtml 的成功回调不能把状态说回"官方页面"
dlg._show_fallback("测试用")
# 兜底页走 setHtml，loadFinished 回调什么时候来不确定：轮询到文案就绪，别死等固定次数
for _ in range(120):
    app.processEvents()
    time.sleep(0.03)
    if "本地" in dlg.lbl_state.text():
        break
check("兜底后 fallback 标记为真", dlg._fallback_on is True)
check("兜底后状态标签写明本地说明页", "本地" in dlg.lbl_state.text())
check("兜底后刷新按钮回到作者页", dlg.btn_reload.isEnabled())
opened.clear()
dlg._reload()
check("刷新目标是官网而不是兜底页", dlg.view.url().toString().startswith(A.SITE_URL))
dlg.close()

bad = [n for n, c in checks if not c]
for name, cond in checks:
    print(("PASS " if cond else "FAIL ") + name)
print(f"\n{len(checks) - len(bad)}/{len(checks)} passed")
sys.exit(1 if bad else 0)
