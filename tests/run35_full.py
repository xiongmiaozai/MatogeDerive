# -*- coding: utf-8 -*-
"""真实源包全量重转（engine 口径升级后跑一次），核对耗时 / 锯片帧数 / 版本自增。"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import core.bedrock_convert as bc          # noqa: E402
from PIL import Image                 # noqa: E402

TOOL = Path(__file__).resolve().parent.parent
SRC = Path(r"D:\mc\光影开发\05_工具\多分辨率转化\项目\源包\南柯一梦1024ultra-1.20.1-ZekoH2026.12.10")
OUT = Path(r"D:\mc\光影开发\05_工具\多分辨率转化\项目\基岩转化\南柯一梦1024ultra-1.20.1-ZekoH2026.12.10 [Bedrock] 256x")
MAN = TOOL / "manifests" / "南柯一梦1024ultra-1.20.1-ZekoH2026.12.10.bedrock.json"

opt = {"metal": "cut", "emissive_scale": 0.16, "sss": True, "flip_y": False, "downscale_to": 256}
manifest = {}
if MAN.is_file():
    manifest = json.loads(MAN.read_text(encoding="utf-8"))
if str(manifest.get("out") or "") != str(OUT):
    manifest = {}

t0 = time.perf_counter()
info = bc.convert_pack(SRC, OUT, pack_name=SRC.name, options=opt, manifest=manifest,
                       progress=lambda i, n, key: None)
spend = time.perf_counter() - t0
MAN.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
info.pop("skip_detail", None)
info.pop("out_dir", None)
print(json.dumps(info, ensure_ascii=False, indent=2))
print(f"耗时 {spend:.1f}s")

saw = OUT / "textures" / "blocks" / "stonecutter2_saw.tga"
if saw.is_file():
    w, h = Image.open(saw).size
    print("锯片产物", saw.name, f"{w}x{h}", "帧数", h // w)
else:
    print("锯片产物缺失，列出相近：", [p.name for p in (OUT / "textures" / "blocks").glob("stonecutter*")])

bed = list((OUT / "textures" / "entity" / "bed").glob("*.png"))
print("床产物", len(bed), "张；含 silver:", any(p.name.startswith("silver") for p in bed),
      "；still light_gray:", any(p.name.startswith("light_gray") for p in bed))
mf = json.loads((OUT / "manifest.json").read_text(encoding="utf-8"))
print("manifest 版本", mf["header"]["version"])
