<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/hero-dark.svg">
  <img src="assets/hero-light.svg" width="100%" alt="a7c2-autoedit：插上索尼 A7C II 的存储卡，只找新照片，归档原片并做 SHA-256 校验，弹出卡，修图加滤镜，最后以 RAW 加可复原编辑的形式放进 macOS「照片」。">
</picture>

<br>

[![License: MIT](https://img.shields.io/badge/license-MIT-788c5d?style=flat-square)](LICENSE)
![macOS 15+](https://img.shields.io/badge/macOS-15%2B-788c5d?style=flat-square)
![Python 3.12+ · Swift](https://img.shields.io/badge/code-Python%203.12%2B%20%C2%B7%20Swift-788c5d?style=flat-square)
![Claude Code skill](https://img.shields.io/badge/Claude%20Code-skill-d97757?style=flat-square)

</div>

_Last updated: 2026-12-26_

**a7c2-autoedit**：插上索尼 A7C II 的存储卡，剩下的自动完成：找出新照片 → 归档原片 → 弹出卡 → 修图加滤镜 → 放进 macOS「照片」。

> **EN TL;DR** — Insert a Sony A7C II card into a Mac: new photos are archived with SHA-256 verification, the card is ejected, RAWs are developed and graded, and they land in Apple Photos as the original RAW with a revertible edit. It is also a [Claude Code](https://claude.com/claude-code) skill. Docs are in Chinese.

## 它做什么

- **只处理新照片**。按内容记账，不看文件名，所以相机编号重复也不会漏掉或重复导入。你在「照片」里删掉的，也不会又跑回来。
- **存进去的是 RAW**。「照片」里的条目是 ARW 原片，修图效果用 PhotoKit 作为“编辑”加在上面，随时可以复原。重修或换滤镜会原地替换，不会多出一张。
- **按格式分流**。ARW 和单独的 JPG 要修；单独的 HEIF（`.HIF`）当随手拍，原样导入；和 ARW 同名的 JPG/HEIF 只归档。
- **逐张校色**。LibRaw 只有一个日光色彩矩阵，灯光下橙红棕会偏黄。这里拿每张 ARW 内嵌的相机成片校准色相。
- **读索尼写在 RAW 里的镜头校正数据**（畸变、色差、暗角），不需要镜头数据库。

## 安装

需要 Apple 芯片的 Mac、macOS 15 以上、Xcode 命令行工具、Python 3.12 以上。

```bash
git clone https://github.com/Justaboringname/a7c2-autoedit ~/.claude/skills/a7c2-autoedit
```

```bash
bash ~/.claude/skills/a7c2-autoedit/install.sh
```

**打开自动运行之前先看这里**：“新照片”是指这个工具没处理过的。第一次插卡会把卡上所有 A7C II 照片都导入，你以前自己导入过的也会再来一份。每张 RAW 约 40–60 MB，开着 iCloud 照片的话会占云端空间。建议先用照片少的卡，或者先看看有多少：

```bash
cd ~/.claude/skills/a7c2-autoedit && .venv/bin/python scripts/pipeline.py scan
```

没问题再打开：

```bash
bash ~/.claude/skills/a7c2-autoedit/scripts/auto.sh on
```

第一次插卡，macOS 会问要不要允许读取可移除宗卷和访问「照片」，点允许。`auto.sh off` 关掉，`auto.sh status` 看最近的日志。

## 滤镜

默认是 `cream`。

| `--look` | 名字 | 样子 |
|---|---|---|
| `cream` | 奶油 | 亮、带一点粉暖，对比中等 |
| `warm` | 暖阳 | 暖、通透 |
| `rich` | 浓郁 | 颜色最浓，对比最强 |
| `cine` | 电影 | 高光暖、暗部青 |
| `natural` | 自然 | 只校色，不加滤镜 |
| `film` | 胶片 | 褪色，带颗粒 |
| `camera` | 相机直出 | 相机自己的成片，不改 |

滤镜在 OKLab 里定义，烤成 33 点 3D LUT 再套（`film` 例外，在 `autoedit.py` 里单独处理）。参数在 [`scripts/grade.py`](scripts/grade.py) 的 `LOOKS`，默认款是 [`scripts/pipeline.py`](scripts/pipeline.py) 的 `DEFAULT`。

## 手动用

在 Claude Code 里直接说“修图”，或者“DSC00024 换成暖阳”。也可以自己敲：

```bash
cd ~/.claude/skills/a7c2-autoedit && .venv/bin/python scripts/pipeline.py --help
```

每一步是一个子命令：`scan`、`archive`、`edit`、`sheet`、`date`、`skip`、`import`、`clean`、`status`、`auto`。

## 文件放在哪

| 位置 | 内容 |
|---|---|
| `~/Pictures/A7C2 RAW/拍摄日期/` | 归档的原片 |
| `~/Pictures/A7C2 RAW/.ledger.json` | 账本，别删 |
| `~/Pictures/A7C2 RAW/总览/` | 每批的修前修后对照图 |
| `~/Library/Logs/a7c2-autoedit.log` | 自动运行的日志 |

## 安全

- 不删存储卡、归档和「照片」里的任何东西，也不改存储卡和归档。卡要自己在相机里格式化。
- 「照片」里只会更新它自己导入的条目（重修、换滤镜、改日期时）。如果你在「照片」里手动改过那张，它会停下来，不会直接盖掉。
- 归档时落盘后重读校验。有照片没拷成功、有文件夹读不了，或者卡上还有视频等没拷的文件，就不弹卡，也不会说可以格式化。只有可移除的盘才当成存储卡。
- 只清理自己生成的临时文件，而且要先从「照片」读回原片和修图效果，哈希都对得上，才移到废纸篓。你说不要的照片没有进「照片」，它们的临时文件要加 `clean --skipped` 才会移走。

## 局限

- 只认 `ILCE-7CM2`。别的索尼机身改 `pipeline.py` 里的 `MODEL` 和 `RELEASED` 也许能用，没试过。
- 只在一台 Mac（M1 Pro，macOS 27）上用十几张照片试过。
- 相机直出的 `.HIF` 和竖拍的 RAW 还没有真的导入过「照片」。
- 视频不处理，只提醒。
- 归档只有一份，不是备份。

## 测试

用假的「照片」和假的废纸篓跑全流程，不碰真图库。需要一个文件夹，里面至少有 3 张 A7C II 的 JPG 和 1 张 ARW（可以分在子文件夹里），只读：

```bash
.venv/bin/python scripts/test_flow.py /tmp/a7c2-test ~/Pictures/"A7C2 RAW"
```

第一个参数是临时目录，只能是空的或者上次测试留下的，其他的会拒绝。

## 许可

[MIT](LICENSE)
