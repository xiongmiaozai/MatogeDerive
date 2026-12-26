# -*- coding: utf-8 -*-
"""基岩 → Java LabPBR 反向换算（MERS/_s/_n 反解、目录与名字反向、往返一致）。"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

TOOL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL))
import core.bedrock_convert as bc     # noqa: E402
import core.bedrock_reverse as br     # noqa: E402

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  [OK] {name}")
    else:
        fail += 1
        print(f"  [FAIL] {name} {extra}")


def rgba(r, g, b, a, size=(64, 64)):
    arr = np.zeros((size[1], size[0], 4), np.uint8)
    arr[..., 0], arr[..., 1], arr[..., 2], arr[..., 3] = r, g, b, a
    return Image.fromarray(arr, "RGBA")


def px(path: Path) -> np.ndarray:
    return np.asarray(Image.open(path).convert("RGBA"), dtype=np.int32)


def mean_dev(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.abs(a.astype(np.int32) - b.astype(np.int32)).mean())


tmp = Path(tempfile.mkdtemp(prefix="smoke37_"))
try:
    src = tmp / "java_in"
    block = src / "assets" / "minecraft" / "textures" / "block"
    block.mkdir(parents=True)
    (src / "pack.mcmeta").write_text('{"pack":{"pack_format":15}}', encoding="utf-8")

    cases = {
        "stone":      (rgba(128, 128, 128, 255), rgba(100, 0, 0, 255),    rgba(128, 127, 255, 255)),
        "oak_log":    (rgba(120, 90, 60, 255),   rgba(200, 230, 0, 255),  rgba(128, 130, 255, 255)),
        "glow_lamp":  (rgba(255, 240, 160, 255), rgba(50, 0, 0, 254),     rgba(128, 128, 255, 255)),
        "grass_side": (rgba(90, 140, 70, 255),   rgba(140, 0, 200, 255),  rgba(128, 128, 255, 255)),
        # 草侧正向会被强制 SSS=0（官方口径），SSS 往返另挑一个普通材质
        "mossy_stone": (rgba(110, 120, 100, 255), rgba(140, 0, 200, 255), rgba(128, 128, 255, 255)),
    }
    for name, (color, spec, nrm) in cases.items():
        color.save(block / f"{name}.png")
        spec.save(block / f"{name}_s.png")
        nrm.save(block / f"{name}_n.png")

    print("[1] 正向转换（Java → 基岩）")
    bed = tmp / "bedrock"
    info = bc.convert_pack(src, bed, pack_name="往返测", options={"metal": "cut", "workers": 1})
    check("正向无失败", not info["failures"], str(info["failures"])[:160])
    check("转了 5 组", info["converted"] == 5, str(info["converted"]))
    check("log_oak 命名生效", bool(list((bed / "textures" / "blocks").glob("log_oak.*"))))

    print("[2] 反向转换（基岩 → Java）")
    back = tmp / "java_out"
    rinfo = br.reverse_pack(bed, back, pack_name="往返测")
    check("反向无失败", not rinfo["failures"], str(rinfo["failures"])[:160])
    jb = back / "assets" / "minecraft" / "textures" / "block"
    check("目录反推回 block/", jb.is_dir())
    # grass_side 在 Java 1.21 叫 grass_block_side_overlay，反查表会把它转回去
    for name in ("stone", "oak_log", "glow_lamp", "grass_block_side_overlay", "mossy_stone"):
        check(f"{name}.png 已还原", (jb / f"{name}.png").is_file())
        check(f"{name}_s.png 已还原", (jb / f"{name}_s.png").is_file())
        check(f"{name}_n.png 已还原", (jb / f"{name}_n.png").is_file())
    check("名字反查回了 oak_log（不是 log_oak）", not (jb / "log_oak.png").exists())
    meta = json.loads((back / "pack.mcmeta").read_text(encoding="utf-8"))
    check("pack.mcmeta 是 1.20.1 的 15", meta["pack"]["pack_format"] == 15, str(meta))

    print("[3] _s 反解的数值")
    stone_s = px(jb / "stone_s.png")
    check("R 回来了（100±4）", abs(int(stone_s[0, 0, 0]) - 100) <= 4, str(int(stone_s[0, 0, 0])))
    check("非金属 G=0", int(stone_s[0, 0, 1]) == 0, str(int(stone_s[0, 0, 1])))
    check("无发光 A=255", int(stone_s[0, 0, 3]) == 255, str(int(stone_s[0, 0, 3])))

    log_s = px(jb / "oak_log_s.png")
    check("金属位 G=230", int(log_s[0, 0, 1]) == 230, str(int(log_s[0, 0, 1])))
    check("金属那组 R 也回来了（200±4）", abs(int(log_s[0, 0, 0]) - 200) <= 4, str(int(log_s[0, 0, 0])))

    glow_s = px(jb / "glow_lamp_s.png")
    check("满发光 A 回到 254", int(glow_s[0, 0, 3]) >= 250, str(int(glow_s[0, 0, 3])))

    moss_s = px(jb / "mossy_stone_s.png")
    check("SSS B 回来了（200±6）", abs(int(moss_s[0, 0, 2]) - 200) <= 6, str(int(moss_s[0, 0, 2])))
    grass_s = px(jb / "grass_block_side_overlay_s.png")
    check("草侧 SSS 被正向强制为 0，反向也是 0", int(grass_s[0, 0, 2]) == 0, str(int(grass_s[0, 0, 2])))

    print("[4] _n 反解")
    n = px(jb / "stone_n.png")
    check("R/G 原样", int(n[0, 0, 0]) == 128 and int(n[0, 0, 1]) == 127, f"{n[0, 0, :2]}")
    check("B 填 255（无 AO）", int(n[0, 0, 2]) == 255, str(int(n[0, 0, 2])))

    print("[5] 往返一致：反向结果再正向，MERS 与第一轮对比")
    bed2 = tmp / "bedrock2"
    bc.convert_pack(back, bed2, pack_name="往返2", options={"metal": "cut", "workers": 1})
    worse = []
    for name, stem in (("stone", "stone"), ("oak_log", "log_oak"),
                       ("glow_lamp", "glow_lamp"), ("grass_block_side_overlay", "grass_side"),
                       ("mossy_stone", "mossy_stone")):
        a = np.asarray(bc.decode_tga((bed / "textures" / "blocks" / f"{stem}_mers.tga").read_bytes()),
                       dtype=np.int32)
        b = np.asarray(bc.decode_tga((bed2 / "textures" / "blocks" / f"{stem}_mers.tga").read_bytes()),
                       dtype=np.int32)
        dev = mean_dev(a, b)
        print(f"    {stem}_mers 通道平均偏差 {dev:.2f}")
        if dev > 12:
            worse.append((stem, round(dev, 1)))
    check("各组往返偏差都在 12 以内", not worse, str(worse))

    print("[6] 未命中名字反查时记一笔")
    (bed / "textures" / "blocks" / "zzz_brand_new.tga").write_bytes(
        bc.encode_tga(rgba(10, 20, 30, 255)))
    rinfo2 = br.reverse_pack(bed, tmp / "java_out2", pack_name="未命中")
    check("unmapped 记到了", any("zzz_brand_new" in s for s in rinfo2["unmapped"]), str(rinfo2["unmapped"])[:80])
    check("同名也照样输出", (tmp / "java_out2" / "assets" / "minecraft" / "textures" / "block"
                          / "zzz_brand_new.png").is_file())

    print("[7] 不是基岩包时给明确失败")
    bad = br.reverse_pack(tmp / "nope", tmp / "nope_out")
    check("报不是基岩包", bad["ok"] is False and "找不到" in str(bad["failures"])[:60], str(bad["failures"])[:80])
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\nPASS={ok} FAIL={fail}")
sys.exit(1 if fail else 0)
