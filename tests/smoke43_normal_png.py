# -*- coding: utf-8 -*-
"""smoke43：法线输出格式可选（`_normal.tga` 默认 / `_normal.png` 可选）

守这几条：
  1. 默认（normal_png=False）产物仍是 `_normal.tga`，texture_set 引用不变；
  2. 勾上后写 `_normal.png`、不再写 tga，texture_set 仍写不带扩展名的名字；
  3. 自检对两种扩展名都认（不报 missing_texture、法线计数正确、数值仍被抽检）；
  4. 切档会让增量签名变（必须重转），默认档签名与加开关前一致；
  5. MERS 不受影响，始终是 32bpp BGRA TGA（A=0 像素的 RGB 有语义）。
"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
from PIL import Image

import core.bedrock_convert as bc
import core.bedrock_verify as bv
PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  ok   %s" % name)
    else:
        FAIL += 1
        print("  FAIL %s  %s" % (name, detail))


def make_pack(root: Path) -> None:
    """两张方块：stone（基色+_s+_n）、dirt（只有基色）。"""
    tex = root / "assets" / "minecraft" / "textures" / "block"
    tex.mkdir(parents=True, exist_ok=True)
    n = 32
    yy, xx = np.mgrid[0:n, 0:n]
    h = 0.5 + 0.35 * np.sin(xx / n * 2 * np.pi) * np.cos(yy / n * 2 * np.pi)
    gx = np.roll(h, -1, 1) - np.roll(h, 1, 1)
    gy = np.roll(h, -1, 0) - np.roll(h, 1, 0)
    v = np.dstack([-gx * 6.0, -gy * 6.0, np.ones_like(h)])
    v /= np.linalg.norm(v, axis=-1, keepdims=True)
    nrm = np.empty((n, n, 4), np.uint8)
    nrm[..., :3] = np.clip((v * 0.5 + 0.5) * 255, 0, 255).round()
    nrm[..., 3] = (h * 255).round()
    Image.fromarray(nrm, "RGBA").save(tex / "stone_n.png")

    spec = np.empty((n, n, 4), np.uint8)
    spec[..., 0] = 120                     # 平滑度
    spec[..., 1] = 0
    spec[..., 2] = 0
    spec[..., 3] = 255                     # 不发光
    Image.fromarray(spec, "RGBA").save(tex / "stone_s.png")

    color = np.zeros((n, n, 4), np.uint8)
    color[..., 0] = 130
    color[..., 3] = 255
    Image.fromarray(color, "RGBA").save(tex / "stone.png")
    Image.fromarray(color, "RGBA").save(tex / "dirt.png")
    (root / "pack.mcmeta").write_text('{"pack": {"description": "t", "pack_format": 15}}',
                                      encoding="utf-8")


def run(src: Path, out: Path, opt: dict) -> dict:
    man: dict = {}
    return bc.convert_pack(src, out, pack_name="T", options=opt, manifest=man)


TMP = Path(tempfile.mkdtemp(prefix="smoke43_"))
try:
    src = TMP / "java"
    make_pack(src)

    # 1. 默认：tga
    out_tga = TMP / "bed_tga"
    res = run(src, out_tga, {"downscale_to": 0})
    check("默认转换成功", res["ok"] and res["converted"] >= 2, res)
    normals_tga = sorted(out_tga.rglob("*_normal.tga"))
    check("默认出 _normal.tga", len(normals_tga) == 1, [p.name for p in normals_tga])
    check("默认不出 _normal.png", not list(out_tga.rglob("*_normal.png")))
    ts = json.loads((out_tga / "textures/blocks/stone.texture_set.json").read_text(encoding="utf-8"))
    check("texture_set 写不带扩展名", ts["minecraft:texture_set"]["normal"] == "stone_normal",
          ts["minecraft:texture_set"])
    check("MERS 仍是 tga", (out_tga / "textures/blocks/stone_mers.tga").is_file())

    # 2. 勾 png
    out_png = TMP / "bed_png"
    res = run(src, out_png, {"downscale_to": 0, "normal_png": True})
    check("png 档转换成功", res["ok"] and res["with_normal"] == 1, res)
    nrm_png = out_png / "textures/blocks/stone_normal.png"
    check("出 _normal.png", nrm_png.is_file())
    check("不再出 _normal.tga", not (out_png / "textures/blocks/stone_normal.tga").exists())
    ts2 = json.loads((out_png / "textures/blocks/stone.texture_set.json").read_text(encoding="utf-8"))
    check("png 档 texture_set 引用不变",
          ts2["minecraft:texture_set"]["normal"] == "stone_normal", ts2["minecraft:texture_set"])
    check("MERS 仍是 tga（png 档）", (out_png / "textures/blocks/stone_mers.tga").is_file())
    with Image.open(nrm_png) as im:
        check("PNG 是 RGBA、尺寸与 MERS 同", im.mode == "RGBA" and im.size == (32, 32),
              (im.mode, im.size))
        arr = np.asarray(im, dtype=np.uint8)
    check("PNG 里 A（高度）真的存住了", len(np.unique(arr[..., 3])) > 8,
          len(np.unique(arr[..., 3])))
    check("PNG 里 B 是重算的 Z", float(arr[..., 2].mean()) > 180, round(float(arr[..., 2].mean()), 1))

    # 3. 自检两种都认
    for out in (out_tga, out_png):
        rv = bv.verify_pack(out)
        fails = [i for i in rv["issues"] if i["level"] == "fail"]
        check("自检无 fail：%s" % out.name, not fails, fails[:3])
        check("自检数到 1 张法线：%s" % out.name, rv["counts"]["normal"] == 1, rv["counts"])
        check("自检抽到了法线数值：%s" % out.name,
              any(row.get("z_mean") is not None for row in rv["samples"]), rv["samples"])

    # 4. 增量签名
    def old_sig(opt):
        bake = bc.bake_options(opt)
        return [bake["on"], bake["mode"], bake["levels"], bake["soft"], bake["strength"],
                bake["blend"], bake["quant_height"], bake["auto_range"], bake["edge"]]

    base = {"bake": {"on": True, "strength": 40.0}}
    check("默认签名与旧版一致", bc._manifest_opt(base)["bake"] == old_sig(base))
    check("normal_png 会改签名",
          bc._manifest_opt(dict(base, normal_png=True))["bake"] != old_sig(base))

    # 5. 同一输出目录从 tga 切 png：旧 tga 应被清掉（全量重转走孤儿清理）
    man: dict = {}
    bc.convert_pack(src, out_tga, pack_name="T", options={"downscale_to": 0},
                    manifest=man)
    bc.convert_pack(src, out_tga, pack_name="T", options={"downscale_to": 0, "normal_png": True},
                    manifest=man)
    check("切档后旧 _normal.tga 被清掉",
          not (out_tga / "textures/blocks/stone_normal.tga").exists(),
          sorted(p.name for p in out_tga.rglob("*_normal.*")))
    check("切档后新 _normal.png 在", (out_tga / "textures/blocks/stone_normal.png").is_file())
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print("\nPASS=%d FAIL=%d" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
