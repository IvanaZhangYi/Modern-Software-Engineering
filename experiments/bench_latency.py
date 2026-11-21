"""量化对比实验：fp32 与 int8 模型的推理时延和精度；faster-whisper fp32 与 int8 的时延和字错率。

图像模型：
  python experiments/bench_latency.py image --fp32 models/emotion_mvit_xxs.onnx --int8 models/emotion_mvit_xxs.int8.onnx \
      --data data/fer2013/test --limit 1000
语音模型（目录里放 *.wav 和 transcripts.txt，每行「文件名<Tab>参考文本」）：
  python experiments/bench_latency.py asr --audio data/asr_zh --model tiny
结果打印成表格，并追加写入 results/bench.jsonl。
"""

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

import numpy as np

RESULTS = Path(__file__).resolve().parent / "results" / "bench.jsonl"


def percentile(xs, q):
    return float(np.percentile(xs, q)) if xs else float("nan")


def save(row: dict):
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    with RESULTS.open("a", encoding="utf-8") as f:
        f.write(json.dumps({**row, "ts": time.strftime("%Y-%m-%d %H:%M:%S")}, ensure_ascii=False) + "\n")


# ---------------- 图像分类 ----------------

def load_images(root: Path, meta: dict, limit: int):
    """读取 ImageFolder 目录，预处理方式与边缘推理服务一致。"""
    from PIL import Image
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
    from cockpit.edge.image_preprocess import image_to_tensor
    labels = meta["labels"]
    items = []
    for ci, name in enumerate(labels):
        d = next((p for p in root.iterdir() if p.is_dir() and p.name.lower() == name), None)
        if d is None:
            continue
        for f in sorted(d.iterdir()):
            if f.suffix.lower() in (".jpg", ".jpeg", ".png", ".bmp"):
                items.append((f, ci))
    rng = np.random.default_rng(0)
    rng.shuffle(items)
    items = items[:limit] if limit else items
    xs, ys = [], []
    for f, ci in items:
        with Image.open(f) as source:
            x = image_to_tensor(np.asarray(source.convert("RGB")), meta)
        xs.append(x)
        ys.append(ci)
    return np.stack(xs).astype("float32"), np.array(ys)


def bench_onnx(path: Path, xs, ys, warmup: int, threads: int) -> dict:
    import onnxruntime as ort
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = threads
    sess = ort.InferenceSession(str(path), opts, providers=["CPUExecutionProvider"])
    name = sess.get_inputs()[0].name
    for i in range(warmup):
        sess.run(None, {name: xs[i % len(xs)][None]})
    times, preds = [], []
    for x in xs:  # batch=1，模拟车端逐帧推理
        t = time.perf_counter()
        out = sess.run(None, {name: x[None]})[0]
        times.append((time.perf_counter() - t) * 1000)
        preds.append(int(out.argmax()))
    preds = np.array(preds)
    return {"model": path.name, "size_mb": round(path.stat().st_size / 1e6, 2),
            "accuracy": round(float((preds == ys).mean()), 4) if len(ys) else None,
            "mean_ms": round(statistics.mean(times), 2), "p50_ms": round(percentile(times, 50), 2),
            "p95_ms": round(percentile(times, 95), 2), "n": len(xs), "threads": threads}


def run_image(args):
    meta = json.loads(args.fp32.with_suffix(".json").read_text(encoding="utf-8"))
    if args.data:
        xs, ys = load_images(args.data, meta, args.limit)
    else:  # 没有测试集时只测时延
        xs = np.random.default_rng(0).standard_normal((args.limit or 200, 3, meta["img_size"], meta["img_size"]),
                                                       dtype="float32")
        ys = np.array([])
    rows = [bench_onnx(p, xs, ys, args.warmup, args.threads) for p in (args.fp32, args.int8) if p]
    print(f"{'模型':40s} {'大小MB':>8s} {'精度':>8s} {'平均ms':>8s} {'P50':>8s} {'P95':>8s}")
    for r in rows:
        acc = "—" if r["accuracy"] is None else f"{r['accuracy']:.4f}"
        print(f"{r['model']:40s} {r['size_mb']:8.2f} {acc:>8s} {r['mean_ms']:8.2f} {r['p50_ms']:8.2f} {r['p95_ms']:8.2f}")
        save({"kind": "image", **r})


# ---------------- 语音转写 ----------------

def cer(ref: str, hyp: str) -> float:
    """字错率（编辑距离 / 参考文本长度），忽略空格和标点。"""
    import re
    clean = lambda s: re.sub(r"[\s，。！？、,.!?；;：:「」\"']", "", s)
    r, h = clean(ref), clean(hyp)
    if not r:
        return 0.0 if not h else 1.0
    prev = list(range(len(h) + 1))
    for i, rc in enumerate(r, 1):
        cur = [i] + [0] * len(h)
        for j, hc in enumerate(h, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (rc != hc))
        prev = cur
    return prev[-1] / len(r)


def run_asr(args):
    from faster_whisper import WhisperModel
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
    from cockpit.edge.server import decode_audio  # 与边缘推理服务同样的解码方式
    refs = {}
    for line in (args.audio / "transcripts.txt").read_text(encoding="utf-8").splitlines():
        if "\t" in line:
            name, text = line.split("\t", 1)
            refs[name.strip()] = text.strip()
    files = [args.audio / n for n in refs if (args.audio / n).exists()]
    if not files:
        sys.exit(f"{args.audio}/transcripts.txt 里没有能找到的音频文件；可先运行 experiments/prepare_asr_zh.py")
    print(f"{len(files)} 条音频")
    prompt = "以下是普通话的句子，使用简体中文。"   # 与边缘推理服务 /asr 的参数保持一致（含 vad_filter）
    for compute in ("float32", "int8"):
        t = time.perf_counter()
        model = WhisperModel(args.model, device="cpu", compute_type=compute, cpu_threads=args.threads)
        load_ms = (time.perf_counter() - t) * 1000
        times, errs, audio_s = [], [], 0.0
        wave0 = decode_audio(str(files[0]))   # 预热一次（不计时），避免首次推理的初始化开销混进平均时延
        "".join(s.text for s in model.transcribe(wave0, language="zh", beam_size=1, vad_filter=True,
                                                 initial_prompt=prompt)[0])
        for f in files:
            t = time.perf_counter()
            segs, info = model.transcribe(decode_audio(str(f)), language="zh", beam_size=1, vad_filter=True,
                                          initial_prompt=prompt)
            hyp = "".join(s.text for s in segs)
            times.append((time.perf_counter() - t) * 1000)
            errs.append(cer(refs[f.name], hyp))
            audio_s += info.duration
        row = {"kind": "asr", "model": f"whisper-{args.model}", "compute_type": compute, "n": len(files),
               "load_ms": round(load_ms), "mean_ms": round(statistics.mean(times), 1),
               "p95_ms": round(percentile(times, 95), 1), "audio_s": round(audio_s, 1),
               "rtf": round(sum(times) / 1000 / max(audio_s, 1e-6), 3), "cer": round(statistics.mean(errs), 4)}
        print(row)
        save(row)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    im = sub.add_parser("image")
    im.add_argument("--fp32", type=Path, required=True)
    im.add_argument("--int8", type=Path)
    im.add_argument("--data", type=Path, help="ImageFolder 测试集；不给则只测时延")
    im.add_argument("--limit", type=int, default=1000)
    im.add_argument("--warmup", type=int, default=20)
    im.add_argument("--threads", type=int, default=4)
    asr = sub.add_parser("asr")
    asr.add_argument("--audio", type=Path, required=True)
    asr.add_argument("--model", default="tiny")
    asr.add_argument("--threads", type=int, default=4)
    args = ap.parse_args()
    run_image(args) if args.cmd == "image" else run_asr(args)


if __name__ == "__main__":
    main()
