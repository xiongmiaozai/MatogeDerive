# -*- coding: utf-8 -*-
"""真实增量实测：南柯一梦 1024x → 基岩 256x，跑两遍量首建 vs 增量。"""
import sys
import time
from pathlib import Path

TOOL = Path(r"D:\mc\光影开发\05_工具\多分辨率转化")
sys.path.insert(0, str(TOOL))

import core.bedrock_convert as bc  # noqa: E402
import ui.bedrock_panel as bp  # noqa: E402

src = TOOL / "项目" / "源包" / "南柯一梦1024ultra-1.20.1-ZekoH2026.12.10"
out = TOOL / "项目" / "基岩转化" / "南柯一梦1024ultra-1.20.1-ZekoH2026.12.10 [Bedrock] 256x"
mf = bp.manifest_path(src.name)
mf.unlink(missing_ok=True)
opt = {"metal": "cut", "emissive_scale": 0.16, "sss": True, "normal": True, "flip_y": False,
       "downscale_to": 256}

for round_no in (1, 2, 3):
    manifest = bp.load_manifest(mf, out) if round_no > 1 else {}
    t0 = time.time()
    info = bc.convert_pack(src, out, pack_name=src.name, options=opt, manifest=manifest)
    elapsed = time.time() - t0
    print(f"第{round_no}轮 {elapsed:6.1f}s  converted={info['converted']} "
          f"unchanged={info['unchanged']} skipped={info['skipped']} "
          f"incremental={info['incremental']} failures={len(info['failures'])}", flush=True)
    if round_no == 2:
        data = dict(manifest)
        data["out"] = str(out)
        data["at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        data["source"] = str(src)
        bp.save_manifest(mf, data)
        print("清单大小", round(mf.stat().st_size / 1024, 1), "KB", "|", mf.name, flush=True)
    else:
        data = dict(manifest)
        data["out"] = str(out)
        data["at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        data["source"] = str(src)
        bp.save_manifest(mf, data)
