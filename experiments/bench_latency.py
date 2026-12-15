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

def num_to_zh(n: int) -> str:
    """阿拉伯数字 → 中文读法（0–99；更大的数逐位读）。"""
    d = "零一二三四五六七八九"
    if n < 10:
        return d[n]
    if n < 100:
        tens, ones = divmod(n, 10)
        return ("" if tens == 1 else d[tens]) + "十" + (d[ones] if ones else "")
    return "".join(d[int(c)] for c in str(n))


def norm_numbers(text: str) -> str:
    """Whisper 常把"二十二"写成"22"；乘客指令解析器两种写法都认，所以对比前统一成中文读法。"""
    import re
    return re.sub(r"\d+", lambda m: num_to_zh(int(m.group())), text)


def cer(ref: str, hyp: str, normalize: bool = False) -> float:
    """字错率（编辑距离 / 参考文本长度），忽略空格和标点；normalize=True 时先统一数字写法。"""
    import re
    clean = lambda s: re.sub(r"[\s，。！？、,.!?；;：:「」\"']", "", norm_numbers(s) if normalize else s)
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


def action_match(ref: str, hyp: str):
    """转写结果交给乘客指令解析器，得到的操作是否与参考文本得到的一致（系统真正关心的指标）。
    本地规则解析器没有覆盖的指令（参考文本也解析不出操作，如灯光）返回 None，不计入分母。"""
    from cockpit import protocol as P
    from cockpit.agents.passenger import parse
    state = dict(P.DEFAULT_DEVICE_STATE)
    expected = parse(ref, state, seat="front_passenger")["actions"]
    if not expected:
        return None
    return parse(hyp, state, seat="front_passenger")["actions"] == expected


def action_outcome(ref: str, hyp: str):
    """ok：操作一致；miss：没解析出操作（用户需要重说）；wrong：解析出了不同的操作（会执行错误动作，更危险）。
    参考文本本身解析不出操作的句子返回 None。"""
    from cockpit import protocol as P
    from cockpit.agents.passenger import parse
    state = dict(P.DEFAULT_DEVICE_STATE)
    expected = parse(ref, state, seat="front_passenger")["actions"]
    if not expected:
        return None
    got = parse(hyp, state, seat="front_passenger")["actions"]
    return "ok" if got == expected else ("miss" if not got else "wrong")


def false_trigger(ref: str, hyp: str):
    """参考文本本身不是座舱指令（解析不出操作）时，识别结果却被解析成了操作 → 误触发。
    参考文本是指令的句子返回 None，不计入。"""
    from cockpit import protocol as P
    from cockpit.agents.passenger import parse
    state = dict(P.DEFAULT_DEVICE_STATE)
    if parse(ref, state, seat="front_passenger")["actions"]:
        return None
    return bool(parse(hyp, state, seat="front_passenger")["actions"])


def run_asr(args):
    from faster_whisper import WhisperModel
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
    from cockpit.edge.server import ASR_PROMPT, clean_asr_text, decode_audio  # 与边缘推理服务同样的解码和文本清理
    refs = {}
    for line in (args.audio / "transcripts.txt").read_text(encoding="utf-8").splitlines():
        if "\t" in line:
            name, text = line.split("\t", 1)
            refs[name.strip()] = text.strip()
    files = [args.audio / n for n in refs if (args.audio / n).exists()]
    if len(files) != len(refs) or args.repeat < 1:
        sys.exit("请提供完整录音和正整数重复次数")
    if not files:
        sys.exit(f"{args.audio}/transcripts.txt 里没有能找到的音频文件；可先运行 experiments/prepare_asr_zh.py")
    print(f"{len(files)} 条音频")
    prompt = ASR_PROMPT if args.prompt is None else args.prompt   # 默认与边缘推理服务 /asr 的参数保持一致（含 vad_filter）
    for compute in ("float32", "int8"):
        t = time.perf_counter()
        model = WhisperModel(args.model, device="cpu", compute_type=compute, cpu_threads=args.threads)
        load_ms = (time.perf_counter() - t) * 1000
        times, errs, errs_norm, matches, triggers, outcomes, audio_s = [], [], [], [], [], [], 0.0
        wave0 = decode_audio(str(files[0]))   # 预热一次（不计时），避免首次推理的初始化开销混进平均时延
        "".join(s.text for s in model.transcribe(wave0, language="zh", beam_size=1, vad_filter=True,
                                                 initial_prompt=prompt)[0])
        for f in files:
            wave = decode_audio(str(f))
            for rep in range(args.repeat):   # 重复只用于时延统计，文字结果取第一遍
                t = time.perf_counter()
                segs, info = model.transcribe(wave, language="zh", beam_size=1, vad_filter=True,
                                              initial_prompt=prompt)
                raw = "".join(s.text for s in segs)
                hyp = clean_asr_text(raw.strip())
                times.append((time.perf_counter() - t) * 1000)
                if rep:
                    continue
                errs.append(cer(refs[f.name], hyp))
                errs_norm.append(cer(refs[f.name], hyp, normalize=True))
                try:
                    m = action_match(refs[f.name], hyp)
                    if m is not None:
                        matches.append(m)
                    oc = action_outcome(refs[f.name], hyp)
                    if oc is not None:
                        outcomes.append(oc)
                        if oc == "wrong" and args.show:
                            print(f"    ⚠ 错误操作：「{hyp}」被解析成了与「{refs[f.name]}」不同的设备操作")
                    ft = false_trigger(refs[f.name], hyp)
                    if ft is not None:
                        triggers.append(ft)
                        if ft and args.show:
                            print(f"    ⚠ 误触发：「{hyp}」被解析成了设备操作")
                except Exception as e:   # 解析器不可用时不影响时延和字错率
                    if args.show:
                        print("  （跳过指令解析对比：%s）" % e)
                audio_s += info.duration
                if args.show:
                    print(f"  [{compute}] {f.name}  参考：{refs[f.name]}  识别：{hyp}  CER={errs[-1]:.2f}  CER(数字统一)={errs_norm[-1]:.2f}")
        row = {"kind": "asr", "model": f"whisper-{args.model}", "compute_type": compute, "n": len(files),
               "load_ms": round(load_ms), "mean_ms": round(statistics.mean(times), 1),
               "p50_ms": round(percentile(times, 50), 1), "repeat": args.repeat,
               "p95_ms": round(percentile(times, 95), 1), "audio_s": round(audio_s, 1),
               "rtf": round(sum(times) / 1000 / max(audio_s * args.repeat, 1e-6), 3), "cer": round(statistics.mean(errs), 4),
               "cer_norm": round(statistics.mean(errs_norm), 4),
               "action_acc": round(sum(matches) / len(matches), 3) if matches else None,
               "action_n": len(matches), "action_miss": outcomes.count("miss"), "action_wrong": outcomes.count("wrong"),
               "false_triggers": sum(triggers), "false_trigger_n": len(triggers),
               "prompt": prompt}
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
    asr.add_argument("--show", action="store_true", help="逐句打印参考文本和识别结果")
    asr.add_argument("--repeat", type=int, default=1, help="每条音频重复转写几次，只用于时延统计（建议 3）")
    asr.add_argument("--prompt", default=None,
                     help="Whisper initial_prompt；可写入座舱指令词汇（空调、风量、外循环、座椅加热、轻音乐、音量）提高识别率")
    args = ap.parse_args()
    run_image(args) if args.cmd == "image" else run_asr(args)


if __name__ == "__main__":
    main()
