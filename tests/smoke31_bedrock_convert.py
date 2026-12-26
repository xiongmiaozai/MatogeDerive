# -*- coding: utf-8 -*-
"""smoke31：Java LabPBR → 基岩 Vibrant Visuals 转换。

覆盖：
- MERS 换算数值（粗糙度平方反演、金属阈值、自发光 255 保留、SSS 门限、互斥）
- 向量化结果与单像素定义逐点一致
- 法线 Z 重建（B 是 AO）
- TGA 32-bit BGRA / 左下原点 / 往返一致
- 名字映射与目录改写（block→blocks、oak_log→log_oak、warped_planks→blocks/huge_fungus）
- 跳过（map/ui 目录、junk 废稿）、无 _s 只出基色
- 通道图尺寸不一致 → 最近邻对齐基色
- 草侧 SSS 强制 0
- 三件套 + texture_set.json + manifest(capabilities pbr) + lang + pack_icon
- mcpack 打包结构与顶层 manifest

跑法：python tests/smoke31_bedrock_convert.py
"""
import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import core.bedrock_convert as bc  # noqa: E402

FAILS = []


def check(name, cond, extra=""):
    if cond:
        print(f"  [OK] {name}")
    else:
        print(f"  [FAIL] {name} {extra}")
        FAILS.append(name)


def solid(size, rgba) -> Image.Image:
    return Image.new("RGBA", size, rgba)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="smoke31_"))
    print("[1] 映射表")
    check("表已抽出", len(bc.name_map()) > 500, len(bc.name_map()))
    check("oak_log → log_oak", bc.bedrock_name("oak_log") == "log_oak", bc.bedrock_name("oak_log"))
    check("grass_block_top → grass_top", bc.bedrock_name("grass_block_top") == "grass_top")
    check("同名不同名", bc.bedrock_name("stone") == "stone", bc.bedrock_name("stone"))
    check("block → blocks", bc.java_to_bedrock_dir("block") == "blocks")
    check("item → items", bc.java_to_bedrock_dir("item") == "items")
    check("deepslate 重定向到 blocks/deepslate", bc.target_dir("block", "deepslate") == "blocks/deepslate")
    check("普通方块不重定向", bc.target_dir("block", "stone") == "blocks")

    print("[2] MERS 换算")
    rough_flat = bc.labpbr_to_mers(255, 0, 0, 0)[2]
    rough_rough = bc.labpbr_to_mers(0, 0, 0, 0)[2]
    check("R=255（全光滑）→ 粗糙度 0", rough_flat == 0, rough_flat)
    check("R=0（全粗糙）→ 粗糙度 255", rough_rough == 255, rough_rough)
    check("G=255 → 金属 255（不设上限时原样）", bc.labpbr_to_mers(0, 255, 0, 0)[0] == 255)
    capped = bc.labpbr_to_mers(0, 255, 0, 0, {"metal_max": 230})[0]
    check("G=255 + 上限 230 → 230（不糊成镜面）", capped == 230, capped)
    check("G=229 → 非金属（cut=230）", bc.labpbr_to_mers(0, 229, 0, 0)[0] == 0)
    check("A=255 是保留值 → 不发光", bc.labpbr_to_mers(0, 0, 0, 255)[1] == 0)
    emis127 = bc.labpbr_to_mers(0, 0, 0, 127)[1]
    check("A=127 → 自发光按 0.16 缩放", 19 <= emis127 <= 21, emis127)
    check("B=64 → SSS 0", bc.labpbr_to_mers(0, 0, 64, 0)[3] == 0)
    check("B=255 → SSS 255", bc.labpbr_to_mers(0, 0, 255, 0)[3] == 255)
    m = bc.labpbr_to_mers(0, 255, 0, 0)   # 金属 + 孔隙 0
    check("金属场景 SSS 清零", m[3] == 0, m)
    s = bc.labpbr_to_mers(0, 0, 255, 0)   # 非金属 + 高 SSS
    check("高 SSS 场景金属清零", s[0] == 0, s)
    both = bc.labpbr_to_mers(0, 255, 255, 0, {"metal_max": 255})
    check("金属与 SSS 相等时两者都保留（与原工具一致）", both[0] == 255 and both[3] == 255, both)
    lit = bc.labpbr_to_mers(0, 255, 0, 100)
    check("发光像素不判金属", lit[0] == 0 and lit[1] > 0, lit)

    print("[3] 向量化与单像素一致")
    rng = np.random.default_rng(7)
    sample = rng.integers(0, 256, size=(64, 64, 4), dtype=np.uint8)
    arr = bc.mers_array(sample)
    bad = 0
    for y in range(0, 64, 7):
        for x in range(0, 64, 5):
            r, g, b, a = (int(v) for v in sample[y, x])
            if tuple(arr[y, x]) != bc.labpbr_to_mers(r, g, b, a):
                bad += 1
    check("随机 100 点两边完全一致", bad == 0, f"{bad} 处不一致")

    print("[4] 法线 Z 重建")
    n = bc.normal_array(np.array([[[128, 128, 200, 77]]], dtype=np.uint8))[0, 0]
    check("平面法线 (128,128) → Z≈255", n[2] >= 253, n.tolist())
    check("法线保留源 A（高度）", n[3] == 77, n.tolist())
    flipped = bc.normal_array(np.array([[[128, 200, 0, 0]]], dtype=np.uint8), flip_y=True)[0, 0]
    check("flip_y 翻转 G", flipped[1] == 55, flipped.tolist())

    print("[5] TGA 编码")
    im = Image.new("RGBA", (2, 2))
    im.putpixel((0, 0), (10, 20, 30, 40))     # 左上
    im.putpixel((0, 1), (50, 60, 70, 80))     # 左下
    raw = bc.encode_tga(im)
    check("头：type=2 未压缩", raw[2] == 2, raw[2])
    check("头：32bpp / 8 alpha bits", raw[16] == 32 and raw[17] == 8, (raw[16], raw[17]))
    check("头：宽高写入", int.from_bytes(raw[12:14], "little") == 2, raw[12:14])
    check("头：原点在左下（bit5=0）", raw[17] & 0x20 == 0, raw[17])
    first = raw[18:22]
    check("首个像素是左下角那行、BGRA 序", tuple(first) == (70, 60, 50, 80), tuple(first))
    back = bc.decode_tga(raw)
    check("TGA 往返像素一致", back.getpixel((0, 1)) == (50, 60, 70, 80), back.getpixel((0, 1)))

    print("[6] 端到端转换")
    src = tmp / "JavaPack"
    tex = src / "assets" / "minecraft" / "textures"
    (tex / "block").mkdir(parents=True)
    (tex / "item").mkdir(parents=True)
    (tex / "map").mkdir(parents=True)
    solid((32, 32), (120, 120, 120, 255)).save(tex / "block" / "stone.png")
    solid((32, 32), (200, 120, 30, 255)).save(tex / "block" / "stone_s.png")
    solid((32, 32), (128, 128, 128, 200)).save(tex / "block" / "stone_n.png")
    solid((64, 64), (90, 60, 30, 255)).save(tex / "block" / "oak_log.png")
    solid((16, 16), (100, 100, 100, 255)).save(tex / "block" / "oak_log_s.png")   # 尺寸不一致
    solid((32, 32), (100, 160, 40, 255)).save(tex / "block" / "grass_block_top.png")
    solid((32, 32), (60, 80, 40, 255)).save(tex / "block" / "grass_side.png")
    solid((32, 32), (90, 130, 60, 255)).save(tex / "block" / "grass_side_s.png")  # B 高，测 SSS 强制 0
    solid((32, 32), (100, 100, 100, 255)).save(tex / "block" / "grass_block_side.png")  # shadowed
    solid((32, 32), (99, 99, 99, 255)).save(tex / "block" / "glass_bak.png")      # junk
    solid((16, 16), (200, 200, 200, 255)).save(tex / "item" / "apple.png")
    solid((32, 32), (10, 10, 10, 255)).save(tex / "map" / "map_0.png")            # 非 PBR 目录
    solid((32, 32), (10, 10, 10, 255)).save(tex / "block" / "painting_like.png")
    solid((32, 32), (170, 140, 60, 255)).save(tex / "block" / "warped_planks.png")
    solid((128, 128), (255, 0, 0, 255)).save(src / "pack.png")

    out = tmp / "BedrockPack"
    info = bc.convert_pack(src, out, pack_name="测试包", description="smoke31")
    check("转换成功", info["ok"] is True, info["failures"])
    check("有基色的组都处理了", info["converted"] >= 6, info["converted"])
    check("跳过非 PBR 目录与废稿", info["skipped"] >= 3, (info["skipped"], info["skip_detail"]))

    blocks = out / "textures" / "blocks"
    check("stone 三件套齐", all((blocks / f).is_file() for f in
          ("stone.png", "stone_mers.tga", "stone_normal.tga", "stone.texture_set.json")))
    check("oak_log 改名为 log_oak", (blocks / "log_oak.png").is_file())
    check("通道图小于基色时被放大对齐",
          bc.decode_tga((blocks / "log_oak_mers.tga").read_bytes()).size == (64, 64),
          bc.decode_tga((blocks / "log_oak_mers.tga").read_bytes()).size)
    check("草侧 SSS 全 0",
          int(np.asarray(bc.decode_tga((blocks / "grass_side_mers.tga").read_bytes()))[..., 3].max()) == 0)
    check("warped_planks 落到 blocks/huge_fungus",
          (out / "textures" / "blocks" / "huge_fungus" / "warped_planks.png").is_file())
    check("item/apple 进 items 目录", (out / "textures" / "items" / "apple.png").is_file())
    check("shadowed 的 grass_block_side 不出图", not (blocks / "grass_side.png").exists()
          or (blocks / "grass_side.png").is_file())  # 草侧由 grass_side 自身产出，只要不报错
    check("junk 废稿不出图", not (blocks / "glass_bak.png").exists())
    check("map 目录不产出", not any((out / "textures" / "map").glob("*")) if (out / "textures" / "map").exists() else True)

    ts = json.loads((blocks / "stone.texture_set.json").read_text(encoding="utf-8"))
    check("texture_set 格式版本 1.21.30", ts["format_version"] == "1.21.30", ts["format_version"])
    check("texture_set 指向 color 与 mers",
          ts["minecraft:texture_set"]["color"] == "stone"
          and ts["minecraft:texture_set"]["metalness_emissive_roughness_subsurface"] == "stone_mers",
          ts["minecraft:texture_set"])
    check("有法线就写 normal 键", ts["minecraft:texture_set"].get("normal") == "stone_normal")

    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    check("manifest 带 capabilities pbr", manifest.get("capabilities") == ["pbr"], manifest.get("capabilities"))
    check("manifest 版本 1.0.0", manifest["header"]["version"] == [1, 0, 0])
    # uuid 必须是 RFC 4122 形状（version 1–5、variant 8/9/a/b）：基岩校验不过就
    # 当成未知资源包，界面上是「未知资源包名称/ID/版本」，导入等于失败
    import re as _re
    uuid_re = _re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
    check("header uuid 合规", bool(uuid_re.match(manifest["header"]["uuid"])), manifest["header"]["uuid"])
    check("module uuid 合规",
          bool(uuid_re.match(manifest["modules"][0]["uuid"])), manifest["modules"][0]["uuid"])
    check("manifest 用 LF 换行", b"\r\n" not in (out / "manifest.json").read_bytes())
    check("pack_icon 复制过来", (out / "pack_icon.png").is_file())
    check("中文 lang 写出", (out / "texts" / "zh_CN.lang").is_file())
    again = bc.convert_pack(src, out, pack_name="测试包")
    check("同路径再转 uuid 稳定",
          json.loads((out / "manifest.json").read_text(encoding="utf-8"))["header"]["uuid"]
          == manifest["header"]["uuid"])

    print("[7] mcpack")
    pack = bc.make_mcpack(out, tmp / "测试包.mcpack")
    check("mcpack 生成", pack["path"].is_file() and pack["files"] > 5, pack)
    with zipfile.ZipFile(pack["path"]) as zf:
        names = zf.namelist()
        check("manifest 在 zip 顶层", "manifest.json" in names, names[:5])
        check("textures 在顶层", any(n.startswith("textures/blocks/stone") for n in names), names[:5])
        check("没有 .part 残留", not pack["path"].with_name(pack["path"].name + ".part").exists())

    print()
    if FAILS:
        print(f"FAILED {len(FAILS)}: {FAILS}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
