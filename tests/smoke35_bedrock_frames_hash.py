# -*- coding: utf-8 -*-
"""锯片 3 帧重排 + 内容哈希回退 + 并行结果一致性。

覆盖这轮的三处改动：
1. strip_to_3_frames：Java 的 stonecutter_saw 是 2 帧或 4 帧条带，基岩官方
   stonecutter2_saw 是 3 帧（16×48），产物必须是 3 帧，否则锯片取帧错位/不动。
2. 增量指纹的 mtime 快路径失效时（源包重新解压），用内容 sha1 兜底复用。
3. workers>1 并行转换与单线程产物逐字节一致。
"""
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import core.bedrock_convert as bc          # noqa: E402
from PIL import Image                 # noqa: E402
import numpy as np                    # noqa: E402

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  [OK] {name}")
    else:
        fail += 1
        print(f"  [FAIL] {name} {extra}")


def px(size, seed):
    h, w = size[1], size[0]
    rng = np.random.default_rng(seed)
    arr = np.zeros((h, w, 4), np.uint8)
    arr[..., 0] = rng.integers(40, 200, (h, w))
    arr[..., 1] = arr[..., 0] // 2
    arr[..., 2] = 255 - arr[..., 0]
    arr[..., 3] = 255
    return Image.fromarray(arr, "RGBA")


def make_pack(root: Path):
    tex = root / "assets" / "minecraft" / "textures"
    (tex / "block").mkdir(parents=True)
    (root / "pack.mcmeta").write_text('{"pack":{"pack_format":15}}', encoding="utf-8")
    px((64, 64), 1).save(tex / "block" / "stone.png")
    px((64, 64), 2).save(tex / "block" / "stone_s.png")
    # 4 帧锯条（仿南柯源包 256×1024 的比例缩小）
    px((64, 256), 3).save(tex / "block" / "stonecutter_saw.png")
    px((64, 256), 4).save(tex / "block" / "stonecutter_saw_s.png")
    # 普通一张，用来验证并行一致
    px((128, 128), 5).save(tex / "block" / "planks_oak.png")
    px((128, 128), 6).save(tex / "block" / "planks_oak_s.png")


def tex_png(out: Path, name: str) -> Path:
    for cand in (out / "textures" / "blocks" / f"{name}.tga",
                 out / "textures" / "blocks" / f"{name}.png",
                 out / "textures" / "block" / f"{name}.tga"):
        if cand.is_file():
            return cand
    raise SystemExit(f"找不到产物 {name}：{list((out / 'textures').rglob(name + '.*'))}")


tmp = Path(tempfile.mkdtemp(prefix="smoke35_"))
try:
    src = tmp / "src"
    make_pack(src)

    print("[1] 4 帧锯条 → 3 帧")
    out = tmp / "out"
    info = bc.convert_pack(src, out, pack_name="帧测", options={"workers": 1})
    check("转换无失败", not info["failures"], str(info["failures"])[:200])
    saw = tex_png(out, "stonecutter2_saw")
    im = Image.open(saw)
    w, h = im.size
    check("锯条宽度=64", w == 64, f"{w}x{h}")
    check("锯条 3 帧（高 = 宽×3）", h == w * 3, f"{w}x{h}")
    check("锯条 _mers 同样 3 帧", Image.open(tex_png(out, "stonecutter2_saw_mers")).size[1] == w * 3)
    # 等分取帧：帧 0 = 源帧 0
    frame0 = np.asarray(im.convert("RGBA"))[:w]
    src0 = np.asarray(Image.open(src / "assets/minecraft/textures/block/stonecutter_saw.png").convert("RGBA"))[:64]
    check("第 1 帧取自源第 1 帧", np.array_equal(frame0, src0))

    print("[2] 2 帧锯条 → 3 帧")
    px((64, 128), 7).save(src / "assets/minecraft/textures/block/stonecutter_saw.png")
    out2 = tmp / "out2"
    bc.convert_pack(src, out2, pack_name="帧测2", options={"workers": 1})
    w2, h2 = Image.open(tex_png(out2, "stonecutter2_saw")).size
    check("2 帧也变 3 帧", h2 == w2 * 3, f"{w2}x{h2}")

    print("[3] mtime 变了内容没变 → 仍然复用")
    manifest = {}
    bc.convert_pack(src, out2, pack_name="帧测2", options={"workers": 2}, manifest=manifest)
    check("清单落了 src_hash", all("src_hash" in g for g in manifest["groups"].values()))
    files = [src / "assets/minecraft/textures/block/stone.png",
             src / "assets/minecraft/textures/block/stone_s.png"]
    later = time.time() + 30
    for p in files:
        os.utime(p, (later, later))
    t0 = time.perf_counter()
    info3 = bc.convert_pack(src, out2, pack_name="帧测2", options={"workers": 2}, manifest=manifest)
    spend = time.perf_counter() - t0
    check("整包 0 重转", info3["converted"] == info3["total_groups"], f"{info3['converted']}/{info3['total_groups']}")
    check("未变数 = 全组", info3["unchanged"] == info3["total_groups"], str(info3["unchanged"]))
    check("重解压后仍很快", spend < 1.5, f"{spend:.2f}s")

    print("[4] 内容真变了 → 只重转那一组")
    px((64, 64), 99).save(files[0])
    later += 30
    os.utime(files[0], (later, later))
    info4 = bc.convert_pack(src, out2, pack_name="帧测2", options={"workers": 2}, manifest=manifest)
    check("只重转 1 组", info4["converted"] - info4["unchanged"] == 1,
          f"converted={info4['converted']} unchanged={info4['unchanged']}")

    print("[5] 并行与单线程产物一致")
    a, b = tmp / "seq", tmp / "par"
    bc.convert_pack(src, a, pack_name="一致性", options={"workers": 1})
    bc.convert_pack(src, b, pack_name="一致性", options={"workers": 4})
    same = True
    for p in a.rglob("*"):
        # manifest.json 里的 uuid 按输出路径生成，两个不同目录必然不同；只比贴图
        if p.is_file() and p.parent.name != "" and "textures" in p.parts:
            q = b / p.relative_to(a)
            if not q.is_file() or p.read_bytes() != q.read_bytes():
                same = False
                print("   差异：", p.relative_to(a))
                break
    check("贴图逐字节一致", same)
    print("[6] 并行提速")
    big = tmp / "big"
    make_pack(big)
    for i in range(30):
        px((256, 256), 100 + i).save(big / f"assets/minecraft/textures/block/bulk{i}.png")
        px((256, 256), 200 + i).save(big / f"assets/minecraft/textures/block/bulk{i}_s.png")
    t0 = time.perf_counter()
    bc.convert_pack(big, tmp / "big1", pack_name="提速", options={"workers": 1})
    t1 = time.perf_counter() - t0
    t0 = time.perf_counter()
    bc.convert_pack(big, tmp / "big8", pack_name="提速", options={"workers": 8})
    t8 = time.perf_counter() - t0
    print(f"    单线程 {t1:.2f}s → 8 线程 {t8:.2f}s（{t1 / max(t8, 1e-6):.2f}×）")
    check("8 线程更快", t8 < t1, f"{t1:.2f} vs {t8:.2f}")

    print("[7] 3 帧条带缩放后宽度仍是 2 的幂（否则帧宽 85.33 会错位）")
    src2 = tmp / "src2"
    make_pack(src2)
    px((256, 1024), 11).save(src2 / "assets/minecraft/textures/block/stonecutter_saw.png")
    out3 = tmp / "out3"
    bc.convert_pack(src2, out3, pack_name="条带", options={"downscale_to": 256, "workers": 1})
    w3, h3 = Image.open(tex_png(out3, "stonecutter2_saw")).size
    check("3 帧高度=宽×3", h3 == w3 * 3, f"{w3}x{h3}")
    check("宽度是 2 的幂", w3 & (w3 - 1) == 0, f"{w3}")
    check("宽度不超过 256", w3 <= 256, f"{w3}")

    print("[8] 全量重转清掉孤儿产物，增量不动")
    junk = out3 / "textures" / "blocks" / "zzz_left_over.png"
    junk.write_bytes(b"x")
    info5 = bc.convert_pack(src2, out3, pack_name="条带", options={"downscale_to": 256, "workers": 1})
    check("孤儿被清掉", not junk.is_file(), str(info5.get("orphans")))
    check("orphans 计数", info5.get("orphans") == 1, str(info5.get("orphans")))
    mani = {}
    bc.convert_pack(src2, out3, pack_name="条带", options={"downscale_to": 256, "workers": 1}, manifest=mani)
    junk2 = out3 / "textures" / "blocks" / "zzz_left_over.png"
    junk2.write_bytes(b"x")
    info6 = bc.convert_pack(src2, out3, pack_name="条带", options={"downscale_to": 256, "workers": 1}, manifest=mani)
    check("增量时不删（用户可能手放文件）", junk2.is_file() and info6.get("orphans") == 0)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\nPASS={ok} FAIL={fail}")
sys.exit(1 if fail else 0)
