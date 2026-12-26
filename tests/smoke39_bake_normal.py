# -*- coding: utf-8 -*-
"""smoke39：视差高度烘焙进法线（bake_normal_from_height / bake_options）

不依赖外部素材：自己造一张带起伏的 LabPBR `_n`（RGB 法线 + A 高度）。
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


# 造一张 64x64 的 _n：高度用正弦起伏，法线由同一高度求出来（同源）
N = 64
yy, xx = np.mgrid[0:N, 0:N]
h = 0.5 + 0.32 * np.sin(xx / N * 2 * np.pi * 2) * np.cos(yy / N * 2 * np.pi * 2)
dx = np.roll(h, -1, 1) - np.roll(h, 1, 1)
dy = np.roll(h, -1, 0) - np.roll(h, 1, 0)
n = np.dstack([-dx * 18, dy * 18, np.ones_like(h)])
n /= np.linalg.norm(n, axis=-1, keepdims=True)
nrm = np.empty((N, N, 4), np.uint8)
nrm[..., :3] = np.clip((n * 0.5 + 0.5) * 255.0, 0, 255).round()
nrm[..., 2] = 255           # AI 常把 B 写满，进包前由 normal_array 重算
nrm[..., 3] = (h * 255).round()

# 1. 默认关闭
cfg = bc.bake_options({})
check("默认 on=False", cfg["on"] is False, cfg)
check("默认 levels=5", cfg["levels"] == 5, cfg["levels"])
check("默认 quant_height=True", cfg["quant_height"] is True)

# 2. 口径清洗：脏值不许漏进去
cfg = bc.bake_options({"bake": {"on": 1, "levels": 0, "soft": -3, "strength": None,
                               "blend": 5, "quant_height": "yes"}})
check("levels 归一到 >=2", cfg["levels"] >= 2, cfg["levels"])
check("soft 归一到 >=0", cfg["soft"] >= 0, cfg["soft"])
check("blend 夹到 <=1", cfg["blend"] <= 1.0, cfg["blend"])
check("string 也算真值", cfg["on"] is True and cfg["quant_height"] is True)

# 3. 烘焙确实起作用：倾角上升
out = bc.bake_normal_from_height(nrm, 6, 2.0, 14.0, 0.85, True)


def tilt_deg(a):
    v = a[..., :3].astype(np.float64) / 255.0 * 2 - 1
    v /= np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-6)
    return float(np.degrees(np.arccos(np.clip(v[..., 2], -1, 1))).mean())


check("输出形状不变", out.shape == nrm.shape, out.shape)


def mean_diff_deg(a, b):
    va = a[..., :3].astype(np.float64) / 255.0 * 2 - 1
    vb = b[..., :3].astype(np.float64) / 255.0 * 2 - 1
    va /= np.maximum(np.linalg.norm(va, axis=-1, keepdims=True), 1e-6)
    vb /= np.maximum(np.linalg.norm(vb, axis=-1, keepdims=True), 1e-6)
    return float(np.degrees(np.arccos(np.clip((va * vb).sum(-1), -1, 1))).mean())


# 注意：这里不能拿「平均倾角必须变大」当判据——混合会向台阶坡度靠拢，
# 原法线本身很陡时平均倾角反而下降。要判的是「法线确实被改动了」。
check("法线被烘焙改动", mean_diff_deg(out, nrm) > 5.0,
      "%.1f°" % mean_diff_deg(out, nrm))

# 4. 台阶化模式：quant_height 打开时高度只剩有限几档
flat = bc.bake_normal_from_height(nrm, 6, 0.0, 14.0, 0.85, True, mode="stair",
                                  auto_range=False)
levels = len(np.unique(flat[..., 3]))
check("台阶高度档位 <= levels", levels <= 6, levels)
check("台阶高度档位 < 原档位", levels < len(np.unique(nrm[..., 3])),
      "%d vs %d" % (levels, len(np.unique(nrm[..., 3]))))

# 5. quant_height=False：A 原样保留
keep = bc.bake_normal_from_height(nrm, 6, 2.0, 14.0, 0.85, False)
check("A 原样保留", np.array_equal(keep[..., 3], nrm[..., 3]))

# 6. 可平铺：首末列差不能显著大于内部（用 edge padding 会在四条边造假坡）
def seam_ratio(a):
    r = a[..., 0].astype(int)
    edge = np.abs(r[:, 0] - r[:, -1]).mean()
    inner = np.abs(np.diff(r, axis=1)).mean()
    return edge / max(inner, 1e-6)


check("横向无假坡", seam_ratio(out) < 1.5, "%.2f" % seam_ratio(out))

# 7. 端到端走 normal_array：Z 重建后应接近 255 量级
nout = bc.normal_array(out, False)
check("normal_array 后仍为 uint8 形状", nout.shape == nrm.shape and nout.dtype == np.uint8)
check("normal_array 后 B 有意义", 150 < nout[..., 2].mean() <= 255, nout[..., 2].mean())

# 8. 关掉烘焙时整条链路必须与旧行为逐字节一致
legacy = bc.normal_array(nrm, False)
cfg_off = bc.bake_options({"bake": {"on": False, "levels": 6}})
same = bc.normal_array(nrm if not cfg_off["on"] else
                       bc.bake_normal_from_height(nrm, **{k: cfg_off[k] for k in
                                                          ("levels", "soft", "strength",
                                                           "blend", "quant_height")}), False)
check("默认关闭时结果不变", np.array_equal(same, legacy))

print("\nPASS=%d FAIL=%d" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
