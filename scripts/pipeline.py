#!/usr/bin/env python3
"""A7C II 修图流程: 归档 → 修图 → 总览 → 导入"照片" → 清理。

每一步是一个子命令, 按顺序跑, 随时可以中断, 重跑会接着做:

  scan    [来源...]                      只看不动: 找卡, 数新照片
  archive [来源...]                      拷到 ~/Pictures/A7C2 RAW/拍摄日期/, 逐个校验 SHA-256
  edit    [名字...] [--look] [--ev]      修图加滤镜, 结果放临时目录; HIF 不修
  sheet                                  拼总览图和清晰度图, 给人检查
  date    名字... --set 日期 | --keep    相机没设时间的照片, 问过用户再定
  skip    名字... --why 原因             用户决定不要的照片, 不再处理
  import                                 导入"照片"相簿 A7C2: 条目是原片 (RAW), 修图效果作为编辑加在上面
  clean                                  确认"照片"里真的有了, 再把临时文件移到废纸篓
  status                                 汇总
  auto                                   插卡自动运行: 只处理卡上的新照片, 从归档一路做到清理, 结果发通知

来源可以是文件夹或单个文件, 不写就找存储卡 /Volumes/*/DCIM/ 下的所有文件夹。
格式分流: ARW 和单独的 JPG 要修; 单独的 HIF 是随手拍, 不修直接导入; 有同名 ARW 的 HIF/JPG 只归档。
账本在归档目录的 .ledger.json, 以原片的 SHA-256 为键; 文件名会重复, 不能当依据。
"""
import argparse, fcntl, glob, hashlib, json, os, plistlib, re, shutil, subprocess, sys, tempfile, time
from datetime import datetime
from pathlib import Path

ROOT = Path(os.environ.get('A7C2_ROOT', '~/Pictures')).expanduser()     # 测试时换到别处
ARCHIVE, WORK = ROOT / 'A7C2 RAW', ROOT / 'A7C2 修图临时'
CARDS = os.environ.get('A7C2_CARDS', '/Volumes/*/DCIM')
ALBUM = os.environ.get('A7C2_ALBUM', 'A7C2')
LEDGER, FAILED = ARCHIVE / '.ledger.json', ARCHIVE / '.failed.json'
APP = Path(__file__).resolve().parent.parent / 'A7C2 导入照片.app'
LOG = Path(os.environ.get('A7C2_LOG', '~/Library/Logs/a7c2-autoedit.log')).expanduser()
PHOTO, MODEL = {'.arw', '.jpg', '.jpeg', '.hif'}, 'ILCE-7CM2'
RELEASED = '2023:08:29'          # A7C II 发布日。比它还早的拍摄时间, 说明相机没设时间
LOOKS, DEFAULT = ('cream', 'warm', 'rich', 'cine', 'natural', 'film', 'camera'), 'cream'      # 用户 2026-12-23 选的奶油。HIF 不修, 记作 direct
MB = 1 << 20


class Stop(Exception):
    """需要停下来告诉用户的情况"""


# ---------- 账本 ----------

def load_ledger():
    if not LEDGER.exists():
        if LEDGER.with_name('.ledger.json.bak').exists() or any(ARCHIVE.glob('[0-9][0-9][0-9][0-9]-*')):
            raise Stop(f'账本不见了, 但归档里已经有照片。先把 {LEDGER.name}.bak 改名找回来, 否则会全部重修: {ARCHIVE}')
        return {}
    try: return json.loads(LEDGER.read_text('utf-8'))
    except ValueError as e: raise Stop(f'账本坏了, 先别继续: {LEDGER} ({e})。上一份在 {LEDGER.name}.bak')


def save_ledger(led):
    tmp = LEDGER.with_name('.ledger.json.tmp')
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(led, f, ensure_ascii=False, indent=1); f.flush(); os.fsync(f.fileno())
    if LEDGER.exists(): shutil.copyfile(LEDGER, LEDGER.with_name('.ledger.json.bak'))
    os.replace(tmp, LEDGER)


def stem(r): return Path(r['name']).stem
def hif(r): return r['name'].lower().endswith('.hif')
def live(r): return not r.get('skip')
def edits(r): return list(r.get('edits', {}).values())
def open_edits(r): return [e for e in edits(r) if not e.get('cleaned')]
def todo(r): return live(r) and (not r.get('edits') or bool(open_edits(r)) or 'redo' in r)   # 还没走完流程。redo = 修图失败, 记着要怎么重修
def when(r): return r.get('date_fix') or r['taken']
def clock_unset(r): return r['taken'] < RELEASED and not r.get('date_fix')


def pick(led, names):
    """名字 → 记录。先在没走完的里找, 找不到再翻旧账; 重名就让人用哈希前几位指明。"""
    out = []
    for n in names:
        def hit(k, r): return n.upper() in (r['name'].upper(), stem(r).upper()) or (len(n) >= 6 and k.startswith(n.lower()))
        found = [k for k, r in led.items() if hit(k, r)]
        found = [k for k in found if todo(led[k])] or [k for k in found if live(led[k])] or found
        if not found: raise Stop(f'账本里没有 {n}')
        if len(found) > 1:
            raise Stop(f'{n} 有 {len(found)} 张同名, 请改用哈希: ' + ', '.join(f"{k[:8]} ({led[k]['taken']})" for k in found))
        if found[0] not in out: out.append(found[0])
    return out


# ---------- 读文件 ----------

def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        fcntl.fcntl(f, fcntl.F_NOCACHE, 1)               # 从盘上读, 别读内存里的缓存
        while b := f.read(4 * MB): h.update(b)
    return h.hexdigest()


def quick(path):
    """大小 + 开头 1 MB 的哈希。只用来认出拷过的照片, 省得每次插卡都把整张卡读一遍。"""
    with open(path, 'rb') as f: return f'{path.stat().st_size}-{hashlib.sha256(f.read(MB)).hexdigest()[:24]}'


def arw_end(path):
    """ARW 里图像数据最后该到哪个字节。比文件还长, 说明没写完整。"""
    import struct
    end, seen = 0, set()
    with open(path, 'rb') as f:
        def vals(typ, cnt, raw):
            size = {3: 2, 4: 4}.get(typ, 0) * cnt
            if not size: return ()
            if size > 4: f.seek(struct.unpack('<I', raw)[0]); raw = f.read(size)
            return struct.unpack(f"<{cnt}{'H' if typ == 3 else 'I'}", raw[:size])
        f.seek(4); q = [struct.unpack('<I', f.read(4))[0]]
        while q:
            off = q.pop()
            if not off or off in seen: continue
            seen.add(off); f.seek(off); n = struct.unpack('<H', f.read(2))[0]
            ents = [struct.unpack('<HHI4s', f.read(12)) for _ in range(n)]; q.append(struct.unpack('<I', f.read(4))[0])
            d = {t: vals(ty, c, v) for t, ty, c, v in ents if t in (0x014a, 0x0111, 0x0117, 0x0144, 0x0145, 0x0201, 0x0202)}
            q += d.get(0x014a, ())
            for o, c in ((0x0111, 0x0117), (0x0144, 0x0145), (0x0201, 0x0202)):
                end = max([end] + [x + y for x, y in zip(d.get(o, ()), d.get(c, ()))])
    return end


def read_exif(path):
    if path.suffix.lower() == '.hif':                    # Pillow 打不开 HEIF, 用系统自带的 sips
        p = subprocess.run(['/usr/bin/sips', '-g', 'model', '-g', 'creation', '-g', 'pixelWidth', '-g', 'pixelHeight', str(path)], text=True, capture_output=True)
        d = {k: v for k, v in re.findall(r'^  (\w+): (.+)$', p.stdout, re.M) if v != '<nil>'}
        if not d.get('pixelWidth', '').isdigit(): raise Stop('打不开这个 HIF, 文件可能不完整')
        with open(path, 'rb') as f: tz = re.search(rb'([+-]\d\d:\d\d)\0', f.read(MB))
        return {'model': d.get('model'), 'tz': tz and tz[1].decode(), 'taken': d.get('creation', ''), 'iso': None, 'w': int(d['pixelWidth']), 'h': int(d['pixelHeight'])}
    from PIL import Image
    with open(path, 'rb') as f:
        if path.suffix.lower() == '.arw': e = Image.Exif(); e.load_from_fp(f)
        else: e = Image.open(f).getexif()
        s = e.get_ifd(0x8769)
        if path.suffix.lower() == '.arw' and e.get(0x0110) == MODEL and arw_end(path) > path.stat().st_size: raise Stop('文件不完整, 可能没写完就断电或拔卡了')
        return {'model': e.get(0x0110), 'tz': s.get(0x9011) or s.get(0x9010), 'taken': str(s.get(0x9003) or ''), 'iso': s.get(0x8827)}


def cards():
    """插着的存储卡, 返回 DCIM 文件夹。移动硬盘上的备份也可能有 DCIM, 那不算卡"""
    def removable(m):
        try: return plistlib.loads(subprocess.run(['/usr/sbin/diskutil', 'info', '-plist', str(m)], capture_output=True, timeout=30).stdout).get('RemovableMedia', True)
        except Exception: return True
    found = [Path(d) for d in sorted(glob.glob(CARDS)) if os.path.isdir(d)]
    return found if 'A7C2_CARDS' in os.environ else [d for d in found if removable(d.parent)]


def bookkeeping(p):
    """相机自己的管理文件, 不是用户拍的东西"""
    return p.parts[0] == 'AVF_INFO' or p.parts[:2] == ('PRIVATE', 'DATABASE') or 'THMBNL' in p.parts or p.parts[0] == 'PRIVATE' and p.suffix.lower() in ('.xml', '.bin', '.bdm', '.cpi', '.mpl')


def find_sources(args):
    """返回 (照片, 是不是存储卡, 卡上其他没处理的文件, 读不了的地方)"""
    card = not args; files, other, bad = [], [], []
    if card:
        dcims = cards()
        if not dcims: raise Stop('没找到存储卡 (/Volumes/*/DCIM)。插好卡再试, 或者直接给我照片所在的文件夹')
        for root in (d.parent for d in dcims):           # 整张卡都看一遍: 漏掉一个读不了的文件夹, 就可能让人把没拷的照片格式化掉
            for d, subs, names in os.walk(root, onerror=lambda e: bad.append((Path(e.filename), e))):
                subs[:] = sorted(x for x in subs if not x.startswith('.'))
                for p in (Path(d) / n for n in sorted(names) if not n.startswith('.')):
                    rel = p.relative_to(root)
                    if rel.parts[0] == 'DCIM' and p.suffix.lower() in PHOTO: files.append(p)
                    elif not bookkeeping(rel): other.append(p)
    for d in map(lambda x: Path(x).expanduser(), args):
        if not d.exists(): raise Stop(f'不存在: {d}')
        files += [p for p in ([d] if d.is_file() else sorted(d.iterdir())) if p.is_file() and not p.name.startswith('.') and p.suffix.lower() in PHOTO]
    return files, card, other, bad


# ---------- 各步骤 ----------

def survey(led, files):
    """分出新照片"""
    for r in led.values():                               # 早先记的账没有指纹, 从归档补
        if not r.get('q') and (ARCHIVE / r['archive']).exists(): r['q'] = quick(ARCHIVE / r['archive'])
    seen = {r['q']: h for h, r in led.items() if r.get('q')}
    new, known, foreign, bad = [], [], [], []
    for p in files:
        try:
            if h := seen.get(quick(p)): known.append((p, h)); continue
            x = read_exif(p)
            (foreign if x['model'] != MODEL else new).append((p, x))
        except Exception as e: bad.append((p, e))
    return new, known, foreign, bad


def cmd_scan(led, a):
    files, card, other, unread = find_sources(a.src)
    new, known, foreign, bad = survey(led, files); bad += unread
    print(f"{'存储卡' if card else '来源'}: 新照片 {len(new)} 张, 拷过的 {len(known)} 张, 不是这台相机的 {len(foreign)} 张")
    if new: print(f'  {new[0][0].name} … {new[-1][0].name}, 共 {sum(p.stat().st_size for p, _ in new) / 1e9:.2f} GB')
    early = [p.name for p, x in new if x['taken'] and x['taken'] < RELEASED]
    if early: print('  相机没设时间:', ' '.join(early))
    if other: print(f'  另有 {len(other)} 个视频等文件不处理')
    for p, e in bad: print(f'  读不了 {p.name}: {e}')
    return 1 if bad else 0


def copy_verified(src, day, h=None):
    """拷贝时算哈希, 落盘后重读一遍再比。绝不覆盖已有文件。返回 (哈希, 归档路径)"""
    d = ARCHIVE / day; d.mkdir(parents=True, exist_ok=True)
    tmp = d / f'.{src.name}.part'; hs = hashlib.sha256(); st = src.stat()
    try:
        with open(src, 'rb') as i, open(tmp, 'wb') as o:
            fcntl.fcntl(i, fcntl.F_NOCACHE, 1); fcntl.fcntl(o, fcntl.F_NOCACHE, 1)
            while b := i.read(4 * MB): hs.update(b); o.write(b)
            o.flush(); fcntl.fcntl(o, fcntl.F_FULLFSYNC)
        got = hs.hexdigest()
        if h and got != h: raise Stop(f'{src.name} 两次读出来不一样, 卡或读卡器可能有问题')
        if sha(tmp) != got: raise Stop(f'{src.name} 拷贝后校验不一致')
        os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))
        dst = d / src.name
        if dst.exists():
            if sha(dst) == got: tmp.unlink(); return got, dst            # 上次拷完还没记账就断了
            dst = d / f'{src.stem}_{got[:8]}{src.suffix}'
            if dst.exists():
                if sha(dst) == got: tmp.unlink(); return got, dst
                raise Stop(f'归档里已有同名但内容不同的文件: {dst}')
        os.rename(tmp, dst)
        return got, dst
    finally:
        if tmp.exists(): tmp.unlink()                    # 只是没拷完的半成品


def cmd_archive(led, a):
    files, card, other, unread = find_sources(a.src)
    if not files and not other and not unread: print('存储卡里没有照片' if card else '这里没有 ARW、JPG 或 HIF'); return 0
    new, known, foreign, bad = survey(led, files); bad += unread
    need = sum(p.stat().st_size for p, _ in new)
    free = shutil.disk_usage(ARCHIVE).free
    if need * 1.6 + 5e9 > free: raise Stop(f'磁盘空间不够: 要拷 {need / 1e9:.1f} GB, 只剩 {free / 1e9:.1f} GB')
    raws = {(p.parent, p.stem) for p in files if p.suffix.lower() == '.arw'}
    batch, done, again = datetime.now().strftime('%Y-%m-%d %H:%M:%S'), 0, 0
    for p, h in known:                                   # 拷过的: 归档那份重算一遍哈希, 坏了或丢了就从来源补, 不重修
        r = led[h]
        if live(r) and p.suffix.lower() != '.arw' and (p.parent, p.stem) in raws:
            if any(e.get('photos_id') for e in edits(r)): print(f"⚠️ {r['name']} 以前单独导入过, 它的 RAW 修好后相簿里会有两张")
            else: r['skip'] = '有同名 RAW, 只归档'; save_ledger(led)
        try:
            old = ARCHIVE / led[h]['archive']
            if old.exists() and sha(old) == h: continue
            _, dst = copy_verified(p, led[h]['taken'][:10].replace(':', '-'), h)
            led[h]['archive'] = str(dst.relative_to(ARCHIVE)); save_ledger(led); again += 1
        except (OSError, Stop) as e: bad.append((p, e))
    for n, (p, x) in enumerate(new, 1):
        try:
            taken = x['taken'] if re.fullmatch(r'\d{4}(:\d\d){2} \d\d(:\d\d){2}', x['taken']) else datetime.fromtimestamp(p.stat().st_mtime).strftime('%Y:%m:%d %H:%M:%S')
            h, dst = copy_verified(p, taken[:10].replace(':', '-'))
            if h in led: continue                        # 同一张在来源里放了两份
            led[h] = {'name': p.name, 'size': p.stat().st_size, 'q': quick(dst), 'taken': taken, 'tz': x['tz'], 'iso': x['iso'],
                      'archive': str(dst.relative_to(ARCHIVE)), 'batch': batch, 'edits': {}}
            if p.suffix.lower() != '.arw' and (p.parent, p.stem) in raws: led[h]['skip'] = '有同名 RAW, 只归档'
            save_ledger(led); done += 1
            print(f'[{n}/{len(new)}] {p.name} → {dst.relative_to(ARCHIVE)}  {h[:8]}', flush=True)
        except (OSError, Stop) as e: bad.append((p, e))
    print(f'归档: 新 {done} 张, 拷过的跳过 {len(known)} 张' + (f' (补拷 {again} 张)' if again else '') + (f', 不是这台相机拍的 {len(foreign)} 张' if foreign else ''))
    for p, e in bad: print(f'失败 {p.name}: {e}', file=sys.stderr)
    if bad: FAILED.write_text(json.dumps([f'{p}: {e}' for p, e in bad], ensure_ascii=False), 'utf-8')
    else: FAILED.unlink(missing_ok=True)
    if card and not bad:
        left = [p for p, _ in foreign] + other
        if left: print(f'⚠️ 卡上还有 {len(left)} 个文件没归档 (视频等), 格式化前先自己拷走: ' + ' '.join(p.name for p in left[:8]))
        else: print('卡上的照片全部归档并校验通过, 可以自己在相机里格式化')
    return 1 if bad else 0


def best_tile(gray, t=384):
    """返回 (清晰度, x, y): 最锐一块的左上角, 和整张的清晰度 (没有可判断的细节时是 None)。
    比的是细节和粗轮廓的比例, 不受反差和噪点影响。18 张真照片在 0.64 以上, 人为失焦 5 像素的都在 0.53 以下。
    只认得整张都糊; 手抖和焦点落错地方认不出来, 要看图。"""
    import cv2, numpy as np
    g = cv2.resize(gray, None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA).astype(np.float32)
    b = [cv2.GaussianBlur(g, (0, 0), s) for s in (1, 2, 4)]
    m, c = (cv2.blur((b[i] - b[i + 1]) ** 2, (t // 2, t // 2))[t // 4:-t // 4:48, t // 4:-t // 4:48] for i in (0, 1))
    ok = c > 12; q = np.where(ok, np.sqrt(m / np.maximum(c, 1e-6)), 0) if ok.any() else m
    y, x = np.unravel_index(q.argmax(), q.shape)
    return round(float(np.percentile(q[ok], 95)), 2) if ok.sum() > 4 else None, int(x) * 96, int(y) * 96


def develop_one(h, r, look, ev):
    import cv2, numpy as np
    from PIL import Image, ImageCms
    import autoedit as ae
    src = ARCHIVE / r['archive']; raw = src.suffix.lower() == '.arw'
    img, ref, iso, _ = ae.load(src)
    if r['iso'] and iso != r['iso']: raise Stop('ISO 没读到, 降噪不会生效')
    before = ref if ref is not None else cv2.cvtColor(cv2.imread(str(src)), cv2.COLOR_BGR2RGB) if not raw else None
    pic, auto = ae.render(img, ref, iso, ev, raw, look); del img
    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile('sRGB')).tobytes()
    small = lambda a, H=900: cv2.resize(a, (max(1, round(a.shape[1] * H / a.shape[0])), H), interpolation=cv2.INTER_AREA)
    old = next(iter(edits(r)), {})                       # 每张只有一份成片, 换滤镜就是换掉它
    out = WORK / '成片' / f'{stem(r)}_{h[:8]}.heic'; out.parent.mkdir(parents=True, exist_ok=True)
    tif, tmp = out.with_suffix('.tiff'), out.with_suffix('.tmp.heic')         # 无损中转, 全程不经过 JPEG
    Image.fromarray(pic).save(tif, icc_profile=srgb)
    c = subprocess.run(['/usr/bin/sips', '-s', 'format', 'heic', '-s', 'formatOptions', '92', str(tif), '--out', str(tmp)], capture_output=True, text=True); tif.unlink()
    if c.returncode or not tmp.exists(): raise Stop('存 HEIC 失败: ' + c.stderr.strip())
    os.replace(tmp, out)
    gray = cv2.cvtColor(pic, cv2.COLOR_RGB2GRAY); score, x, y = best_tile(gray)
    prev = WORK / '检查'; prev.mkdir(exist_ok=True)
    pair = [small(before)] * (before is not None) + [small(pic)]
    Image.fromarray(np.hstack(pair)).save(prev / f'{out.stem}_对照.jpg', quality=90)
    Image.fromarray(pic[y:y + 384, x:x + 384]).save(prev / f'{out.stem}_细节.jpg', quality=92)
    r['edits'] = {look: {'file': str(out.relative_to(WORK)), 'photos_id': old.get('photos_id'), 'ev': ev, 'auto': round(auto, 2), 'w': pic.shape[1], 'h': pic.shape[0],
                        'mean': round(float(gray.mean()), 1), 'white': round(float((gray > 250).mean() * 100), 1), 'black': round(float((gray < 5).mean() * 100), 1), 'sharp': score}}
    return iso, auto


def cmd_edit(led, a):
    evs, base = {}, None
    for e in a.ev or []:
        n, _, v = e.rpartition('=')
        if n: evs[pick(led, [n])[0]] = float(v)
        else: base = float(v)
    named = list(dict.fromkeys(pick(led, a.names) + list(evs)))
    keys = named or [k for k, r in led.items() if todo(r)]
    bad = n = direct = 0
    for i, h in enumerate(keys, 1):
        r, t = led[h], time.time(); redo = r.get('redo') or {}; done = r['edits']
        if not live(r): print(f"{r['name']} 不修: {r['skip']}"); continue
        if hif(r) and (h in evs or base is not None and named): raise Stop(f"{r['name']} 是 HIF, 不修, 不能调曝光")
        # 没指定滤镜: 修过的沿用原来那款, 没修过的用默认款
        look = 'direct' if hif(r) else a.look or redo.get('look') or next(iter(done), DEFAULT)
        force = a.new or not hif(r) and (a.redo or h in evs or (base is not None and (named or any(not e.get('done') for e in done.values()))))
        if not (force or look not in done or redo): continue
        if a.new:                                        # 当成没导入过: 用户在"照片"里删了又想要, 或者旧版存的是 JPEG
            for e in done.values(): e.pop('photos_id', None)
        ev = evs.get(h, base if base is not None else redo.get('ev', next((e.get('ev', 0) for e in done.values()), 0)))
        try:
            if hif(r): r['edits']['direct'] = {'file': None, 'ev': 0}; direct += 1
            else:
                n += 1; was = next((e.get('sha') or e.get('was') for e in done.values()), None)
                iso, auto = develop_one(h, r, look, ev); e = r['edits'][look]; e['was'] = was        # 上次放进"照片"的那份, 用来认出用户手动改过没有
                print(f"[{i}/{len(keys)}] {r['name']}  ISO {iso}  自动 {auto:+.2f}" + (f'  手动 {ev:+.2f}' if ev else '') +
                      f"  亮度 {e['mean']}  过曝 {e['white']}%  死黑 {e['black']}%  清晰 {e['sharp']}  {time.time() - t:.0f}s", flush=True)
            r.pop('redo', None)
        except Exception as e:
            bad += 1; r['redo'] = {'look': look, 'ev': ev, 'error': str(e)}
            print(f"{r['name']} 失败: {e}", file=sys.stderr, flush=True)
        save_ledger(led)
    print(f'修图: {max(0, n - bad)} 张成功, {bad} 张失败' if n or bad else '没有要修的照片')
    if direct: print(f'HIF: {direct} 张不修, 等着直接导入')
    return 1 if bad else 0


def cmd_sheet(led, a):
    from PIL import Image, ImageDraw, ImageFont
    def font(s):
        for f in ('/System/Library/Fonts/PingFang.ttc', '/System/Library/Fonts/STHeiti Medium.ttc', '/System/Library/Fonts/Hiragino Sans GB.ttc'):
            try: return ImageFont.truetype(f, s)
            except OSError: pass
        return ImageFont.load_default(s)
    items = [(r, e) for r in led.values() if live(r) and not hif(r) for e in open_edits(r) if e.get('file') and (WORK / e['file']).exists()]
    if not items: print('没有待检查的照片'); return 0
    f = font(20)
    def page(kind, cells, cols, name):
        rows = [cells[i:i + cols] for i in range(0, len(cells), cols)]; W = 1840; y = 0; im = Image.new('RGB', (W, sum(max(c.height for c, _ in w) + 34 for w in rows)), (30, 30, 30)); d = ImageDraw.Draw(im)
        for w in rows:
            x = 0
            for c, t in w:
                d.text((x + 6, y + 5), t, (255, 220, 60), f); im.paste(c, (x, y + 32)); x += W // cols
            y += max(c.height for c, _ in w) + 34
        p = WORK / '检查' / name; im.save(p, quality=90); print(p)
    per = 12
    for i in range(0, len(items), per):
        part = items[i:i + per]; k = f'_{i // per + 1}' if len(items) > per else ''
        A, B = [], []
        for r, e in part:
            s = Path(e['file']).stem
            c = Image.open(WORK / '检查' / f'{s}_对照.jpg'); c.thumbnail((910, 420)); A.append((c, f"{stem(r)}  ISO {r['iso']}  {'手动 %+.2f' % e['ev'] if e['ev'] else ''}  左原图 右修后"))
            c = Image.open(WORK / '检查' / f'{s}_细节.jpg'); B.append((c, f"{stem(r)}  ISO {r['iso']}  清晰 {e['sharp']}"))
        page('A', A, 2, f'总览{k}.jpg'); page('B', B, 4, f'清晰度{k}.jpg')
    return 0


def cmd_date(led, a):
    keys = pick(led, a.names)
    if not a.keep:
        t = a.set.replace('-', ':')
        if not re.fullmatch(r'\d{4}:\d\d:\d\d( \d\d:\d\d:\d\d)?', t): raise Stop('日期写成 2026-12-23 或 "2026-12-23 12:19:00"')
        P = lambda s: datetime.strptime(s, '%Y:%m:%d %H:%M:%S')
        try: P(t if ' ' in t else t + ' 00:00:00')
        except ValueError: raise Stop(f'没有这个日期: {a.set}')
        first = min(led[k]['taken'] for k in keys)
        # 只给日期: 时分秒不动。给了时分秒: 当作最早一张的时间, 其余保持间隔
        delta = P(t if ' ' in t else t + first[10:]) - P(first)
    for k in keys:
        r = led[k]; r['date_fix'] = r['taken'] if a.keep else (P(r['taken']) + delta).strftime('%Y:%m:%d %H:%M:%S')
        for e in edits(r): e.pop('done', None); e.pop('cleaned', None)       # 已经导入的, 重跑 import 会把"照片"里的时间改过来
        save_ledger(led); print(f"{r['name']}  {r['taken']} → {r['date_fix']}")
    return 0


def cmd_skip(led, a):
    keys = pick(led, a.names)
    if a.undo:
        for k in keys: led[k].pop('skip', None); led[k].pop('redo', None); print(led[k]['name'], '恢复处理')
        save_ledger(led); return 0
    for k in keys:                                       # 先全部查完再改, 免得改了一半停下
        for e in edits(led[k]):
            if e.get('photos_id') and not photos([{'cmd': 'check', 'id': e['photos_id']}])[0].get('error'):
                raise Stop(led[k]['name'] + ' 还在"照片"里, 要先由用户自己在"照片"里删')
    for k in keys: led[k]['skip'] = a.why or '用户不要'; print(led[k]['name'], '不再处理:', led[k]['skip'])
    save_ledger(led); return 0


# ---------- "照片" App ----------

def photos(jobs, limit=900):
    """把活交给 "A7C2 导入照片.app" (scripts/photos.swift)。用 open 启动, 权限就算在它自己头上, 谁来调都一样。"""
    with tempfile.TemporaryDirectory() as d:
        i, o = Path(d) / 'in.json', Path(d) / 'out.json'
        i.write_text(json.dumps([{'album': ALBUM, **j} for j in jobs], ensure_ascii=False), 'utf-8')
        try: subprocess.run(['/usr/bin/open', '-n', '-W', '-g', '-j', str(APP), '--args', str(i), str(o)], capture_output=True, timeout=limit)
        except subprocess.TimeoutExpired: pass
        if not o.exists(): raise Stop('"照片"没有反应。多半有弹窗在等人点, 看一眼屏幕再重跑, 不会重复导入')
        out = json.loads(o.read_text('utf-8'))
    if any(r.get('error') == '没有权限' for r in out): raise Stop('没有"照片"权限: 系统设置 → 隐私与安全性 → 照片, 给"A7C2 导入照片"完全访问权限')
    return out


def shot_at(r):
    """拍摄时刻, 换算成这台电脑所在时区"""
    if 'tz' not in r: r['tz'] = read_exif(ARCHIVE / r['archive'])['tz']
    t = datetime.strptime(when(r), '%Y:%m:%d %H:%M:%S')
    return datetime.strptime(f"{when(r)} {r['tz']}", '%Y:%m:%d %H:%M:%S %z').astimezone().replace(tzinfo=None) if re.fullmatch(r'[+-]\d\d:\d\d', r['tz'] or '') else t


def cmd_import(led, a):
    """每张: 归档里的原片 + 修图效果 + 拍摄时间, 一次提交。已经导入过的原地更新, 不会多出一张。"""
    wait = [r['name'] for r in led.values() if todo(r) and clock_unset(r)]
    items = [(h, r, e) for h, r in led.items() if live(r) and not clock_unset(r) and 'redo' not in r for e in open_edits(r) if not e.get('done')]
    touched = []
    for h, r, e in items:
        src, pic = ARCHIVE / r['archive'], WORK / e['file'] if e['file'] else None
        if sha(src) != h: raise Stop(f"归档的原片和账本对不上: {r['archive']}")
        if pic and not pic.exists():
            if not e.get('sha'): raise Stop(f'临时文件不见了: {pic}。用 edit --redo 重修这张')
            pic = None                                   # 效果早就放进去了, 这次只改时间
        job = {'cmd': 'put', 'name': f"{stem(r)}_{h[:8]}{Path(r['name']).suffix.upper()}", 'original': str(src), 'date': shot_at(r).timestamp()}
        if pic: job['rendered'] = str(pic)
        if e.get('photos_id'): job['id'] = e['photos_id']
        if pic and e.get('photos_id') and e.get('was') and not a.overwrite:
            now = photos([{'cmd': 'check', 'id': e['photos_id']}])[0].get('rendered')
            if now and now not in (e['was'], sha(pic)): touched.append(r['name']); continue
        out = photos([job])[0]
        if out.get('error'): raise Stop(f"{r['name']}: {out['error']}" + (' (用户删掉的话: 不要了用 skip, 还想要用 edit 名字 --new)' if e.get('photos_id') else ''))
        e['photos_id'], e['done'] = out['id'], True
        if pic: e['sha'] = sha(pic)
        save_ledger(led); print(f"{out['how']} {job['name']}  拍摄于 {shot_at(r)}", flush=True)
    print(f'导入: {len(items) - len(touched)} 张' if items else '没有要导入的照片')
    if touched: raise Stop('这些照片在"照片"里被手动改过, 没有覆盖。用户同意盖掉再用 import --overwrite: ' + ' '.join(touched))
    if wait: print('没导入, 等用户定日期 (拍的时候相机没设时间, 用 date --set 或 --keep): ' + ' '.join(wait))
    return 3 if wait else 0


def in_photos(items):
    """逐张读出"照片"自己存的那份, 原片和修图效果都要一字节不差。返回有问题的。"""
    bad = []
    for (h, r, e), got in zip(items, photos([{'cmd': 'check', 'id': e['photos_id']} for _, _, e in items])):
        if got.get('error'): bad.append(f"{r['name']}: {got['error']}。用户自己删的话, 用 skip 记下来")
        elif got.get('original') != h or got.get('rendered') != e.get('sha'): bad.append(f"{r['name']}: 照片里的和修好的不一致")
    return bad


def tidy(led):
    """都处理完了: 总览图留档, 检查用的小图移到废纸篓, 删掉空文件夹"""
    prev = WORK / '检查'
    if prev.exists() and not any(open_edits(r) for r in led.values() if live(r)):
        keep = ARCHIVE / '总览'; keep.mkdir(exist_ok=True); t = datetime.now().strftime('%Y-%m-%d %H%M%S')
        for p in sorted(prev.glob('总览*.jpg')): os.rename(p, keep / f'{t}{p.stem[2:]}.jpg')       # 总览图留着, 以后好回看
        subprocess.run(['/usr/bin/trash', '-s', str(prev)], check=True)
    for d in (WORK / '成片', WORK):
        try: (d / '.DS_Store').unlink(missing_ok=True); d.rmdir()        # 只删空文件夹
        except OSError: pass


def cmd_clean(led, a):
    if FAILED.exists() and not a.despite: raise Stop('上次归档有失败的, 不清理:\n  ' + '\n  '.join(json.loads(FAILED.read_text('utf-8'))))
    left = [r['name'] for r in led.values() if todo(r) and not clock_unset(r) and ('redo' in r or not r['edits'] or any(not e.get('done') for e in open_edits(r)))]
    if left: raise Stop('还有没修好或没导入的, 不清理: ' + ' '.join(left))
    items = [(h, r, e) for h, r in led.items() if live(r) for e in open_edits(r) if e.get('done')]
    drop = [f for r in led.values() if not live(r) for e in edits(r) if e.get('file') and (f := WORK / e['file']).exists()]
    if drop and a.skipped: subprocess.run(['/usr/bin/trash', '-s', *map(str, drop)], check=True); print(f'不要的 {len(drop)} 张临时文件已移到废纸篓')
    elif drop: print(f'另有 {len(drop)} 张用户不要的临时文件没动, 用户同意后加 --skipped 移到废纸篓')
    if not items: print('没有要清理的'); tidy(led); return 0
    if bad := in_photos(items): raise Stop('"照片"里核对不上, 不清理:\n  ' + '\n  '.join(bad))
    for h, r, e in items:
        f = (WORK / e['file']).resolve() if e['file'] else None
        if f and WORK.resolve() not in f.parents: raise Stop(f'路径不在临时目录里, 不动: {f}')
        if f and f.exists():
            if sha(f) != e['sha']: raise Stop(f'临时文件导入后又变过, 不动: {f}')
            subprocess.run(['/usr/bin/trash', '-s', str(f)], check=True)
            if f.exists(): raise Stop(f'没能移到废纸篓: {f}')
        e['cleaned'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S'); save_ledger(led)
    tidy(led)
    print(f'清理: {len(items)} 张在"照片"里核对无误, 临时文件已移到废纸篓')
    return 0


def cmd_status(led, a):
    if not led: print('账本是空的'); return 0
    b = max(r['batch'] for r in led.values()); now = {k: r for k, r in led.items() if r['batch'] == b or todo(r)}
    done = [r for r in now.values() if live(r) and any(e.get('photos_id') for e in edits(r))]
    err = [f"{r['name']} ({r['redo']['error']})" for r in now.values() if live(r) and 'redo' in r]
    ev = [f"{stem(r)} {e['ev']:+.1f}" for r in now.values() for e in edits(r) if e.get('ev')]
    print(f"最近一批 {b}: 共 {len(now)} 张, 已导入 {len(done)} 张, 失败 {len(err)} 张, 不修 {sum(not live(r) for r in now.values())} 张")
    if err: print('失败:', ' '.join(err))
    if ev: print('单独调过:', ', '.join(ev))
    wait = [r['name'] for r in now.values() if todo(r) and clock_unset(r)]
    if wait: print('等用户决定日期:', ' '.join(wait))
    if a.verify:
        lost = [r['name'] for h, r in led.items() if not (ARCHIVE / r['archive']).exists() or sha(ARCHIVE / r['archive']) != h]
        print('归档校验:', '全部一致' if not lost else '有问题 ' + ' '.join(lost), f'({len(led)} 张)')
        ids = set(photos([{'cmd': 'list'}])[0]['ids']); now = [(r['name'], e) for r in led.values() if live(r) for e in edits(r) if e.get('photos_id')]
        gone = [n for n, e in now if e['photos_id'] not in ids]; dup = len(now) - len({e['photos_id'] for _, e in now})
        print(f'相簿 {ALBUM}: {len(ids)} 张, 账本记了 {len(now)} 张, 重复 {dup} 张' + (', 不在相簿里 (用户删了?): ' + ' '.join(gone) if gone else ''))
        return 1 if lost else 0
    return 0


def hints(e):
    """自动运行时没人看图, 只能按数字提醒"""
    return [t for t, bad in (('偏暗', e.get('mean', 99) < 50), ('偏亮', e.get('mean', 99) > 180 or e.get('white', 0) > 20), ('整张可能糊了', (e.get('sharp') or 9) < .55)) if bad]


def notify(text):
    print('通知:', text, flush=True)
    if not os.environ.get('A7C2_QUIET'):
        subprocess.run(['osascript', '-e', 'on run argv', '-e', 'display notification (item 1 of argv) with title "A7C2 自动修图"', '-e', 'end run', text], capture_output=True, timeout=30)


def eject(paths):
    """推出这些照片所在的存储卡。返回推不出来的"""
    left = []
    for m in {Path(*p.parts[:p.parts.index('DCIM')]) for p in paths}:
        for i in range(4):                               # 刚读完时系统可能还占着, 等一下再试
            if not os.path.ismount(m): break
            subprocess.run(['/usr/sbin/diskutil', 'eject', str(m)], capture_output=True, timeout=60)
            if os.path.ismount(m): time.sleep(2)
        if os.path.ismount(m): left.append(m.name)
    return left


def cmd_auto(led, a):
    NS = argparse.Namespace
    if not cards(): return 0                             # 挂的是别的盘
    subprocess.Popen(['/usr/bin/caffeinate', '-i', '-w', str(os.getpid())])      # 修到一半别睡
    print(f'\n===== {datetime.now():%Y-%m-%d %H:%M:%S} =====', flush=True)
    try:
        before = set(led)
        files, _, other, unread = find_sources([]); new, known, foreign, bad = survey(led, files); bad += unread
        left = f'卡上另有 {len(other)} 个文件没拷 (视频等), 别急着格式化' if other else ''
        if not (new or known or bad):
            if other and not foreign: notify('没有照片; ' + left)                  # 别的相机的卡就不出声
            else: print('卡上没有这台相机的照片')
            return 0
        if not new and not bad and not any(todo(r) and not clock_unset(r) for r in led.values()):
            print('没有新照片') if getattr(a, 'waited', False) else notify('没有新照片' + (f'; {left}' if left else ''))
            return 0
        if new: notify(f'发现 {len(new)} 张新照片, 开始拷贝')
        rc = cmd_archive(led, NS(src=[]))
        got = [h for h in led if h not in before]
        if got:                                          # 后面都从归档里读, 用不着卡了。还有东西没拷走就不弹
            stay = '有照片没拷成功, 卡先别拔' if rc else f'卡上还有 {len(other) + len(foreign)} 个别的文件没拷 (视频等), 没有弹出' if other or foreign else ''
            if not stay: stay = '卡弹不出来, 有程序在用, 请手动推出' if eject([p for p, _ in new + known]) else '卡已弹出, 可以拔了'
            notify(f'{len(got)} 张已拷到电脑并校验, 正在修图。{stay}')
        rc |= cmd_edit(led, NS(names=[], look=None, ev=None, redo=False, new=False))
        cmd_sheet(led, None)
        look = [f"{stem(r)} {'、'.join(t)}" for r in led.values() if live(r) for e in open_edits(r) if (t := hints(e))]
        old = [id(e) for r in led.values() for e in edits(r) if e.get('done') or e.get('cleaned')]
        wait = cmd_import(led, NS(overwrite=False)); n = sum(bool(e.get('done')) and id(e) not in old for r in led.values() for e in edits(r))
        if rc: raise Stop('有照片没处理成功, 临时文件先不清理, 详见日志')
        cmd_clean(led, NS(despite=False, skipped=False))
        notify(f'{n} 张已导入相簿 {ALBUM}' + ('; 看一眼: ' + ', '.join(look[:4]) if look else '') + ('; 有几张相机没设时间, 去问 Claude' if wait else '') + (f'; {left}' if left else ''))
        return 0
    except Exception as e:
        if not isinstance(e, Stop): import traceback; traceback.print_exc()
        notify(f'停下了: {e}'[:200]); return 2


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    for c in ('scan', 'archive'): sub.add_parser(c).add_argument('src', nargs='*')
    p = sub.add_parser('edit'); p.add_argument('names', nargs='*'); p.add_argument('--look', choices=LOOKS, help=f'不写: 新照片用 {DEFAULT}, 修过的沿用原来那款')
    p.add_argument('--ev', action='append', help='DSC00004=0.3 只重修这张; 单写 0.3 用于全部'); p.add_argument('--redo', action='store_true'); p.add_argument('--new', action='store_true', help='用户在"照片"里删掉了又想要: 当新照片重新导入')
    sub.add_parser('sheet')
    p = sub.add_parser('date'); p.add_argument('names', nargs='+'); g = p.add_mutually_exclusive_group(required=True); g.add_argument('--set'); g.add_argument('--keep', action='store_true')
    p = sub.add_parser('skip'); p.add_argument('names', nargs='+'); p.add_argument('--why'); p.add_argument('--undo', action='store_true', help='撤销 skip, 或放弃失败的重修')
    sub.add_parser('auto'); sub.add_parser('import').add_argument('--overwrite', action='store_true', help='盖掉用户在"照片"里手动做的修改')
    sub.add_parser('clean').add_argument('--despite', action='store_true', help='用户知道归档有失败的, 仍然清理')
    sub.choices['clean'].add_argument('--skipped', action='store_true', help='连用户不要的那些临时文件一起移到废纸篓')
    sub.add_parser('status').add_argument('--verify', action='store_true', help='重算归档哈希, 并核对相簿数量')
    a = ap.parse_args()
    try:
        ARCHIVE.mkdir(parents=True, exist_ok=True)
        if a.cmd == 'auto' and not sys.stdout.isatty() and not os.environ.get('A7C2_QUIET'):
            LOG.parent.mkdir(exist_ok=True)
            if LOG.exists() and LOG.stat().st_size > 5 * MB: os.replace(LOG, LOG.with_suffix('.old.log'))
            f = open(LOG, 'a', buffering=1, encoding='utf-8'); os.dup2(f.fileno(), 1); os.dup2(f.fileno(), 2)
        with open(ARCHIVE / '.lock', 'w') as lock:
            try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                if a.cmd != 'auto': raise Stop('另一个修图流程正在跑')
                a.waited = True; fcntl.flock(lock, fcntl.LOCK_EX)                 # 等它跑完再看还有没有新的
            return globals()['cmd_' + a.cmd](load_ledger(), a)
    except Stop as e: print(f'停下: {e}', file=sys.stderr); return 2


if __name__ == '__main__': sys.exit(main())
