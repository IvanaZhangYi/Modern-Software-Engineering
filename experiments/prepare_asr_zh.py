"""生成 bench_latency.py asr 所需的中文语音评测目录：若干 wav + transcripts.txt（每行"文件名<Tab>参考文本"）。

两种来源（可同时用）：
  --pairs pairs.tsv   每行"wav 路径<Tab>参考文本"，wav 会被复制进输出目录。用于自录音频或从 MAC-SLU 测试集
                      整理出的（音频, 文本）对；本脚本不假设 MAC-SLU 的 jsonl 字段名，请自行导出成 tsv。
  --synthesize        用 macOS `say -v Tingting` 合成内置的座舱指令（仅作快速冒烟；合成语音不能代表真实乘客，
                      报告里必须注明）。

用法：
  python experiments/prepare_asr_zh.py --pairs mac_slu_pairs.tsv --out experiments/data/asr_zh
  python experiments/prepare_asr_zh.py --synthesize --out experiments/data/asr_zh
"""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

COMMANDS = [
    "把空调调到二十二度", "有点冷", "有点热", "风太大了", "打开外循环", "关闭座椅加热", "打开座椅加热",
    "播放轻音乐", "关闭音乐", "音量调大一点", "音量调到十", "车里有点闷", "把灯光调亮一点", "把灯光调暗一点",
    "副驾温度调到二十四度", "风量调到五档", "切换到内循环", "我想安静一会儿", "有点困了", "关掉氛围灯",
]


def synthesize(out: Path) -> list[tuple[str, str]]:
    if shutil.which("say") is None or shutil.which("afconvert") is None:
        sys.exit("--synthesize 只支持 macOS（需要 say 和 afconvert）；其他系统请用 --pairs")
    rows = []
    for i, text in enumerate(COMMANDS):
        aiff, wav = out / f"syn_{i:02d}.aiff", out / f"syn_{i:02d}.wav"
        subprocess.run(["say", "-v", "Tingting", "-o", str(aiff), text], check=True)
        subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@16000", str(aiff), str(wav)], check=True)
        aiff.unlink()
        rows.append((wav.name, text))
    return rows


def from_pairs(tsv: Path, out: Path) -> list[tuple[str, str]]:
    rows = []
    for n, line in enumerate(tsv.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) != 2:
            sys.exit(f"{tsv}:{n} 需要\"wav 路径<Tab>参考文本\"两列")
        src = Path(parts[0])
        if not src.exists():
            sys.exit(f"{tsv}:{n} 找不到音频 {src}")
        dst = out / src.name
        shutil.copy2(src, dst)
        rows.append((dst.name, parts[1].strip()))
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=Path("experiments/data/asr_zh"))
    ap.add_argument("--pairs", type=Path)
    ap.add_argument("--synthesize", action="store_true")
    a = ap.parse_args()
    if not a.pairs and not a.synthesize:
        ap.error("至少指定 --pairs 或 --synthesize")
    a.out.mkdir(parents=True, exist_ok=True)
    rows = (from_pairs(a.pairs, a.out) if a.pairs else []) + (synthesize(a.out) if a.synthesize else [])
    (a.out / "transcripts.txt").write_text("".join(f"{n}\t{t}\n" for n, t in rows), encoding="utf-8")
    print(f"已写入 {len(rows)} 条到 {a.out}/transcripts.txt")


if __name__ == "__main__":
    main()
