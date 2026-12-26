# -*- coding: utf-8 -*-
"""smoke26 —— 顶栏导航在「没有当前项目」时也能直接切页。

覆盖用户报的 bug：启动停在项目页，尺寸转化/版本转化两颗按钮是灰的，
必须先点开一张项目卡才能切。修法：导航不做置灰，进页前自动接上次项目。

跑之前备份 projects.json / settings.json，结束后原样还原。
"""
import json
import os
import shutil
import sys
import tempfile

TOOL = r"D:\mc\光影开发\05_工具\多分辨率转化"
sys.path.insert(0, TOOL)
os.chdir(TOOL)

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)

import derive_app as da  # noqa: E402

PASS = FAIL = 0


def check(name, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"PASS {name}")
    else:
        FAIL += 1
        print(f"FAIL {name}  {detail}")


backup_dir = tempfile.mkdtemp(prefix="smoke26_")
for name in ("projects.json", "settings.json"):
    src = os.path.join(TOOL, name)
    if os.path.isfile(src):
        shutil.copy2(src, os.path.join(backup_dir, name))

try:
    win = da.MainWindow()
    win.resize(1200, 780)
    win.show()
    app.processEvents()

    check("启动后有项目库", len(win.store.projects) > 0)

    # 模拟用户看到的初始态：停在项目页，没有「当前项目」
    win.project = None
    win.stack.setCurrentIndex(0)
    win._sync_header()
    app.processEvents()

    check("项目页导航不置灰", win.nav_derive.isEnabled() and win.nav_migrate.isEnabled(),
          f"derive={win.nav_derive.isEnabled()} migrate={win.nav_migrate.isEnabled()}")

    # 直接点「尺寸转化」：应该自己接上项目并切过去
    win.nav_derive.click()
    app.processEvents()
    check("无当前项目也能进尺寸转化", win.stack.currentIndex() == 1,
          f"idx={win.stack.currentIndex()}")
    check("进页后自动接上项目", win.project is not None,
          f"project={type(win.project)}")

    # 回项目页，清掉当前项目，再点「版本转化」
    win.show_hub()
    win.project = None
    win.stack.setCurrentIndex(0)
    win._sync_header()
    app.processEvents()
    win.nav_migrate.click()
    app.processEvents()
    check("无当前项目也能进版本转化", win.stack.currentIndex() == 2,
          f"idx={win.stack.currentIndex()}")

    # 自动接的项目应是上次打开的那个
    last_id = str(win.app_settings.get("last_project") or "")
    check("接的是上次打开的项目", str((win.project or {}).get("id") or "") == last_id,
          f"last={last_id} now={(win.project or {}).get('id')}")

    # 项目库空的情况：留在项目页并给提示
    real_projects = win.store.projects
    win.show_hub()
    win.project = None
    win.store.projects = []
    win.app_settings.set("last_project", "")
    win.stack.setCurrentIndex(0)
    win._sync_header()
    app.processEvents()
    win.nav_derive.click()
    app.processEvents()
    check("一个项目都没有时留在项目页", win.stack.currentIndex() == 0,
          f"idx={win.stack.currentIndex()}")
    check("空库时导航仍然可点", win.nav_derive.isEnabled())
    win.store.projects = real_projects

    # 版本转化页首次进入不该同步阻塞（猜输出目录已延后）
    import time
    t = time.perf_counter()
    win.show_migrate()
    dt = time.perf_counter() - t
    check("进版本转化不阻塞（<200ms）", dt < 0.2, f"{dt*1000:.0f}ms")

    # 照 derive_app.main() 的收尾顺序来：Qt 6.12 把窗口留给解释器退出时才析构，
    # 直接 sys.exit 会在 atexit 阶段撞 0xC0000409（不是软件 bug，是收尾顺序问题）
    win.close()
    win.deleteLater()
    app.processEvents()
    del win
    import gc
    gc.collect()
    app.processEvents()
finally:
    for name in ("projects.json", "settings.json"):
        bak = os.path.join(backup_dir, name)
        if os.path.isfile(bak):
            shutil.copy2(bak, os.path.join(TOOL, name))
    shutil.rmtree(backup_dir, ignore_errors=True)

print(f"\n{PASS}/{PASS + FAIL} passed")
sys.stdout.flush()
os._exit(0 if FAIL == 0 else 1)
