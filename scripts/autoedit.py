#!/usr/bin/env python3
"""A7C II 批量自动修图。原片只读，结果写到 输出文件夹/<风格>/。

用法:  python3 autoedit.py 照片文件夹或单张 输出文件夹 [--look cream|warm|rich|cine|natural|film|camera|both] [--ev 0.3] [--redo]
依赖:  pip install rawpy opencv-python-headless numpy pillow
"""
import argparse, struct, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import cv2, numpy as np, rawpy
from PIL import Image
import grade

LUM = np.array([.2126, .7152, .0722], np.float32)
STRIP = 256


def to_lin(v):  return np.where(v <= .04045, v / 12.92, ((v + .055) / 1.055) ** 2.4)
def to_srgb(v): return np.where(v <= .0031308, v * 12.92, 1.055 * np.maximum(v, 1e-9) ** (1 / 2.4) - .055)


def lens_params(path):
    """读取索尼写在 RAW 里的镜头校正数据 (畸变 / 色差 / 暗角)。"""
    want = {0x7032: 'vig', 0x7035: 'ca', 0x7037: 'dist'}
    out = {}
    with open(path, 'rb') as f:
        head = f.read(8)
        if head[:2] != b'II': return out
        todo, seen = [struct.unpack('<I', head[4:])[0]], set()
        while todo:
            off = todo.pop()
            if not off or off in seen: continue
            seen.add(off); f.seek(off)
            raw = f.read(2)
            if len(raw) < 2: continue
            n = struct.unpack('<H', raw)[0]
            ents = [struct.unpack('<HHI4s', f.read(12)) for _ in range(n)]
            nxt = f.read(4)
            if len(nxt) == 4: todo.append(struct.unpack('<I', nxt)[0])
            for tag, typ, cnt, val in ents:
                if tag == 0x014a:
                    if cnt == 1: todo.append(struct.unpack('<I', val)[0])
                    else:
                        f.seek(struct.unpack('<I', val)[0]); todo += struct.unpack(f'<{cnt}I', f.read(4 * cnt))
                elif tag in want and typ == 8 and cnt > 2:
                    f.seek(struct.unpack('<I', val)[0])
                    a = struct.unpack(f'<{cnt}h', f.read(2 * cnt)); out[want[tag]] = np.array(a[1:1 + a[0]], np.float32)
    return out


def fix_lens(img, p):
    if 'dist' not in p: return img
    h, w = img.shape[:2]; d = p['dist']; n = len(d)
    knots = (np.arange(n) + .5) / (n - 1)
    base = d * 2.0 ** -14 + 1
    ca = p.get('ca'); chan = [base, base, base]
    if ca is not None and len(ca) == 2 * n:
        chan = [base * (ca[:n] * 2.0 ** -21 + 1), base, base * (ca[n:] * 2.0 ** -21 + 1)]
    cy, cx = (h - 1) / 2, (w - 1) / 2; rmax = np.hypot(cx, cy)
    edge = np.array([min(cx, cy), cx, cy, rmax]) / rmax
    scale = 1 / max(np.interp(np.linspace(edge.min(), 1, 64), knots, c).max() for c in chan)  # 裁掉黑边
    r = np.linspace(0, 1.05, 4096)
    if 'vig' in p and len(p['vig']) == n:
        vig = 2 ** (.5 - 2 ** (p['vig'] * 2.0 ** -13 - 1)); vg = (1 / np.interp(r, knots, vig) ** 2).astype(np.float32)
    else: vg = np.ones(4096, np.float32)
    luts = [(scale * np.interp(r * scale, knots, c)).astype(np.float32) for c in chan]
    x = (np.arange(w, dtype=np.float32) - cx)[None]
    out = np.empty_like(img)
    src = cv2.split(img)

    def job(y0):
        y1 = min(h, y0 + STRIP); y = (np.arange(y0, y1, dtype=np.float32) - cy)[:, None]
        q = np.sqrt(x * x + y * y) / rmax * (4095 / 1.05); idx = q.astype(np.int32)
        for c in range(3):
            k = luts[c][idx]
            s = cv2.remap(src[c], (x * k + cx).astype(np.float32), (y * k + cy).astype(np.float32), cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
            out[y0:y1, :, c] = np.clip(s * vg[idx], 0, 65535)
    with ThreadPoolExecutor(4) as ex: list(ex.map(job, range(0, h, STRIP)))
    return out


def load(path):
    """返回 16bit 线性图, 相机直出预览 (用来参考亮度), ISO, exif"""
    exif = Image.Exif(); iso = 100
    try:
        with open(path, 'rb') as fh:
            if path.suffix.lower() == '.arw': src = Image.Exif(); src.load_from_fp(fh)
            else: src = Image.open(fh).getexif()
            sub = src.get_ifd(0x8769)
            for t in (0x010f, 0x0110, 0x0132, 0x013b, 0x8298):
                if t in src: exif[t] = src[t]
            keep = exif.get_ifd(0x8769)
            for t in (0x829a, 0x829d, 0x8822, 0x8827, 0x9003, 0x9004, 0x9010, 0x9011, 0x9012, 0x9204, 0x9207, 0x920a, 0xa405, 0xa432, 0xa433, 0xa434):
                if t in sub: keep[t] = sub[t]
            iso = sub.get(0x8827, 100); iso = iso[0] if isinstance(iso, tuple) else iso
    except Exception as e: print('   exif 读取失败:', e)
    if path.suffix.lower() in ('.jpg', '.jpeg'):
        im = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)
        return (to_lin(np.arange(256) / 255) * 65535).astype(np.uint16)[im], None, iso, exif
    with rawpy.imread(str(path)) as r:
        ref = None
        try:
            t = r.extract_thumb()
            if t.format == rawpy.ThumbFormat.JPEG:
                ref = cv2.cvtColor(cv2.imdecode(np.frombuffer(t.data, np.uint8), cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION), cv2.COLOR_BGR2RGB)
                flip = r.sizes.flip
                ref = np.rot90(ref, {5: 1, 6: 3, 3: 2}.get(flip, 0)) if flip in (3, 5, 6) and ref.shape[1] > ref.shape[0] else ref
        except Exception: pass
        fb = rawpy.FBDDNoiseReductionMode.Light if iso >= 1600 else rawpy.FBDDNoiseReductionMode.Off
        img = r.postprocess(use_camera_wb=True, output_bps=16, gamma=(1, 1), no_auto_bright=True,
                            highlight_mode=rawpy.HighlightMode.Blend, fbdd_noise_reduction=fb)
    return fix_lens(img, lens_params(path)), ref, iso, exif


def tone_curve(white, contrast):
    m = .1845; k = m ** contrast * (1 / m - 1)
    f = lambda v: v ** contrast / (v ** contrast + k)
    x = np.linspace(0, 1, 65536) ** 2 * white              # 平方采样, 暗部更密
    return (to_srgb(np.clip(f(np.maximum(x, 1e-9)) / f(white), 0, 1)) * 255).astype(np.float32)


def develop(img, ref, ev, is_raw, lut=None):
    h, w = img.shape[:2]
    small = cv2.resize(img, (w // 8, h // 8), interpolation=cv2.INTER_AREA).astype(np.float32) / 65535
    Y = np.maximum(small @ LUM, 1e-5)
    g0 = 1.0
    if is_raw:
        g0 = 2.0
        if ref is not None:                                 # 以相机自己的亮度为起点
            jy = to_lin(cv2.resize(ref, (Y.shape[1], Y.shape[0]), interpolation=cv2.INTER_AREA) / 255.) @ LUM
            mid = (jy > .06) & (jy < .45)
            if mid.sum() > 500: g0 = float(np.clip(np.median(jy[mid] / Y[mid]), .7, 6))
    L = np.log2(Y * g0)
    auto = float(np.clip(.40 * (np.log2(.14) - L.mean()), -.2, .65 if is_raw else .5))
    bright = float((L > 0).mean())
    auto -= min(.3, bright * 1.2)                           # 大面积高光时收一点
    gain = g0 * 2 ** (auto + ev)
    L = np.log2(Y * gain)
    # 边缘保持的局部影调: 压高光, 提暗部
    rad = max(8, min(L.shape) // 12) * 2 + 1; box = lambda a: cv2.blur(a, (rad, rad))
    mu = box(L); var = np.maximum(box(L * L) - mu * mu, 0); a = var / (var + .6); b = mu - a * mu
    a, b = box(a), box(b)
    piv = np.log2(.18); sh, hi = (.20, .12) if is_raw else (.18, .10)
    top = float(np.percentile(Y, 99.7)) * gain               # 影调压缩之后, 高光实际落在哪
    top *= 2 ** (-max(0, np.log2(top) - piv) * hi)
    white = float(np.clip(top, .9, 8))
    curve = tone_curve(white, 1.55 if is_raw else 1.12)
    out = np.empty((h, w, 3), np.uint8)

    def job(y0):
        y1 = min(h, y0 + STRIP)
        s = img[y0:y1].astype(np.float32) * (gain / 65535)
        M = np.float32([[w // 8 / w, 0, .5 * (w // 8 / w) - .5], [0, h // 8 / h, (y0 + .5) * (h // 8 / h) - .5]])
        up = lambda m: cv2.warpAffine(m, M, (w, y1 - y0), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE)
        l = np.log2(np.maximum(s @ LUM, 1e-5)); base = up(a) * l + up(b)
        dlt = base - piv
        g = np.where(dlt < 0, -dlt * sh, -dlt * hi)
        g = np.where(g > 1.25, 1.25 + .15 * (g - 1.25), g)  # 纯黑的地方不硬拉, 免得全是噪点
        s *= np.exp2(g)[..., None]
        y = (s @ LUM)[..., None]
        sat = (1.12 if is_raw else 1.03) * (.45 + .55 * np.clip(y / .02, 0, 1))   # 最暗处降饱和, 去掉偏紫的噪点
        s = np.maximum(y + (s - y) * sat, 0)
        i = np.sqrt(np.minimum(s / white, 1)) * 65535
        v = curve[i.astype(np.uint16)]
        if lut is not None: v = np.clip(grade.apply(v / 255, lut), 0, 1) * 255       # 滤镜在变成 8 bit 之前套, 不会断层
        out[y0:y1] = v + .5
    with ThreadPoolExecutor(4) as ex: list(ex.map(job, range(0, h, STRIP)))
    return out, auto


def look_lut(img, ref, ev, is_raw, look):
    """校色 + 滤镜, 烤成一张 LUT。RAW 用它自己内嵌的相机成片校色相; JPG 本来就准, 只套滤镜。"""
    hue = None
    if is_raw and ref is not None:
        h, w = img.shape[:2]; size = (1400 * w // max(h, w), 1400 * h // max(h, w)); s = lambda a: cv2.resize(np.ascontiguousarray(a), size, interpolation=cv2.INTER_AREA)
        hue = grade.hue_fix(develop(s(img), s(ref), ev, True)[0], s(ref))
    return grade.bake(look, hue)


def defringe(c, y):
    """清掉布纹、栏杆上的彩色摩尔纹: 颜色只允许跟着亮度的边界变 (引导滤波), 真正的颜色边界不会糊"""
    h, w = y.shape; half = lambda a: cv2.resize(a, (w // 2, h // 2), interpolation=cv2.INTER_AREA).astype(np.float32); box = lambda a: cv2.blur(a, (15, 15))
    Y, C = half(y), half(c); my, mc = box(Y), box(C); a = (box(Y * C) - my * mc) / (box(Y * Y) - my * my + 40); b = mc - a * my
    up = lambda a: cv2.resize(box(a), (w, h), interpolation=cv2.INTER_LINEAR)
    return np.clip(up(a) * y + up(b) + .5, 0, 255).astype(np.uint8)


def clean(rgb, iso):
    """去伪色 + 降噪 (按 ISO 决定力度) + 细节锐化"""
    ycc = cv2.cvtColor(rgb, cv2.COLOR_RGB2YCrCb); y, cr, cb = cv2.split(ycc)
    h, w = y.shape; st = float(np.clip(np.log2(max(iso, 100) / 400) / 5, 0, 1)); flat = cv2.GaussianBlur(y, (0, 0), 2)
    mix = np.clip(cv2.blur(cv2.absdiff(y, flat), (31, 31)).astype(np.float32) / 6, 0, 1) if st == 0 else 1.       # 低 ISO 只处理有密集纹理的地方
    fringe = lambda c: np.clip(c + (defringe(c, flat).astype(np.float32) - c) * mix + .5, 0, 255).astype(np.uint8)
    cr, cb = fringe(cr), fringe(cb)
    if st > 0:
        def blotch(c):                                      # 高 ISO 的大块彩斑: 只取低频, 细茎和发丝的颜色已经在上面留住了
            q = cv2.resize(c, (w // 4, h // 4), interpolation=cv2.INTER_AREA)
            q = cv2.bilateralFilter(cv2.medianBlur(q, 5), 25, 7 + 8 * st, 10); k = .6 * st
            return cv2.addWeighted(cv2.resize(q, (w, h), interpolation=cv2.INTER_CUBIC), k, c, 1 - k, 0)
        cr, cb = blotch(cr), blotch(cb)
        y = cv2.addWeighted(cv2.fastNlMeansDenoising(y, None, (2 + 6 * st) * .6, 5, 13), .6, y, .4, 0)      # 再重就会把花瓣、布料的纹理抹平
    amt = 1.25 * (1 - st) ** 2 + .35                        # ISO 越高越轻, 免得把噪点锐化出来
    y = cv2.addWeighted(y, 1 + amt, cv2.GaussianBlur(y, (0, 0), .9), -amt, 0)
    return cv2.cvtColor(cv2.merge([y, cr, cb]), cv2.COLOR_YCrCb2RGB)


def film(rgb):
    """胶片感: 黑位微抬, 高光偏暖, 暗部偏青, 颜色收一点, 轻颗粒"""
    x = np.arange(256) / 255
    s = x + .035 * np.sin(2 * np.pi * (x - .5)) * 1.0
    lift = lambda lo, hi, g: (np.clip(lo + (hi - lo) * np.clip(s, 0, 1) ** g, 0, 1) * 255).astype(np.uint8)
    out = cv2.transform(rgb, np.float32([[.93, .05, .02], [.03, .93, .04], [.03, .07, .90]]))
    out = cv2.LUT(out, np.dstack([lift(.035, .985, .97), lift(.050, .970, 1.0), lift(.060, .915, 1.03)]))
    h, w = out.shape[:2]; rng = np.random.default_rng(7)
    g = cv2.resize(rng.normal(128, 9, (h // 2 + 1, w // 2 + 1)).clip(0, 255).astype(np.uint8), (w, h), interpolation=cv2.INTER_CUBIC)
    g3 = cv2.merge([g, g, g])
    return cv2.addWeighted(out, 1, g3, .45, -128 * .45)


NAMES = {'cream': '奶油', 'warm': '暖阳', 'rich': '浓郁', 'cine': '电影', 'natural': '自然', 'film': '胶片', 'camera': '相机直出'}


def render(img, ref, iso, ev, is_raw, look):
    """解好的 16 bit 图 → 成片。返回 (rgb, 自动曝光)"""
    if look == 'camera': return np.ascontiguousarray(ref) if is_raw else (to_srgb(img / 65535.) * 255 + .5).astype(np.uint8), 0.       # 相机自己的成片, 一点不改
    rgb, auto = develop(img, ref, ev, is_raw, look_lut(img, ref, ev, is_raw, look))
    rgb = clean(rgb, iso)
    return (film(rgb) if look == 'film' else rgb), auto


def main():
    ap = argparse.ArgumentParser(description='A7C II 批量自动修图')
    ap.add_argument('src'); ap.add_argument('dst')
    ap.add_argument('--look', choices=[*NAMES, 'both'], default='cream')
    ap.add_argument('--ev', type=float, default=0, help='整体再亮/暗几档, 如 0.3 或 -0.3')
    ap.add_argument('--redo', action='store_true', help='已修过的也重修')
    a = ap.parse_args()
    src, dst = Path(a.src).expanduser(), Path(a.dst).expanduser()
    ok = {'.arw', '.jpg', '.jpeg'}
    files = [src] if src.is_file() else sorted(p for p in src.iterdir() if p.suffix.lower() in ok and not p.name.startswith('.'))
    raws = {p.stem for p in files if p.suffix.lower() == '.arw'}
    files = [p for p in files if p.suffix.lower() == '.arw' or p.stem not in raws]   # 有 RAW 就只修 RAW
    looks = ['natural', 'film'] if a.look == 'both' else [a.look]
    bad = 0
    for n, p in enumerate(files, 1):
        outs = {k: dst / NAMES[k] / f'{p.stem}.jpg' for k in looks}
        if not a.redo and all(o.exists() for o in outs.values()): print(f'[{n}/{len(files)}] {p.name} 已修过, 跳过'); continue
        t = time.time()
        try:
            img, ref, iso, exif = load(p)
            for k, o in outs.items():
                rgb, ev = render(img, ref, iso, a.ev, p.suffix.lower() == '.arw', k)
                o.parent.mkdir(parents=True, exist_ok=True)
                Image.fromarray(rgb).save(o, quality=92, subsampling=0, exif=exif)
            print(f'[{n}/{len(files)}] {p.name}  ISO {iso}  自动曝光 {ev:+.2f}  {time.time() - t:.0f}s', flush=True)
        except Exception as e:
            bad += 1; print(f'[{n}/{len(files)}] {p.name} 失败: {e}', file=sys.stderr, flush=True)
    print(f'完成, 失败 {bad} 张, 结果在 {dst}')
    return 1 if bad else 0


if __name__ == '__main__': sys.exit(main())
