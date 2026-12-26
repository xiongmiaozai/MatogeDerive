# -*- coding: utf-8 -*-
"""Minecraft 正版身份卡回归（离线，不碰真网络）。

覆盖：
- lookup 解析（UUID 加横线、http→https 皮肤地址、纹理 base64）
- head_png 裁剪：现代 64x64 皮肤叠加帽子层；旧 64x32 皮肤不能被子层的黑块盖住
- 四类失败里的 notfound 文案
- 档案 save/load/has_identity/clear
- 账号窗第 4 页存在、可切换、能渲染结果

跑法：python tests\\smoke25_mc_identity.py
"""

from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QByteArray, QIODevice  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

# 账号窗里要 QPixmap（头像），必须在 QApplication（widgets）下跑，QGuiApplication 会崩
app = QApplication.instance() or QApplication(sys.argv)

import store.mc_identity as mci  # noqa: E402

results: list[tuple[str, bool, str]] = []


def check(name: str, cond: object, extra: str = "") -> None:
    results.append((name, bool(cond), extra))


def png_bytes(img: QImage) -> bytes:
    # QBuffer 只是借用 QByteArray 的地址，临时对象立刻被回收会崩，必须先绑定变量
    store = QByteArray()
    buf = QBuffer(store)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    buf.close()
    return bytes(store)


def make_skin(modern: bool) -> bytes:
    """造一张假皮肤：头正面肤色，其余纯黑不透明（跟旧皮肤格式一样）。"""
    h = 64 if modern else 32
    img = QImage(64, h, QImage.Format_ARGB32)
    img.fill(QColor(0, 0, 0, 255))
    for y in range(8, 16):
        for x in range(8, 16):
            img.setPixelColor(x, y, QColor(238, 180, 159, 255))
    if modern:
        # 帽子层：左上 2x2 不透明红，其余透明 —— 用来验证叠加生效
        for y in range(8, 16):
            for x in range(40, 48):
                img.setPixelColor(x, y, QColor(0, 0, 0, 0))
        for y in range(8, 10):
            for x in range(40, 42):
                img.setPixelColor(x, y, QColor(255, 0, 0, 255))
    return png_bytes(img)


MODERN = make_skin(True)
LEGACY = make_skin(False)
UUID32 = "069a79f444e94726a5befca90e38aaf5"


def textures_b64(skin_url: str, slim: bool = False) -> str:
    tex = {"timestamp": 0, "profileId": UUID32, "profileName": "Fake",
           "textures": {"SKIN": {"url": skin_url,
                                 "metadata": {"model": "slim" if slim else "classic"}}}}
    return base64.b64encode(json.dumps(tex).encode()).decode()


def make_fake_get(skin_png: bytes, skin_host: str = "textures.minecraft.net"):
    def fake(url: str, binary: bool = False):
        if "/lookup/name/" in url:
            return json.dumps({"id": UUID32, "name": "FakePlayer"})
        if "/session/minecraft/profile/" in url:
            return json.dumps({"id": UUID32, "name": "FakePlayer",
                               "properties": [{"name": "textures",
                                               "value": textures_b64(
                                                   f"http://{skin_host}/texture/abc.png", slim=True)}]})
        if binary:
            return skin_png
        raise mci.McError("unavailable", "不该走到这里")
    return fake


orig_get = mci._get
tmp = Path(tempfile.mkdtemp(prefix="mc25_"))
orig_paths = (mci.PATH, mci.HEAD_PNG)
mci.PATH = tmp / "mc_identity.json"
mci.HEAD_PNG = tmp / "mc_head.png"

backup = {}
for p in orig_paths:
    if p.is_file():
        backup[p] = p.read_bytes()

try:
    # ---------------------------------------------------------- lookup
    mci._get = make_fake_get(MODERN)
    info = mci.lookup("FakePlayer")
    check("lookup 拿到名字", info.get("name") == "FakePlayer", str(info.get("name")))
    check("lookup UUID 无横线", info.get("uuid") == UUID32)
    check("lookup UUID 加横线",
          info.get("uuid_dashed") == "069a79f4-44e9-4726-a5be-fca90e38aaf5",
          str(info.get("uuid_dashed")))
    check("lookup 皮肤地址 http→https",
          str(info.get("skin_url")).startswith("https://"),
          str(info.get("skin_url")))
    check("lookup 细臂模型被识别", info.get("slim") is True)

    # ---------------------------------------------------------- 头像：现代皮肤
    mci.head_png(info["skin_url"])
    head = QImage(str(mci.HEAD_PNG))
    check("头像尺寸 128", (head.width(), head.height()) == (128, 128),
          f"{head.width()}x{head.height()}")
    left_top = head.pixelColor(2, 2).name()
    center = head.pixelColor(64, 64).name()
    check("现代皮肤：帽子层红色叠到左上", left_top == "#ff0000", left_top)
    check("现代皮肤：中心仍是肤色", center == "#eeb49f", center)

    # ---------------------------------------------------------- 头像：旧 64x32 皮肤
    mci._get = make_fake_get(LEGACY)
    info2 = mci.lookup("FakePlayer")
    mci.head_png(info2["skin_url"])
    head2 = QImage(str(mci.HEAD_PNG))
    check("旧皮肤：不被黑色帽子层盖住",
          head2.pixelColor(64, 64).name() == "#eeb49f",
          head2.pixelColor(64, 64).name())
    check("旧皮肤：左上也是肤色",
          head2.pixelColor(2, 2).name() == "#eeb49f",
          head2.pixelColor(2, 2).name())

    # ---------------------------------------------------------- 失败分类
    def fake_notfound(url, binary=False):
        raise mci.McError("notfound", "HTTP 404", 404)

    mci._get = fake_notfound
    try:
        mci.lookup("NoSuchPlayer")
        check("查不到名字抛 McError", False)
    except mci.McError as exc:
        check("查不到名字抛 McError", exc.kind == "notfound", exc.kind)
        check("notfound 文案说人话", "玩家名" in exc.friendly(), exc.friendly())

    try:
        mci.lookup("")
        check("空名被拒", False)
    except mci.McError as exc:
        check("空名被拒", exc.kind == "notfound")

    try:
        mci.lookup("a" * 17)
        check("超长名字被拒", False)
    except mci.McError as exc:
        check("超长名字被拒", exc.kind == "notfound")

    # ---------------------------------------------------------- 档案
    mci._get = make_fake_get(MODERN)
    good = mci.lookup("FakePlayer")
    saved = mci.save(good)
    check("save 写入 saved_at", saved.get("saved_at", 0) > 0)
    loaded = mci.load()
    check("load 往返名字", loaded.get("name") == "FakePlayer", str(loaded.get("name")))
    check("has_identity 为真", mci.has_identity(loaded))
    mci.clear()
    check("clear 删掉档案", not mci.PATH.is_file() and not mci.has_identity())

    # ---------------------------------------------------------- 账号窗第 4 页
    import ui.account_dialog as accdlg
    dlg = accdlg.AccountDialog(None, "")
    check("账号窗有 Minecraft 页", hasattr(dlg, "page_mc"))
    check("顶栏有 Minecraft 身份按钮", dlg.btn_mc.text() == "Minecraft 身份")
    dlg._show_mc()
    check("点按钮切到 Minecraft 页", dlg.pages.currentWidget() is dlg.page_mc)
    # 窗口没 show 时 isVisible() 恒为假，用 isHidden() 判断显隐意图
    check("没身份时结果卡隐藏", dlg.mc_result.isHidden())

    dlg._mc = good
    mci.save(good)
    dlg._refresh_mc()
    check("有身份后结果卡显示", not dlg.mc_result.isHidden())
    check("名字渲染到界面", dlg.lbl_mc_name.text() == "FakePlayer",
          dlg.lbl_mc_name.text())
    check("UUID 渲染到界面", dlg.lbl_mc_uuid.text().startswith("069a79f4"),
          dlg.lbl_mc_uuid.text())
    check("模型文案（细臂）", "细臂" in dlg.lbl_mc_note.text(),
          dlg.lbl_mc_note.text())
    check("输入框自动回填名字", dlg.edit_mc_name.text() == "FakePlayer")

    dlg._clear_mc()
    check("点清除后结果卡隐藏", dlg.mc_result.isHidden())
    check("点清除后档案例清空", not mci.PATH.is_file())

    dlg._back_to_account()
    check("能返回站点账号页", dlg.pages.currentWidget() is dlg.page_guest)
    dlg.close()
finally:
    mci._get = orig_get
    mci.PATH, mci.HEAD_PNG = orig_paths
    for p in orig_paths:
        if p in backup:
            p.write_bytes(backup[p])
        elif p.is_file():
            p.unlink()

ok = sum(1 for _n, c, _e in results if c)
total = len(results)
print(f"\n{'=' * 56}")
for name, cond, extra in results:
    mark = "PASS" if cond else "FAIL"
    line = f"[{mark}] {name}"
    if not cond and extra:
        line += f"  → {extra}"
    print(line)
print(f"{'=' * 56}\n{ok}/{total} 通过")
sys.exit(0 if ok == total else 1)
