# -*- coding: utf-8 -*-
"""smoke42：烘焙链的梯度算子档（scharr/sobel/simple）与合成档（add/overlay）

口径来源：Paramal（AGPL 的 alpha→normal 小工具）的 simple 四邻域与 overlay 混合，
按公式重写进 bedrock_convert，不沿用它的实现（它是 edge padding、且强度没除 2）。

要守的四条：
  1. 默认（scharr / add）与改动前逐字节一致 —— 历史产物不能因为加了开关就变；
  2. 三种算子都归一到真实数学梯度：同 strength 下平均梯度幅值同量级；
  3. 三种算子都走周期环绕：边界不许长假坡；
  4. overlay 只换合成方式：A 不动、法线仍是单位向量、不出 NaN。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np

import core.bedrock_convert as bc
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


# 造一张 64x64 的 _n：高度用正弦起伏（可平铺），法线由同一高度求出来
N = 64
yy, xx = np.mgrid[0:N, 0:N]
h = 0.5 + 0.32 * np.sin(xx / N * 2 * np.pi * 2) * np.cos(yy / N * 2 * np.pi * 2)
dx = np.roll(h, -1, 1) - np.roll(h, 1, 1)
dy = np.roll(h, -1, 0) - np.roll(h, 1, 0)
n = np.dstack([-dx * 18, dy * 18, np.ones_like(h)])
n /= np.linalg.norm(n, axis=-1, keepdims=True)
nrm = np.empty((N, N, 4), np.uint8)
nrm[..., :3] = np.clip((n * 0.5 + 0.5) * 255.0, 0, 255).round()
nrm[..., 3] = (h * 255).round()


def tilt_deg(a):
    v = a[..., :3].astype(np.float64) / 255.0 * 2 - 1
    v /= np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-6)
    return float(np.degrees(np.arccos(np.clip(v[..., 2], -1, 1))).mean())


def seam_ratio(a):
    r = a[..., 0].astype(int)
    edge = np.abs(r[:, 0] - r[:, -1]).mean()
    inner = np.abs(np.diff(r, axis=1)).mean()
    return edge / max(inner, 1e-6)


def grad_mag(operator, strength=20.0):
    q = h
    gx, gy = bc.wrap_gradients(q, operator)
    return float(np.hypot(gx, gy).mean() * strength)


BASE = dict(levels=5, soft=0.6, strength=30.0, blend=1.0,
            quant_height=True, mode="smooth", auto_range=True, edge=2.0)

# 1. 默认值与显式默认等价；旧调用（不传新参）也一模一样
d = bc.bake_normal_from_height(nrm, **BASE)
e = bc.bake_normal_from_height(nrm, operator="scharr", blend_mode="add", **BASE)
check("默认 == 显式 scharr/add", np.array_equal(d, e))

cfg = bc.bake_options({})
check("默认 operator=scharr", cfg["operator"] == "scharr", cfg["operator"])
check("默认 blend_mode=add", cfg["blend_mode"] == "add", cfg["blend_mode"])

# 2. 口径清洗：脏值/大小写
cfg = bc.bake_options({"bake": {"operator": "SIMPLE", "blend_mode": "Overlay"}})
check("operator 归一小写", cfg["operator"] == "simple", cfg["operator"])
check("blend_mode 归一小写", cfg["blend_mode"] == "overlay", cfg["blend_mode"])
cfg = bc.bake_options({"bake": {"operator": "laplacian", "blend_mode": "multiply"}})
check("未知算子回落 scharr", cfg["operator"] == "scharr", cfg["operator"])
check("未知合成回落 add", cfg["blend_mode"] == "add", cfg["blend_mode"])

# 3. 三种算子量级一致（归一到真实数学梯度）
mags = {op: grad_mag(op) for op in ("simple", "sobel", "scharr")}
lo, hi = min(mags.values()), max(mags.values())
check("三算子梯度量级 ±12%", hi / max(lo, 1e-9) < 1.12, {k: round(v, 5) for k, v in mags.items()})

# 4. 三种算子都能真的改法线，且都不在边界造假坡
for op in ("scharr", "sobel", "simple"):
    out = bc.bake_normal_from_height(nrm, operator=op, **BASE)
    check("%s 改变法线" % op, not np.array_equal(out[..., :3], nrm[..., :3]))
    check("%s 无假坡" % op, seam_ratio(out) < 1.5, "%.2f" % seam_ratio(out))
    check("%s A 不动" % op, np.array_equal(out[..., 3], nrm[..., 3]))

# 5. simple 无平滑，高频处梯度会比 scharr 大（这里故意用两周期/64px 的高频正弦），
#    所以判的是「同量级」而不是「几乎相同」；真实贴图的差距见 README。
t = {op: tilt_deg(bc.bake_normal_from_height(nrm, operator=op, **BASE))
     for op in ("scharr", "sobel", "simple")}
check("simple 与 scharr 倾角差 < 12°", abs(t["simple"] - t["scharr"]) < 12.0,
      {k: round(v, 2) for k, v in t.items()})

# 6. overlay：A 不动、单位向量、无 NaN、确实与叠加不同
add = bc.bake_normal_from_height(nrm, blend_mode="add", **BASE)
ovl = bc.bake_normal_from_height(nrm, blend_mode="overlay", **BASE)
check("overlay A 不动", np.array_equal(ovl[..., 3], nrm[..., 3]))
check("overlay 无 NaN", not np.isnan(ovl.astype(np.float64)).any())
check("overlay 与叠加不同", not np.array_equal(ovl[..., :3], add[..., :3]))
v = ovl[..., :3].astype(np.float64) / 255.0 * 2 - 1
norm = np.linalg.norm(v, axis=-1)
check("overlay 法线为单位向量", float(norm.mean()) > 0.90 and float(norm.max()) <= 1.02,
      round(float(norm.mean()), 4))
check("overlay 也有坡度", tilt_deg(ovl) > 6.0, "%.1f°" % tilt_deg(ovl))
check("overlay 比叠加更平（保细部）", tilt_deg(ovl) <= tilt_deg(add) + 0.5,
      "%.1f° vs %.1f°" % (tilt_deg(ovl), tilt_deg(add)))

# 7. blend=0 时两种合成方式都该回到原法线
z_add = bc.bake_normal_from_height(nrm, **{**BASE, "blend": 0.0})
z_ovl = bc.bake_normal_from_height(nrm, blend_mode="overlay", **{**BASE, "blend": 0.0})
check("blend=0 叠加=原法线(±1)", np.abs(z_add[..., :3].astype(int) - nrm[..., :3]).max() <= 1,
      np.abs(z_add[..., :3].astype(int) - nrm[..., :3]).max())
check("blend=0 overlay=原法线(±1)", np.abs(z_ovl[..., :3].astype(int) - nrm[..., :3]).max() <= 1,
      np.abs(z_ovl[..., :3].astype(int) - nrm[..., :3]).max())

# 8. 端到端：两个新档经 normal_array 后 B 仍是有意义的 Z
for mode in ("add", "overlay"):
    for op in ("scharr", "simple"):
        o = bc.normal_array(bc.bake_normal_from_height(nrm, operator=op, blend_mode=mode, **BASE), False)
        check("%s/%s → normal_array B 合理" % (op, mode), 150 < o[..., 2].mean() <= 255,
              round(float(o[..., 2].mean()), 1))

# 9. 增量清单签名：默认档要与加开关前完全一样（否则老清单全失效、整包白重转），
#    切到 simple/overlay 才必须让签名变、逼出重转。
def _old_sig(opt):
    bake = bc.bake_options(opt)
    return [bake["on"], bake["mode"], bake["levels"], bake["soft"], bake["strength"],
            bake["blend"], bake["quant_height"], bake["auto_range"], bake["edge"]]


opt_def = {"bake": {"on": True, "mode": "smooth", "levels": 5, "soft": 0.6,
                    "strength": 40.0, "blend": 1.0, "quant_height": True,
                    "auto_range": True, "edge": 2.0}}
check("默认档签名与旧版一致", bc._manifest_opt(opt_def)["bake"] == _old_sig(opt_def),
      bc._manifest_opt(opt_def)["bake"])
for key, val in (("operator", "simple"), ("blend_mode", "overlay")):
    opt = {"bake": dict(opt_def["bake"], **{key: val})}
    check("%s=%s 会改签名" % (key, val), bc._manifest_opt(opt)["bake"] != _old_sig(opt))

print("\nPASS=%d FAIL=%d" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
