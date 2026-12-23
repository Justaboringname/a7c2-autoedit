"""滤镜: 在 OKLab 里定义, 烤成 33 点 3D LUT 再套到照片上。只改颜色和明暗, 不碰细节。
校色: LibRaw 只有一个日光矩阵, 灯光下橙红棕会偏黄。每张 ARW 都带着相机自己的成片, 拿它把色相校准。"""
import cv2, numpy as np

N = 33
M1 = np.array([[.4122214708, .5363325363, .0514459929], [.2119034982, .6806995451, .1073969566], [.0883024619, .2817188376, .6299787005]])
M2 = np.array([[.2104542553, .7936177850, -.0040720468], [1.9779984951, -2.4285922050, .4505937099], [.0259040371, .7827717662, -.8086757660]])
I1, I2 = np.linalg.inv(M1), np.linalg.inv(M2)
to_lin = lambda v: np.where(v <= .04045, v / 12.92, ((v + .055) / 1.055) ** 2.4)
to_srgb = lambda v: np.where(v <= .0031308, v * 12.92, 1.055 * np.maximum(v, 1e-9) ** (1 / 2.4) - .055)
wrap = lambda d: (d + np.pi) % (2 * np.pi) - np.pi
lab = lambda rgb: np.cbrt(to_lin(rgb) @ M1.T) @ M2.T
linear = lambda o: ((o @ I2.T) ** 3) @ I1.T
basis = lambda h: np.stack([np.ones_like(h)] + [f(k * h) for k in (1, 2, 3) for f in (np.cos, np.sin)], -1)

# hues: (色相角, 宽度, 转几度, 浓度倍数, 明度增减)
LOOKS = {
    'warm': dict(contrast=.15, mid=.030, lift=.012, vib=.34, sat=1.06, shadow=(.004, .005), high=(.007, .032), hues=[(140, 28, -14, .90, 0), (255, 38, -12, .90, 0), (48, 26, 0, 1.08, .012)]),
    'rich': dict(contrast=.22, mid=.0, vib=.50, sat=1.14, shadow=(.000, -.007), high=(.003, .014), hues=[(140, 30, -4, 1.06, -.012), (258, 35, 2, 1.12, -.02), (35, 25, -2, 1.05, -.008)]),
    'cine': dict(contrast=.23, mid=.004, lift=.028, vib=.16, sat=1.02, shadow=(-.026, -.024), high=(.012, .038), hues=[(140, 32, 14, .74, -.01), (258, 42, -22, .92, 0), (50, 25, -4, 1.12, .01)]),
    'cream': dict(contrast=.15, mid=.055, lift=.010, vib=.24, sat=.96, shadow=(.011, .004), high=(.012, .013), hues=[(140, 32, -8, .80, .02), (258, 42, -14, .80, .015), (38, 28, 3, 1.0, .02)]),
}


def fit(o):
    """超出 sRGB 的颜色, 朝同色相的中灰方向收: 亮橙会变深一点, 而不是褪成粉"""
    lo, hi = np.zeros(o.shape[:-1]), np.ones(o.shape[:-1]); mid = np.stack([np.clip(o[..., 0], .0, .55)] + [np.zeros_like(lo)] * 2, -1)
    at = lambda k: mid + (o - mid) * k[..., None]; ok = lambda k: ((v := linear(at(k))) > -1e-4).all(-1) & (v < 1.0001).all(-1)
    full = ok(hi)
    for _ in range(12): m = (lo + hi) / 2; g = ok(m); lo, hi = np.where(g, m, lo), np.where(g, hi, m)
    return at(np.where(full, 1, lo))


def hue_fix(ours, camera):
    """比较修好的图和相机成片, 学出每个色相该转多少。返回系数, 学不到就返回 None。两张都是同尺寸小图 uint8。"""
    B = lambda i: lab(cv2.GaussianBlur(i.astype(np.float32) / 255, (0, 0), 3)[6:-6:3, 6:-6:3].reshape(-1, 3))
    a, b = B(ours), B(camera); Ca, Cb = np.hypot(a[:, 1], a[:, 2]), np.hypot(b[:, 1], b[:, 2])
    m = (Ca > .035) & (Cb > .025) & (a[:, 0] > .25) & (a[:, 0] < .93) & (b[:, 0] > .2) & (b[:, 0] < .93)
    if m.sum() < 400 or np.median(Cb[m] / Ca[m]) < .4: return None                # 颜色太少, 或者相机设了黑白
    h = np.arctan2(a[m, 2], a[m, 1]); y = wrap(np.arctan2(b[m, 2], b[m, 1]) - h); q = np.abs(y) < np.radians(45); h, y = h[q], y[q]
    if len(h) < 400: return None
    bins = ((h + np.pi) / (2 * np.pi) * 36).astype(int) % 36; w = 1 / np.maximum(np.bincount(bins, minlength=36)[bins], 150)
    X = basis(h); c = np.zeros(7)
    for _ in range(12): ww = w / np.maximum(np.abs(y - X @ c), .02); ww /= ww.sum(); c = np.linalg.solve((X * ww[:, None]).T @ X + np.diag([.01] + [.02, .02, .04, .04, .08, .08]), (X * ww[:, None]).T @ y)
    return c


def bake(look=None, hue=None):
    """把校色和滤镜烤进一张 LUT, 形状 [b, g, r, 3]"""
    g = np.linspace(0, 1, N); B, G, R = np.meshgrid(g, g, g, indexing='ij'); o = lab(np.stack([R, G, B], -1))
    L, C, h = o[..., 0], np.hypot(o[..., 1], o[..., 2]), np.arctan2(o[..., 2], o[..., 1]); near = np.clip(C / .04, 0, 1)
    if hue is not None: h = h + np.clip(basis(h) @ hue, -.45, .45) * near
    p = LOOKS.get(look)
    if not p: return np.clip(to_srgb(np.clip(linear(fit(np.stack([L, C * np.cos(h), C * np.sin(h)], -1))), 0, 1)), 0, 1).astype(np.float32)
    x = np.clip(L, 0, 1); x = x + p['contrast'] * .5 * np.sin(2 * np.pi * (x - .5)) * np.sqrt(4 * x * (1 - x)); x = np.clip(x, 0, 1); x = x + p['mid'] * 4 * x * (1 - x); x = x + p.get('lift', 0) * (1 - x) ** 3
    k = p['sat'] * (1 + p['vib'] * np.exp(-(C / .13) ** 2)); d, dl = np.zeros_like(h), np.zeros_like(h); deg = np.degrees(h)
    for c, w, turn, ks, dlum in p['hues']: e = np.exp(-(((deg - c + 180) % 360 - 180) / w) ** 2) * near; d += e * turn; k *= 1 + e * (ks - 1); dl += e * dlum
    h = h + np.radians(d); ws = np.clip(1 - x / .55, 0, 1) ** 1.2 * np.clip(x / .12, 0, 1); wh = np.clip((x - .4) / .5, 0, 1) * ((q := np.clip((1 - x) / .16, 0, 1)) * q * (3 - 2 * q))
    o = np.stack([np.clip(x + dl * 4 * x * (1 - x), 0, 1), C * k * np.cos(h) + ws * p['shadow'][0] + wh * p['high'][0], C * k * np.sin(h) + ws * p['shadow'][1] + wh * p['high'][1]], -1)
    return np.clip(to_srgb(np.clip(linear(fit(o)), 0, 1)), 0, 1).astype(np.float32)


def apply(rgb, lut):
    """rgb: float32 0-1, [h, w, 3]。沿蓝色取两层, 层内用 remap 双线性插值。"""
    flat = lut.transpose(1, 0, 2, 3).reshape(N, N * N, 3); s = rgb * (N - 1); b0 = np.clip(np.floor(s[..., 2]), 0, N - 2)
    f = (s[..., 2] - b0)[..., None]; at = lambda b: cv2.remap(flat, (s[..., 0] + b * N).astype(np.float32), s[..., 1].astype(np.float32), cv2.INTER_LINEAR)
    return at(b0) * (1 - f) + at(b0 + 1) * f
