# -*- coding: utf-8 -*-
"""账号层回归：档案读写、失败分类、游客/登录渲染、顶栏回填。

不依赖站点在线：网络调用用假函数替换，验证软件侧行为。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

import store.account_api as accapi  # noqa: E402
import store.account_store as accstore  # noqa: E402
import ui.account_dialog as accdlg  # noqa: E402
import derive_app  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"PASS {name}")
    else:
        FAIL += 1
        print(f"FAIL {name} {detail}")


app = QApplication.instance() or QApplication(sys.argv)

# ---------------------------------------------------------------- 档案
backup = accstore.PATH.read_text(encoding="utf-8") if accstore.PATH.is_file() else None
accstore.clear()
check("没档案时是游客", not accstore.signed_in())

data = accstore.save("tok-123", {"name": "我马上就睡觉觉", "slug": "matoge"}, accapi.DEFAULT_BASE)
check("写入后读回 token", accstore.load().get("token") == "tok-123")
check("写入后算已登录", accstore.signed_in())
check("文件里没有密码字段", "password" not in (accstore.PATH.read_text(encoding="utf-8")))
accstore.clear()
check("清档案后回到游客", not accstore.signed_in())

# 坏文件不能带崩启动
accstore.PATH.write_text("{ 这不是 json", encoding="utf-8")
check("坏档案按游客处理", not accstore.signed_in(accstore.load()))
accstore.clear()

# ---------------------------------------------------------------- 失败分类
class _FakeResp:
    def __init__(self, status, body):
        self.status = status
        self._body = body

    def read(self):
        return self._body.encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def patch_urlopen(handler):
    import urllib.request
    urllib.request.urlopen = handler


import urllib.request  # noqa: E402
orig_open = urllib.request.urlopen

patch_urlopen(lambda req, timeout=0: _FakeResp(200, '{"device_code":"d1","user_code":"K7M3QD"}'))
out = accapi.device_code("https://x.test")
check("设备码解析成功", out["user_code"] == "K7M3QD")
check("verify_url 有默认值", out["verify_url"].endswith("/device"))

patch_urlopen(lambda req, timeout=0: _FakeResp(200, "<!DOCTYPE html><html>"))
try:
    accapi.device_code("https://x.test")
    check("HTML 响应判为没接口", False)
except accapi.ApiError as exc:
    check("HTML 响应判为没接口", exc.kind == "unavailable", exc.kind)

patch_urlopen(lambda req, timeout=0: _FakeResp(401, '{"message":"bad"}'))
try:
    accapi.me("https://x.test", "tok")
    check("401 判为未授权", False)
except accapi.ApiError as exc:
    check("401 判为未授权", exc.kind == "unauthorized", exc.kind)


def boom(req, timeout=0):
    raise accapi.urllib.error.URLError("no net")


patch_urlopen(boom)
try:
    accapi.device_code("https://x.test")
    check("断网判为 offline", False)
except accapi.ApiError as exc:
    check("断网判为 offline", exc.kind == "offline", exc.kind)

patch_urlopen(lambda req, timeout=0: _FakeResp(200, '{"access_token":"t1","user":{"name":"A"}}'))
check("密码登录拿到 token", accapi.login_password("https://x.test", "a@b.c", "x")["access_token"] == "t1")

patch_urlopen(lambda req, timeout=0: _FakeResp(200, '{"pending":true}'))
check("轮询 pending 返回 None", accapi.device_token("https://x.test", "d1") is None)

patch_urlopen(orig_open)
check("地址归一化补 https", accapi.normalize_base("texnavi.com/") == "https://texnavi.com")
check("空地址用默认站点", accapi.normalize_base("") == accapi.DEFAULT_BASE)

# ---------------------------------------------------------------- 窗口与顶栏
accstore.save("tok-abc", {"name": "我马上就睡觉觉", "slug": "matoge"}, accapi.DEFAULT_BASE)
win = derive_app.MainWindow()
win.show()
app.processEvents()
check("启动就把昵称写进顶栏", win.btn_account.text().startswith("我马上就睡"),
      win.btn_account.text())

dlg = accdlg.AccountDialog(win, accapi.DEFAULT_BASE)
dlg.state_changed.connect(win._on_account_state)   # 真窗口里由 open_account 连
check("账号窗有设备码入口", dlg.btn_device is not None)
check("账号窗有邮箱密码入口", dlg.edit_pwd.echoMode() == dlg.edit_pwd.echoMode().Password)
check("已登录时直接显示档案页", dlg.is_logged_in())
check("档案页显示昵称", dlg.lbl_who.text() == "我马上就睡觉觉", dlg.lbl_who.text())
check("头像取首字", dlg.lbl_avatar.text() == "我", dlg.lbl_avatar.text())

dlg._logout()
app.processEvents()
check("退出后本地档案没了", not accstore.signed_in())
check("退出后切回游客页", dlg.pages.currentWidget() is dlg.page_guest)
check("退出后顶栏是游客", win.btn_account.text() == "游客", win.btn_account.text())

# 设备码失败要把界面退回游客页并说人话
dlg.pages.setCurrentWidget(dlg.page_device)
dlg._device_failed("unavailable", "站点还没开通账号接口")
check("失败后退回游客页", dlg.pages.currentWidget() is dlg.page_guest)
check("失败文案提到当前地址", accapi.DEFAULT_BASE in dlg.lbl_err.text(), dlg.lbl_err.text())

dlg.close()
win.close()

# ---------------------------------------------------------------- 还原
accstore.clear()
if backup is not None:
    accstore.PATH.write_text(backup, encoding="utf-8")

print(f"\n{PASS}/{PASS + FAIL} passed")
sys.exit(0 if FAIL == 0 else 1)
