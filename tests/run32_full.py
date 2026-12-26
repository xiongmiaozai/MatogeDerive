# -*- coding: utf-8 -*-
"""全量真跑：南柯一梦 1024x → 基岩 256x，落 <项目>\基岩转化。"""
import sys
import time
from pathlib import Path

TOOL = Path(r"D:\mc\光影开发\05_工具\多分辨率转化")
sys.path.insert(0, str(TOOL))

import core.bedrock_convert as bc  # noqa: E402

src = TOOL / "项目" / "源包" / "南柯一梦1024ultra-1.20.1-ZekoH2026.12.10"
out = TOOL / "项目" / "基岩转化" / "南柯一梦1024ultra-1.20.1-ZekoH2026.12.10 [Bedrock] 256x"

t0 = time.time()
last = [0.0]


def progress(i, total, key):
    now = time.time()
    if now - last[0] > 10:
        last[0] = now
        print(f"[{i}/{total}] {key}  {now - t0:.0f}s", flush=True)


info = bc.convert_pack(src, out, pack_name=src.name, options={"downscale_to": 256, "normal": True},
                       progress=progress)
print("elapsed", round(time.time() - t0, 1), "s")
for k, v in info.items():
    if k == "failures":
        print("failures", len(v), v[:5])
    elif k == "skip_detail":
        print("skip_detail", v)
    else:
        print(k, v)
files = list(out.rglob("*"))
print("files", sum(1 for f in files if f.is_file()),
      "MB", round(sum(f.stat().st_size for f in files if f.is_file()) / 1048576, 1))
pack = bc.make_mcpack(out, out.with_suffix(".mcpack"))
print("mcpack", pack["path"], round(pack["bytes"] / 1048576, 1), "MB")
