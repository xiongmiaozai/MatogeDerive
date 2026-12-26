# -*- coding: utf-8 -*-
"""无缝核心算法：接缝量化 + v5 窄带嫁接 + 分通道修缝。

算法来源是 `05_工具/tools/make_tileable5.py`（现行唯一路线），这里只做三件事：
1. 把「单张方图」推广到「非方图 + 任意通道数」；
2. 加上接缝比 / 边缘细节比的量化（对齐 check_seamless.py 口径）；
3. 把 albedo / _n(含 alpha 高度) / _s / _m / _h 的分通道处理串成一次调用。

铁律（与 SKILL 保持一致，不许在软件里开口子）：
- 只改边界 band 宽，图内部一个像素不动；整图 quilting 重排是已证伪路线，这里不提供。
- band 是**1024x 下的绝对像素**；非 1024x 的图按 边长/1024 等比换算，并在报告里标注。
- 顺序固定：albedo 无缝 → 法线（重归一化）→ 单独修 alpha 高度。
- `_s` 的 A 是发光掩码，属于「离散信息」，只 wrap RGB，A 永远不动。
"""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageFile

ImageFile.LOAD_TRUNCATED_IMAGES = True

# Pillow 9.1 起常量挪进 Image.Resampling，老版本还在顶层；两边都兼容
_RES = getattr(Image, "Resampling", Image)
BOX = _RES.BOX
LANCZOS = _RES.LANCZOS

BASE_BAND = 72          # 1024x 下的默认带宽（绝对像素）
MIN_BAND = 12           # 等比换算后的下限，再小割线没有意义
HARD_MIN_SIDE = 256     # 小于这个边长拒绝跑：这是派生包，应该回母包重采样
SEAM_FIX = 1.30         # 超过建议修（SKILL 口径）
SEAM_VISIBLE = 1.60     # 超过视为肉眼可见
BAND_SOFT = 0.60        # 边缘细节 / 内部细节，低于此说明边缘被洗平

CHANNEL_SUFFIX = ("_n", "_s", "_m", "_h")


# ------------------------------------------------------------------ 基础工具
def channel_of(stem: str) -> str:
    """从文件名主干判通道：base / _n / _s / _m / _h。"""
    low = stem.lower()
    for suf in CHANNEL_SUFFIX:
        if low.endswith(suf):
            return suf
    return "base"


def group_key(stem: str) -> str:
    """同一张贴图的各通道归到同一个 key（去掉通道后缀）。"""
    low = stem
    for suf in CHANNEL_SUFFIX:
        if low.lower().endswith(suf):
            return low[: -len(suf)]
    return low


def load_rgba(path: Path) -> np.ndarray:
    img = Image.open(path)
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGBA" if (img.mode in ("LA", "PA") or "A" in img.mode) else "RGB")
    arr = np.asarray(img, dtype=np.uint8)
    if arr.ndim == 2:
        arr = np.stack([arr] * 3, -1)
    return arr


def save_like(path: Path, arr: np.ndarray, src_mode: str | None = None) -> None:
    """按原图通道数落盘：原图 RGB 就不凭空长出 alpha。"""
    arr = np.clip(arr, 0, 255).astype(np.uint8)
    if src_mode == "RGB" and arr.shape[-1] == 4:
        arr = arr[..., :3]
    mode = "RGBA" if arr.shape[-1] == 4 else "RGB"
    Image.fromarray(arr, mode).save(path, optimize=False)


# ------------------------------------------------------------------ 量化
def _grad(a: np.ndarray, axis: int) -> np.ndarray:
    a = a.astype(np.float32)
    if axis == 1:
        return np.abs(a[:, 1:] - a[:, :-1]).mean(-1)
    return np.abs(a[1:, :] - a[:-1, :]).mean(-1)


def seam_metrics(arr: np.ndarray) -> dict:
    """接缝比 + 边缘细节比。arr 允许 HxW 或 HxWxC。"""
    a = np.asarray(arr, dtype=np.float32)
    if a.ndim == 2:
        a = a[..., None]
    gx = float(_grad(a, 1).mean()) or 1e-6
    gy = float(_grad(a, 0).mean()) or 1e-6
    lr = float(np.abs(a[:, 0] - a[:, -1]).mean())
    tb = float(np.abs(a[0, :] - a[-1, :]).mean())
    lr_ratio = lr / gx
    tb_ratio = tb / gy
    # 边缘细节 vs 内部细节（check_seamless 的 band_ratio 口径）
    h, w = a.shape[:2]
    bx, by = max(1, int(w * 0.04)), max(1, int(h * 0.04))
    outer_x = np.concatenate([a[:, :bx], a[:, -bx:]], 1)
    outer_y = np.concatenate([a[:by, :], a[-by:, :]], 0)
    outer_detail = float(_grad(outer_x, 1).mean() + _grad(outer_y, 0).mean()) / 2
    inner_detail = (float(_grad(a[:, bx:-bx], 1).mean()) if w > 2 * bx else gx)
    band_ratio = outer_detail / (inner_detail or 1e-6)
    return {
        "lr": lr_ratio,
        "tb": tb_ratio,
        "worst": max(lr_ratio, tb_ratio),
        "band": band_ratio,
        "size": [int(w), int(h)],
    }


def grade(m: dict) -> str:
    if m["worst"] >= SEAM_VISIBLE or m["band"] < BAND_SOFT:
        return "bad"
    if m["worst"] >= SEAM_FIX:
        return "warn"
    return "ok"


# ------------------------------------------------------------------ v5 窄带嫁接
def min_seam(E: np.ndarray) -> np.ndarray:
    """DP 最小误差割线：误差图上求一条从首行到尾行代价最小的路径。"""
    H, W = E.shape
    c = E.astype(np.float64).copy()
    back = np.zeros((H, W), np.int8)
    for v in range(1, H):
        prev = c[v - 1]
        left = np.concatenate(([np.inf], prev[:-1]))
        right = np.concatenate((prev[1:], [np.inf]))
        stack = np.stack([left, prev, right])
        idx = np.argmin(stack, axis=0)
        c[v] += stack[idx, np.arange(W)]
        back[v] = idx - 1
    seam = np.zeros(H, np.int32)
    seam[-1] = int(np.argmin(c[-1]))
    for v in range(H - 1, 0, -1):
        seam[v - 1] = seam[v] + back[v, seam[v]]
    return np.clip(seam, 0, W - 1)


def _blend(a: np.ndarray, band: int, axis: int, rng, n_cand: int = 300) -> np.ndarray:
    """axis=1 处理左右缝，axis=0 处理上下缝。只改前 band 列/行。"""
    A = a if axis == 1 else np.swapaxes(a, 0, 1)
    h, w = A.shape[:2]
    if w <= 2 * band or band < MIN_BAND:
        return a
    edge = A[:, -1]
    best, best_w = None, None
    for _ in range(n_cand):
        ox = int(rng.integers(band, w - band))
        wnd = A[:, ox:ox + band]
        err = float(np.abs(wnd[:, 0].astype(np.float32) - edge.astype(np.float32)).mean())
        if best is None or err < best:
            best, best_w = err, wnd
    if best_w is None:
        return a
    E = np.abs(best_w.astype(np.float32) - A[:, :band].astype(np.float32)).mean(-1)
    seam = min_seam(E)
    take = np.arange(band)[None, :] >= seam[:, None]
    out = A.copy()
    out[:, :band] = np.where(take[..., None], best_w, A[:, :band])
    return out if axis == 1 else np.swapaxes(out, 0, 1)


def wrap_seam(arr: np.ndarray, band: int, seed: int = 3, sides=("lr", "tb")) -> np.ndarray:
    a = np.asarray(arr)
    rng = np.random.default_rng(seed)
    out = a
    if "lr" in sides:
        out = _blend(out, band, 1, rng)
    if "tb" in sides:
        out = _blend(out, band, 0, rng)
    return np.clip(out, 0, 255).astype(np.uint8)


def renormalize_normal(rgb: np.ndarray) -> np.ndarray:
    """wrap 之后法线长度会漂移，必须重新归一化，否则光照发灰。"""
    v = rgb.astype(np.float32) / 255.0 * 2.0 - 1.0
    n = np.sqrt((v * v).sum(-1, keepdims=True))
    n[n < 1e-6] = 1e-6
    v = v / n
    return np.clip((v + 1.0) * 0.5 * 255.0, 0, 255).astype(np.uint8)


def band_for(side: int, band: int) -> int:
    """band 是 1024x 下的绝对像素，其它边长等比换算。"""
    if side == 1024:
        return int(band)
    return max(MIN_BAND, int(round(band * (side / 1024.0))))


# ------------------------------------------------------------------ 扫描
def measure_path(path: Path, probe: int = 256) -> dict | None:
    """快速量一张图：先 BOX 降到 probe 边长再算比值。

    seam_ratio 是「跨边界差 ÷ 图内差」，是比值，降采样后口径一致；
    扫描 870 张 1024x 原图直量要 4 分多钟，降到 256 后是秒级。
    真正修图时仍用原图全分辨率。
    """
    try:
        with Image.open(path) as im:
            w, h = im.size
            if w != h:
                return None
            small = im.convert("RGB").resize((probe, probe), BOX)
    except Exception:  # noqa: BLE001 — 坏图不阻断整轮扫描
        return None
    m = seam_metrics(np.asarray(small, dtype=np.uint8))
    m["size"] = [int(w), int(h)]
    return m


def scan(root: Path, recursive: bool = True, workers: int = 8, probe: int = 256) -> list[dict]:
    """扫一个目录：以 albedo 为组，带出通道存在情况与接缝指标（多线程）。"""
    root = Path(root)
    if not root.is_dir():
        return []
    it = root.rglob("*.png") if recursive else root.glob("*.png")
    groups: dict[Path, dict[str, Path]] = {}
    for p in it:
        if not p.is_file():
            continue
        g = groups.setdefault(p.parent / group_key(p.stem), {})
        g[channel_of(p.stem)] = p
    targets = [(k, v["base"], sorted(v.keys())) for k, v in groups.items() if "base" in v]

    def work(row):
        key, base, chans = row
        m = measure_path(base, probe)
        if m is None:
            return None
        return {
            "group": key.name,
            "albedo": str(base),
            "channels": chans,
            "lr": round(m["lr"], 3),
            "tb": round(m["tb"], 3),
            "band": round(m["band"], 3),
            "size": m["size"],
            "grade": grade(m),
        }

    items: list[dict] = []
    if workers > 1:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for res in pool.map(work, targets):
                if res:
                    items.append(res)
    else:
        items = [r for r in (work(t) for t in targets) if r]
    items.sort(key=lambda it: -max(it["lr"], it["tb"]))
    return items


# ------------------------------------------------------------------ 修一张
def apply_channel(arr: np.ndarray, ch: str, band: int, seed: int = 3,
                  opts: dict | None = None) -> np.ndarray:
    """按通道口径 wrap 一张（纯内存，不落盘）。base / _n / _s / _m / _h 各走各的规矩。"""
    opts = opts or {}
    h, w = arr.shape[:2]
    b = min(band_for(w, band), band_for(h, band))
    out = arr

    if ch == "base":
        out = wrap_seam(out, b, seed)
    elif ch == "_n":
        rgb = wrap_seam(out[..., :3], b, seed)
        if opts.get("renorm", True):
            rgb = renormalize_normal(rgb)
        if out.shape[-1] == 4:
            # A 是 POM 高度：单独 wrap，不参与法线归一化
            if opts.get("fix_height", True):
                out = np.concatenate([rgb, wrap_seam(out[..., 3:4], b, seed)], -1)
            else:
                out = np.concatenate([rgb, out[..., 3:4]], -1)
        else:
            out = rgb
    elif ch == "_s":
        rgb = wrap_seam(out[..., :3], b, seed)
        # A 是发光掩码（离散信息），绝不做插值搬动
        out = np.concatenate([rgb, out[..., 3:4]], -1) if out.shape[-1] == 4 else rgb
    else:  # _m / _h：整张按普通图处理
        out = wrap_seam(out, b, seed)
    return out


def preview_wrap(path: Path, ch: str, band: int, seed: int = 3,
                 opts: dict | None = None, max_side: int = 512) -> np.ndarray:
    """调参预览：降到 max_side 再 wrap，band 等比缩小，几百毫秒内出图、不写盘。

    观感与全分辨率等价（band 按边长/1024 等比），只是细节没那么利。
    真正落盘仍走全分辨率。
    """
    with Image.open(path) as im:
        w, h = im.size
        scale = min(1.0, max_side / float(max(w, h)))
        size = (max(8, int(round(w * scale))), max(8, int(round(h * scale))))
        src = im.convert("RGB").resize(size, BOX)
    arr = np.asarray(src, dtype=np.uint8)
    arr4 = np.concatenate([arr, np.full(arr.shape[:2] + (1,), 255, np.uint8)], -1)
    b = max(MIN_BAND, int(round(band * (size[0] / 1024.0))))
    return apply_channel(arr4, "base" if ch in ("base", "_n", "_s") else ch, b, seed, opts)


def _fix_channel_file(path: Path, ch: str, band: int, seed: int, opts: dict) -> dict:
    arr = load_rgba(path)
    with Image.open(path) as _im:
        mode = _im.mode
    h, w = arr.shape[:2]
    b = min(band_for(w, band), band_for(h, band))
    before = seam_metrics(arr[..., :3] if arr.shape[-1] >= 3 else arr)
    out = apply_channel(arr, ch, band, seed, opts)

    after = seam_metrics(out[..., :3] if out.shape[-1] >= 3 else out)
    save_like(path, out, mode)
    return {
        "path": str(path),
        "channel": ch,
        "band": b,
        "before": round(before["worst"], 3),
        "after": round(after["worst"], 3),
    }


def fix_group(item: dict, band: int, seed: int, opts: dict,
              out_root: Path | None, src_root: Path | None,
              inplace: bool = False) -> dict:
    """修一组贴图。out_root 有值就镜像到该目录，按通道分开处理，顺序固定。"""
    base = Path(item["albedo"])
    results = []
    order = ["base", "_n", "_s", "_m", "_h"]
    chans = [c for c in order if c in (item.get("channels") or [])]
    for ch in chans:
        src = Path(item["albedo"]) if ch == "base" else None
        if ch != "base":
            cand = base.with_name(f"{base.stem}{ch}.png")
            src = cand if cand.is_file() else None
        if src is None:
            continue
        if not inplace and out_root is not None:
            rel = Path(src).relative_to(src_root) if src_root else Path(src.name)
            dst = Path(out_root) / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            target = dst
        else:
            target = src
            bak = src.with_suffix(src.suffix + ".bak_seam")
            if not bak.exists():
                shutil.copy2(src, bak)
        try:
            results.append(_fix_channel_file(target, ch, band, seed, opts))
        except Exception as exc:  # noqa: BLE001 — 单张失败不中断整批
            results.append({"path": str(target), "channel": ch, "error": str(exc)})
    return {"group": item.get("group"), "channels": results}


def fix_many(items: list[dict], band: int, seed: int, opts: dict,
             out_root: Path | None, src_root: Path | None, inplace: bool,
             progress=None, should_stop=None) -> dict:
    started = time.time()
    done, failed = [], []
    total = len(items)
    for i, item in enumerate(items):
        if should_stop is not None and should_stop():
            break
        if progress:
            progress(i, total, item.get("group", ""))
        try:
            done.append(fix_group(item, band, seed, opts, out_root, src_root, inplace))
        except Exception as exc:  # noqa: BLE001
            failed.append({"group": item.get("group"), "error": str(exc)})
    if progress:
        progress(min(len(done) + len(failed), total), total, "完成")
    return {
        "ok": not failed,
        "done": done,
        "failed": failed,
        "total": total,
        "elapsed": round(time.time() - started, 2),
        "out_root": str(out_root) if out_root else "",
        "inplace": inplace,
    }


# ------------------------------------------------------------------ 报告
def write_report(result: dict, out_dir: Path, scanned: list[dict] | None = None) -> tuple[Path, Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    data = {
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "band_note": "band 为 1024x 下的绝对像素；其它边长已按 边长/1024 等比换算",
        "inplace": result.get("inplace"),
        "total": result.get("total"),
        "elapsed": result.get("elapsed"),
        "groups": result.get("done"),
        "failed": result.get("failed"),
        "scan": scanned or [],
    }
    jp = out_dir / f"无缝报告_{stamp}.json"
    jp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    lines = [f"# 无缝修补报告 {data['at']}", "",
             f"- 模式：{'原地写回（.bak_seam 备份）' if data['inplace'] else '镜像输出'}",
             f"- 组数：{data['total']}　耗时：{data['elapsed']}s",
             f"- {data['band_note']}", ""]
    lines += ["| 组 | 通道 | band | 修前 | 修后 |", "|---|---|---|---|---|"]
    for g in data["groups"] or []:
        for c in g.get("channels") or []:
            if c.get("error"):
                lines.append(f"| {g.get('group')} | {c.get('channel')} | - | 失败 | {c['error'][:40]} |")
            else:
                lines.append(f"| {g.get('group')} | {c.get('channel')} | {c.get('band')} | "
                             f"{c.get('before')} | {c.get('after')} |")
    if data["failed"]:
        lines += ["", "## 失败", ""]
        lines += [f"- {f.get('group')}：{f.get('error')}" for f in data["failed"]]
    mp = out_dir / f"无缝报告_{stamp}.md"
    mp.write_text("\n".join(lines), encoding="utf-8")
    return jp, mp


def tile_preview(path: Path, px: int = 512) -> np.ndarray:
    """2×2 平铺预览（只给人看，验收仍看数值）。统一成 RGBA，alpha<32 的洞压成底色。"""
    arr = load_rgba(Path(path))
    if arr.ndim == 2:
        arr = np.stack([arr] * 3, -1)
    if arr.shape[-1] == 4:
        a = arr[..., 3:4].astype(np.float32) / 255.0
        rgb = arr[..., :3].astype(np.float32) * a + 30 * (1 - a)
        arr = np.concatenate([rgb, np.full_like(rgb[..., :1], 255)], -1).astype(np.uint8)
    else:
        arr = np.concatenate([arr[..., :3],
                              np.full(arr.shape[:2] + (1,), 255, np.uint8)], -1)
    h, w = arr.shape[:2]
    tile = np.concatenate([np.concatenate([arr, arr], 1)] * 2, 0)
    img = Image.fromarray(np.ascontiguousarray(tile), "RGBA")
    img = img.resize((px, px), LANCZOS if w >= px else Image.NEAREST)
    return np.asarray(img)
