"""用假的"照片"和假的废纸篓跑全流程。不碰真图库, 不碰真卡。"""
import os, re, sys, shutil, json, hashlib, argparse, subprocess, io, contextlib
from pathlib import Path
if len(sys.argv) < 2: sys.exit('用法: test_flow.py <临时目录> [放着样片的文件夹]')
T = Path(sys.argv[1])
if T.exists() and any(T.iterdir()) and not (T/'.a7c2-test').exists(): sys.exit(f'{T} 里有别的东西, 不敢清空。换一个空目录')
shutil.rmtree(T, ignore_errors=True); (T/'root').mkdir(parents=True); (T/'.a7c2-test').touch()
SRC = Path(sys.argv[2]).expanduser() if len(sys.argv) > 2 else Path.home()/'Pictures/A7C2 RAW'      # 素材: 真照片, 只读
JPGS = sorted(p for p in SRC.rglob('*') if p.suffix.lower() == '.jpg' and '总览' not in p.parts)[:3]; ARW = min(p for p in SRC.rglob('*') if p.suffix.lower() == '.arw'); DATE = rb'20\d\d:\d\d:\d\d \d\d:\d\d:\d\d'
HIF = T/'x.HIF'; subprocess.run(['sips', '-s', 'format', 'heic', str(JPGS[0]), '--out', str(HIF)], capture_output=True)
os.environ.update(A7C2_ROOT=str(T/'root'), A7C2_CARDS=str(T/'vol/*/DCIM'), A7C2_QUIET='1')
import pipeline as p
CARD = T/'vol/CARD/DCIM'; NS = argparse.Namespace
class Lib: items, slow, deny, rot, n = {}, None, False, False, 0       # id → {name, original, rendered, date}
L = Lib(); H = lambda f: hashlib.sha256(Path(f).read_bytes()).hexdigest() if f else None
def one(j):
    if L.deny: raise p.Stop('没有权限')
    if j['cmd'] == 'list': return {'ids': list(L.items)}
    if j['cmd'] == 'check':
        x = L.items.get(j['id']); return {'original': x['original'], 'rendered': 'bad' if L.rot else x['rendered']} if x else {'error': '照片里没有'}
    if j.get('id') and j['id'] not in L.items: return {'error': '照片里已经没有这张了'}
    i = j.get('id') or next((i for i, x in L.items.items() if x['name'] == j['name']), None); how = '更新' if i else '导入'
    if not i: L.n += 1; i = f'ID{L.n}'; L.items[i] = {'name': j['name'], 'original': H(j['original']), 'rendered': None}
    if j.get('rendered'): L.items[i]['rendered'] = H(j['rendered'])
    L.items[i]['date'] = j['date']
    if L.slow and j['name'].startswith(L.slow): L.slow = None; raise p.Stop('"照片"没有反应')
    return {'id': i, 'how': how}
p.photos = lambda jobs, limit=0: [one(j) for j in jobs]
out = []; p.eject = lambda paths: out.append(len(paths)) or []
real = subprocess.run; trashed = []
def run(cmd, **k):
    if cmd[0] == '/usr/bin/trash':
        f = Path(cmd[-1]); assert p.WORK.resolve() in f.resolve().parents, f'废纸篓越界 {f}'; trashed.append(f.name); d = T/'trash'/f'{len(trashed)}'; d.mkdir(parents=True); shutil.move(str(f), d); return
    assert cmd[0] not in ('osascript', '/usr/bin/open'), cmd; return real(cmd, **k)
subprocess.run = run
RP = subprocess.Popen
class PP(RP):
    def __init__(self, cmd, *a, **k): super().__init__(['/usr/bin/true'] if 'caffeinate' in cmd[0] else cmd, *a, **k)
subprocess.Popen = PP
def fast(h, r, l, ev):      # 修图本身另外测过, 这里只复制, 图快
    src = p.ARCHIVE/r['archive']; from PIL import Image
    if 'bad' in r['name']: raise ValueError('坏图')
    o = next(iter(p.edits(r)), {}); out = p.WORK/'成片'/f"{p.stem(r)}_{h[:8]}.heic"; out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(src.read_bytes()[:1000] + f'{h}{l}{ev}'.encode())
    d = p.WORK/'检查'; d.mkdir(exist_ok=True)
    for t in ('对照', '细节'): Image.new('RGB', (90, 60)).save(d/f'{out.stem}_{t}.jpg')
    r['edits'] = {l: {'file': str(out.relative_to(p.WORK)), 'photos_id': o.get('photos_id'), 'ev': ev, 'auto': 0, 'mean': 100, 'white': 0, 'black': 0, 'sharp': 1}}
    return r['iso'], 0
p.develop_one = fast
def go(*argv):
    sys.argv = ['x', *argv]; o = io.StringIO()
    with contextlib.redirect_stdout(o), contextlib.redirect_stderr(o): rc = p.main()
    return rc, o.getvalue()
def shot(n, dst, date=b'2026:12:23 13:00:00'):      # 从真照片造一张新的: 改时间, 内容就不同
    b = JPGS[n - 1].read_bytes()
    dst.parent.mkdir(parents=True, exist_ok=True); dst.write_bytes(re.sub(DATE, date, b, count=3))
fails = 0
def ok(name, c, info=''):
    global fails; fails += not c; print(('✓ ' if c else '✗ ') + name, '' if c else info)
led = lambda: json.loads(p.LEDGER.read_text())

rc, o = go('auto'); ok('没插卡: 安静退出', rc == 0 and '通知' not in o, o)
shot(1, CARD/'100MSDCF/DSC00001.JPG'); shot(2, CARD/'10161224/DSC00002.JPG'); shutil.copy(HIF, CARD/'100MSDCF/DSC00003.HIF')
b = (CARD/'100MSDCF/DSC00003.HIF').read_bytes(); (CARD/'100MSDCF/DSC00003.HIF').write_bytes(re.sub(DATE, b'2026:12:23 00:04:09', b, count=3))
card0 = {f: p.sha(f) for f in CARD.rglob('*') if f.is_file()}
rc, o = go('auto'); ok('插卡全自动: 3 张 (含改名文件夹和 HIF)', rc == 0 and len(L.items) == 3 and '3 张已导入相簿' in o, o)
ok('拷完就弹卡', out == [3] and '卡已弹出' in o, o); ok('临时目录清空', not p.WORK.exists(), str(list(p.WORK.rglob('*')) if p.WORK.exists() else '')); ok('提示可以格式化', '可以自己在相机里格式化' in o, o); ok('总览图留档', len(list((p.ARCHIVE/'总览').glob('*.jpg'))) == 1)
from datetime import datetime
ok('拍摄时间按时区写进照片', {x['date'] for x in L.items.values() if x['name'][-3:] == 'JPG'} == {datetime.fromisoformat('2026-12-23T13:00:00' + p.read_exif(JPGS[0])['tz']).timestamp()}, L.items)
ok('存的是原片本身', {x['original'] for x in L.items.values()} == set(led()), L.items); ok('HIF 原样, JPG 带修图效果', all((x['rendered'] is None) == x['name'].endswith('HIF') for x in L.items.values()))
rc, o = go('auto'); ok('再插一次: 没有新照片, 不弹卡', rc == 0 and len(out) == 1 and '没有新照片' in o and len(L.items) == 3, o)
L.items.pop('ID1'); rc, o = go('auto'); ok('用户在照片里删掉的不会又导回来', len(L.items) == 2, o)
shot(1, CARD/'100MSDCF/DSC00001.JPG', b'2026:12:24 09:00:00'); rc, o = go('auto'); ok('重名的新照片照样处理', rc == 0 and len(L.items) == 3 and (p.ARCHIVE/'2026-12-24/DSC00001.JPG').exists(), o)
shot(3, CARD/'100MSDCF/DSC00004.JPG', b'2023:01:01 00:00:01'); shot(3, CARD/'100MSDCF/DSC00005.JPG', b'2026:12:24 10:00:00')
rc, o = go('auto'); ok('没设时间的留下来等, 其他照常', rc == 0 and len(L.items) == 4 and '去问 Claude' in o, o)
rc, o = go('auto'); ok('还在等的不会反复打扰处理', len(L.items) == 4 and '没有新照片' in o, o)
rc, o = go('date', 'DSC00004', '--set', '2026-13-01'); ok('错误日期被拒', rc == 2, o)
rc, o = go('date', 'DSC00004', '--keep'); rc, o = go('auto'); ok('定了日期后自动补上, 通知数量对', rc == 0 and len(L.items) == 5 and '通知: 1 张已导入' in o, o)
(CARD/'100MSDCF/DSC00098.ARW').write_bytes(b'junk' * 9); shot(2, CARD/'100MSDCF/DSC00006.JPG', b'2026:12:25 10:00:00'); n = len(trashed)
rc, o = go('auto'); n0 = len(out); ok('有坏文件: 好的照样导入, 不清理, 不说能格式化, 不弹卡', rc == 2 and '卡先别拔' in o and len(L.items) == 6 and len(trashed) == n and '可以自己' not in o and '停下了' in o, o)
rc, o = go('clean'); ok('坏文件没解决, clean 也拒绝', rc == 2, o)
(CARD/'100MSDCF/DSC00098.ARW').unlink(); rc, o = go('auto'); ok('坏文件拿走后恢复正常', rc == 0 and not p.WORK.exists(), o)
shot(2, CARD/'100MSDCF/bad7.JPG', b'2026:12:26 10:00:00'); rc, o = go('auto'); ok('修图失败: 停下通知', rc == 2 and '停下了' in o, o)
rc, o = go('skip', 'bad7', '--why', '测试'); rc, o = go('auto'); ok('跳过后恢复', rc == 0, o)
shot(1, CARD/'100MSDCF/DSC00008.JPG', b'2026:12:27 10:00:00'); L.slow = 'DSC00008'; k = len(L.items)
rc, o = go('auto'); ok('导入没回话: 停下', rc == 2 and len(L.items) == k + 1, o)
go('edit', '--ev', 'DSC00008=0.3'); rc, o = go('auto'); x = [x for x in L.items.values() if x['name'].startswith('DSC00008')]
ok('重跑认领并换成新效果, 不重复', rc == 0 and len(x) == 1 and '更新' in o, o); w = x[0]['rendered']
go('edit', '--ev', 'DSC00008=0.5'); go('import'); rc, o = go('clean'); ok('导入后重修: 原地替换', rc == 0 and len(L.items) == k + 1 and x[0]['rendered'] != w and not p.WORK.exists(), o)
w = x[0]['rendered']; go('edit', 'DSC00008', '--look', 'warm'); go('import'); rc, o = go('clean'); ok('导入后换滤镜: 原地替换', rc == 0 and len(L.items) == k + 1 and x[0]['rendered'] != w, o)
i = next(i for i, x in L.items.items() if x['name'].startswith('DSC00008')); L.items.pop(i); go('edit', '--ev', 'DSC00008=0.1'); rc, o = go('import'); ok('删掉的又重修: 停下问', rc == 2 and '--new' in o, o)
go('edit', 'DSC00008', '--new'); rc, o = go('auto'); ok('--new 当新照片放回去', rc == 0 and len(L.items) == k + 1, o)
shot(2, CARD/'100MSDCF/DSC00009.JPG', b'2026:12:28 10:00:00'); L.rot = True; n = len(trashed); rc, o = go('auto'); ok('照片里的对不上: 不清理', rc == 2 and len(trashed) == n and '不一致' in o, o); L.rot = False; go('clean')
rc, o = go('date', 'DSC00009', '--set', '2026-12-27'); go('import'); rc, o = go('clean'); ok('导入后改日期: 只改时间', rc == 0 and datetime.fromtimestamp(next(x['date'] for x in L.items.values() if x['name'].startswith('DSC00009'))).day == 27, o)
L.deny = True; shot(2, CARD/'100MSDCF/DSC00010.JPG', b'2026:12:29 10:00:00'); rc, o = go('auto'); ok('没给权限: 停下并说明', rc == 2 and '没有权限' in o, o); L.deny = False
rc, o = go('edit', '--ev', 'DSC00010=0.2'); ok('没权限时可以重修', rc == 0, o); go('auto')
v = T/'vol/CARD/PRIVATE/M4ROOT/CLIP'; v.mkdir(parents=True); (v/'C1.MP4').write_bytes(b'v'); shot(3, CARD/'100MSDCF/DSC00012.JPG', b'2026:12:29 12:00:00'); k = len(out); rc, o = go('auto'); ok('有视频没拷: 照片照样处理, 不弹卡', rc == 0 and len(out) == k and '没有弹出' in o, o); rc, o = go('archive'); ok('有视频: 不说能格式化', '⚠️' in o and '可以自己' not in o, o)
f = p.ARCHIVE/next(r['archive'] for r in led().values() if r['name'] == 'DSC00002.JPG'); x = bytearray(f.read_bytes()); x[999999] ^= 1; f.write_bytes(x); rc, o = go('archive'); ok('归档坏了能发现并补拷', '补拷 1 张' in o, o)
shot(1, CARD/'100MSDCF/DSC00011.JPG', b'2026:12:30 10:00:00'); shutil.copy(ARW, CARD/'100MSDCF/DSC00011.ARW'); k = len(L.items)
def dev(h, r, l, ev):
    return fast(h, r, l, ev) if r['name'].endswith('JPG') else (_ for _ in ()).throw(ValueError('测试里不修 RAW'))
p.develop_one = dev; rc, o = go('archive'); ok('同名 RAW+JPG 只归档 JPG', any(r['name'] == 'DSC00011.JPG' and r.get('skip') for r in led().values()), o); go('skip', 'DSC00011.ARW', '--why', 't')
p.develop_one = fast
shot(2, T/'src/DSC00050.JPG', b'2027:01:01 10:00:00'); shot(3, T/'src/DSC00051.JPG', b'2027:01:01 11:00:00'); go('archive', str(T/'src'))
E = lambda n: next(r for r in led().values() if r['name'] == n)
go('edit', '--look', 'film'); ok('新照片默认奶油', set(E('DSC00002.JPG')['edits']) == {'cream'}); go('edit', '--ev', 'DSC00050=0.5'); e = E('DSC00050.JPG')['edits']; ok('重修沿用原来的滤镜', list(e) == ['film'] and e['film']['ev'] == .5, e)
go('edit', '--ev', '0.2'); ok('--ev 不写名字: 整批都调', all(E(f'DSC0005{i}.JPG')['edits']['film']['ev'] == .2 for i in (0, 1)))
def boom(*a): raise OSError('磁盘满了')
p.develop_one = boom; rc, o = go('edit', '--ev', 'DSC00051=0.4'); p.develop_one = fast; rc1, o1 = go('status'); rc2, _ = go('clean'); go('import'); ok('重修失败会记下来, 不导入旧的, 不清理', rc == 1 and '磁盘满了' in o1 and rc2 == 2 and not E('DSC00051.JPG')['edits']['film'].get('photos_id'), o1)
rc, o = go('edit'); ok('重试沿用上次的曝光', E('DSC00051.JPG')['edits']['film']['ev'] == .4, o); rc, o = go('skip', 'DSC00051', 'DSC00050'); ok('skip 一批里有不能跳的: 全都不改', rc == 2 and not E('DSC00051.JPG').get('skip'), o)
go('skip', 'DSC00051'); go('skip', 'DSC00051', '--undo'); ok('skip 能撤销', not E('DSC00051.JPG').get('skip')); go('skip', 'DSC00051'); n = len(trashed); rc, o = go('clean'); ok('不要的临时图先留着问', rc == 0 and '--skipped' in o, o); rc, o = go('clean', '--skipped'); ok('同意后才移走', not p.WORK.exists(), o)
a = ARW.read_bytes(); (T/'cut').mkdir(); (T/'cut/DSC00060.ARW').write_bytes(a[:len(a) * 2 // 3]); rc, o = go('archive', str(T/'cut')); ok('没写完整的 RAW 会报错', rc == 1 and '不完整' in o, o); go('archive', str(T/'src'))
rc, o = go('scan', str(ARW.parent)); ok('归档里的真 RAW 都判为完整', rc == 0, o)
rc, o = go('status', '--verify'); ok('相簿核对', '重复 0 张' in o and '不在相簿里' in o, o)
rc, o = go('status', ); ok('status 能跑', rc == 0, o)
ok('卡上的文件没被动过', all(p.sha(f) == h for f, h in card0.items() if f.name != 'DSC00001.JPG'))
go('auto'); n = len(L.items); shot(2, CARD/'102MSDCF/DSC00013.JPG', b'2026:12:31 10:00:00'); os.chmod(CARD/'102MSDCF', 0); k = len(out); rc, o = go('archive'); rc2, o2 = go('auto'); os.chmod(CARD/'102MSDCF', 0o755)
ok('有读不了的文件夹: 报错, 不弹卡, 不说能格式化', rc == 1 and rc2 == 2 and '102MSDCF' in o and '可以自己' not in o + o2 and len(out) == k, o + o2); rc, o = go('auto'); ok('能读了就补上', rc == 0 and len(L.items) == n + 1, o)
i = next(i for i, x in L.items.items() if x['name'].startswith('DSC00013')); L.items[i]['rendered'] = '用户自己裁剪过'; go('edit', 'DSC00013', '--look', 'warm'); rc, o = go('import'); ok('在照片里手动改过的: 不覆盖, 停下问', rc == 2 and L.items[i]['rendered'] == '用户自己裁剪过' and '--overwrite' in o, o)
rc, o = go('import', '--overwrite'); go('clean'); ok('同意后才覆盖', rc == 0 and L.items[i]['rendered'] != '用户自己裁剪过', o); L.items[i]['rendered'] = None; go('edit', 'DSC00013', '--redo'); rc, o = go('import'); go('clean'); ok('复原过的可以直接重新套上', rc == 0 and L.items[i]['rendered'], o)
(T/'vol/CARD/a.docx').write_bytes(b'x'); (v/'C1.MP4').unlink(); (v/'C1M01.XML').write_bytes(b'x'); rc, o = go('archive'); ok('卡上别的文件也提醒, 相机的管理文件不算', 'a.docx' in o and 'XML' not in o and '可以自己' not in o, o)
rc, o = go('auto'); ok('没有新照片也提醒没拷的文件', '没有新照片; 卡上另有 1 个文件没拷' in o, o)
os.rename(p.LEDGER, p.ARCHIVE/'x'); rc, o = go('auto'); ok('账本丢了: 停下, 不当成空的', rc == 2 and '账本不见了' in o, o); os.rename(p.ARCHIVE/'x', p.LEDGER)
rc, o = go('auto'); ok('最后再跑: 没有新照片', rc == 0 and '没有新照片' in o, o)
print('失败', fails)
