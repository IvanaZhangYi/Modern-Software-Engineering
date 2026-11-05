"""用 RAVDESS Audio_Speech 微调 Wav2Vec2；演员互斥的训练 / 验证 / 测试划分。

从项目根目录运行：
  backend/.venv/bin/python experiments/train_speech_emotion.py \
    --data experiments/data/ravdess --out experiments/runs/ravdess_wav2vec2
输出 best/（可直接供 SPEECH_EMOTION_MODEL 加载）、splits.json、history.json、metrics.json。
"""

import argparse
import json
import random
import sys
import time
from collections import Counter
from pathlib import Path

# 支持直接运行脚本，不要求手工设置 PYTHONPATH 或将 cockpit 安装为包。
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from cockpit.edge.audio import decode_audio, prepare_waveform
from cockpit.edge.speech_emotion import SPEECH_LABELS


def parse_filename(path):
    """03-01-情绪-强度-句子-重复-演员.wav；歌曲 / 视频音轨不属于这个实验。"""
    fields = Path(path).stem.split('-')
    if len(fields) != 7 or any(len(x) != 2 or not x.isdigit() for x in fields):
        raise ValueError(f'不符合 RAVDESS 文件命名：{path}')
    modality, vocal, emotion, intensity, statement, repetition, actor = map(int, fields)
    if modality != 3 or vocal != 1:
        return None
    if not (1 <= emotion <= 8 and intensity in (1, 2) and statement in (1, 2)
            and repetition in (1, 2) and 1 <= actor <= 24):
        raise ValueError(f'RAVDESS 文件标注越界：{path}')
    if emotion == 1 and intensity != 1:
        raise ValueError(f'RAVDESS neutral 没有 strong 强度：{path}')
    return {'path': Path(path), 'actor': actor, 'label': emotion - 1}


def discover_samples(root):
    if not root.is_dir():
        raise ValueError(f'数据目录不存在：{root}')
    samples, names = [], set()
    for path in sorted(root.rglob('*')):
        if not path.is_file() or path.suffix.lower() != '.wav':
            continue
        if any(part.startswith('.') or part == '__MACOSX' for part in path.relative_to(root).parts):
            continue
        sample = parse_filename(path)
        if sample is None:
            continue
        if path.name in names:
            raise ValueError(f'发现重复录音编号，可能重复解压了数据：{path.name}')
        names.add(path.name)
        samples.append(sample)
    if not samples:
        raise ValueError('没有找到 RAVDESS 03-01 开头的语音 WAV，请先解压 Audio_Speech_Actors_01-24.zip')
    return samples


def actor_ids(spec):
    ids = set()
    try:
        for part in spec.split(','):
            if '-' in part:
                lo, hi = map(int, part.split('-'))
                if lo > hi:
                    raise ValueError()
                ids.update(range(lo, hi + 1))
            else:
                ids.add(int(part))
        if not ids or not ids.issubset(set(range(1, 25))):
            raise ValueError()
    except ValueError as e:
        raise ValueError('演员编号应为 1–24，可用 1-16 或 1,2,5-8') from e
    return ids


def split_by_actor(samples, train_actors, val_actors, test_actors):
    groups = {'train': set(train_actors), 'val': set(val_actors), 'test': set(test_actors)}
    if any(groups[a] & groups[b] for a, b in [('train', 'val'), ('train', 'test'), ('val', 'test')]):
        raise ValueError('训练 / 验证 / 测试演员必须互斥，不能随机拆分同一演员的录音')
    assigned = set.union(*groups.values())
    if any(s['actor'] not in assigned for s in samples):
        raise ValueError('存在未分配到任一集合的演员，请检查 --*-actors 参数')
    splits = {name: [s for s in samples if s['actor'] in actors] for name, actors in groups.items()}
    for name, rows in splits.items():
        if set(s['label'] for s in rows) != set(range(8)):
            raise ValueError(f'{name} 集需要覆盖全部 8 类，请检查数据完整性及演员划分')
    return splits


def classification_metrics(truth, predicted):
    if not truth or len(truth) != len(predicted):
        raise ValueError('评估结果为空或预测与标签数量不一致')
    matrix = [[0] * 8 for _ in range(8)]
    for actual, guess in zip(truth, predicted):
        matrix[actual][guess] += 1
    rows = {}
    for i, label in enumerate(SPEECH_LABELS):
        tp = matrix[i][i]
        support = sum(matrix[i])
        precision = tp / max(1, sum(row[i] for row in matrix))
        recall = tp / max(1, support)
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        rows[label] = {'precision': precision, 'recall': recall, 'f1': f1, 'support': support}
    return {'accuracy': sum(matrix[i][i] for i in range(8)) / len(truth),
            'macro_f1': sum(x['f1'] for x in rows.values()) / 8,
            'balanced_accuracy': sum(x['recall'] for x in rows.values()) / 8,
            'labels': list(SPEECH_LABELS), 'confusion_matrix': matrix, 'per_class': rows}


class AudioDataset:
    def __init__(self, samples, max_seconds):
        self.samples, self.max_seconds = samples, max_seconds

    def __len__(self):
        return len(self.samples)

    def __getitem__(self, index):
        row = self.samples[index]
        try:
            wave = prepare_waveform(decode_audio(str(row['path']), 16000, max_seconds=30),
                                    16000, self.max_seconds)
        except ValueError as e:
            raise ValueError(f"{row['path']}: {e}") from e
        return wave, row['label']


class AudioCollator:
    def __init__(self, extractor):
        self.extractor = extractor

    def __call__(self, batch):
        import torch
        waves, labels = zip(*batch)
        inputs = self.extractor(list(waves), sampling_rate=16000, return_tensors='pt',
                                padding=True, return_attention_mask=True)
        return inputs, torch.tensor(labels, dtype=torch.long)


def evaluate(model, loader, device):
    import torch
    truth, predicted = [], []
    model.eval()
    with torch.inference_mode():
        for inputs, labels in loader:
            logits = model(**{key: value.to(device) for key, value in inputs.items()}).logits
            truth.extend(labels.tolist())
            predicted.extend(logits.argmax(-1).cpu().tolist())
    return classification_metrics(truth, predicted)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--data', type=Path, required=True)
    parser.add_argument('--out', type=Path, default=Path('experiments/runs/ravdess_wav2vec2'))
    parser.add_argument('--base-model', default='facebook/wav2vec2-base', help='预训练模型名或本地 Wav2Vec2 目录')
    parser.add_argument('--train-actors', default='1-16')
    parser.add_argument('--val-actors', default='17-20')
    parser.add_argument('--test-actors', default='21-24')
    parser.add_argument('--epochs', type=int, default=10)
    parser.add_argument('--batch-size', type=int, default=4)
    parser.add_argument('--lr', type=float, default=1e-5)
    parser.add_argument('--max-seconds', type=float, default=8)
    parser.add_argument('--head-only', action='store_true', help='冻结整个编码器，仅训练分类头；建议 lr=1e-3')
    parser.add_argument('--device', choices=['auto', 'cpu', 'cuda', 'mps'], default='auto')
    parser.add_argument('--workers', type=int, default=0)
    parser.add_argument('--seed', type=int, default=42)
    args = parser.parse_args()
    if args.epochs < 1 or args.batch_size < 1 or args.lr <= 0 or args.workers < 0 or not .25 <= args.max_seconds <= 30:
        parser.error('epochs、batch-size、lr 必须大于 0，workers 非负，max-seconds 在 0.25–30 之间')
    if args.out.exists() and (not args.out.is_dir() or any(args.out.iterdir())):
        parser.error('输出目录非空，请使用新的 --out 目录，避免覆盖已有训练产物')
    try:
        samples = discover_samples(args.data)
        splits = split_by_actor(samples, actor_ids(args.train_actors), actor_ids(args.val_actors), actor_ids(args.test_actors))
    except ValueError as e:
        parser.error(str(e))

    import numpy as np
    import torch
    from torch.utils.data import DataLoader
    from transformers import AutoFeatureExtractor, AutoModelForAudioClassification
    random.seed(args.seed)
    np.random.seed(args.seed)
    torch.manual_seed(args.seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(args.seed)
    device_name = args.device
    if device_name == 'auto':
        device_name = 'cuda' if torch.cuda.is_available() else 'mps' if torch.backends.mps.is_available() else 'cpu'
    device = torch.device(device_name)
    extractor = AutoFeatureExtractor.from_pretrained(args.base_model, trust_remote_code=False)
    if extractor.sampling_rate != 16000:
        parser.error('当前训练流程只支持 16 kHz 的 Wav2Vec2 模型')
    model = AutoModelForAudioClassification.from_pretrained(
        args.base_model, num_labels=8, id2label=dict(enumerate(SPEECH_LABELS)),
        label2id={label: i for i, label in enumerate(SPEECH_LABELS)},
        ignore_mismatched_sizes=True, trust_remote_code=False, attn_implementation='eager')
    if model.config.model_type != 'wav2vec2':
        parser.error('--base-model 必须为 Wav2Vec2 模型')
    if args.head_only:
        model.freeze_base_model()
    else:
        model.freeze_feature_encoder()
        # The pretrained config may enable reentrant checkpointing. Its first
        # checkpointed encoder layer receives frozen features and would lose
        # gradients. Non-reentrant checkpointing preserves encoder fine-tuning.
        model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={'use_reentrant': False})
    # 对短片段允许零个 SpecAugment 时间遮挡，避免最小遮挡数超过可用帧数。
    model.config.mask_time_min_masks = 0
    model.to(device)
    collator = AudioCollator(extractor)
    generator = torch.Generator().manual_seed(args.seed)
    loaders = {name: DataLoader(AudioDataset(rows, args.max_seconds), batch_size=args.batch_size,
                               shuffle=name == 'train', num_workers=args.workers, collate_fn=collator,
                               generator=generator if name == 'train' else None)
               for name, rows in splits.items()}
    counts = Counter(row['label'] for row in splits['train'])
    weights = torch.tensor([len(splits['train']) / (8 * counts[i]) for i in range(8)], device=device)
    criterion = torch.nn.CrossEntropyLoss(weight=weights)
    optimizer = torch.optim.AdamW((p for p in model.parameters() if p.requires_grad), lr=args.lr, weight_decay=.01)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=args.epochs)
    meta = {'schema_version': 1, 'labels': list(SPEECH_LABELS), 'sample_rate': 16000,
            'max_seconds': args.max_seconds, 'crop': 'center', 'base_model': args.base_model,
            'dataset': 'RAVDESS Audio_Speech', 'training_language': 'en', 'head_only': args.head_only,
            'selection_metric': 'val_macro_f1', 'seed': args.seed,
            'dataset_url': 'https://zenodo.org/records/1188976'}
    args.out.mkdir(parents=True, exist_ok=True)
    manifest = {name: {'actors': sorted(set(row['actor'] for row in rows)),
                       'class_counts': {label: sum(r['label'] == i for r in rows) for i, label in enumerate(SPEECH_LABELS)},
                       'samples': [{'path': str(row['path'].relative_to(args.data)), 'actor': row['actor'],
                                    'label': SPEECH_LABELS[row['label']]} for row in rows]}
                for name, rows in splits.items()}
    (args.out / 'splits.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    print('按演员划分：' + ', '.join(f'{name}={len(rows)}' for name, rows in splits.items()), flush=True)
    print(f'设备 {device}，分类顺序 {list(SPEECH_LABELS)}，验证集 macro-F1 选择模型', flush=True)
    best_f1, history = -1.0, []
    best_dir = args.out / 'best'
    for epoch in range(1, args.epochs + 1):
        t0, loss_sum, seen = time.perf_counter(), 0.0, 0
        model.train()
        if args.head_only:
            model.wav2vec2.eval()
        for inputs, labels in loaders['train']:
            inputs = {key: value.to(device) for key, value in inputs.items()}
            labels = labels.to(device)
            optimizer.zero_grad(set_to_none=True)
            loss = criterion(model(**inputs).logits, labels)
            if not torch.isfinite(loss):
                raise RuntimeError('训练损失出现非有限值，请检查输入波形和学习率')
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            loss_sum += loss.item() * len(labels)
            seen += len(labels)
        scheduler.step()
        val_metrics = evaluate(model, loaders['val'], device)
        history.append({'epoch': epoch, 'train_loss': loss_sum / seen, 'val_accuracy': val_metrics['accuracy'],
                        'val_macro_f1': val_metrics['macro_f1'], 'seconds': round(time.perf_counter() - t0, 2)})
        print(json.dumps(history[-1]), flush=True)
        if val_metrics['macro_f1'] > best_f1:
            best_f1 = val_metrics['macro_f1']
            model.save_pretrained(best_dir, safe_serialization=True)
            extractor.save_pretrained(best_dir)
            (best_dir / 'speech_emotion_meta.json').write_text(json.dumps(meta, indent=2), encoding='utf-8')
        (args.out / 'history.json').write_text(json.dumps(history, indent=2), encoding='utf-8')
    # 只在验证集完成模型选择后，对保留测试演员评估一次。
    del model
    best_model = AutoModelForAudioClassification.from_pretrained(best_dir, local_files_only=True,
                                                                use_safetensors=True).to(device)
    metrics = {'selection': {'metric': 'val_macro_f1', 'best': best_f1},
               'val': evaluate(best_model, loaders['val'], device),
               'test': evaluate(best_model, loaders['test'], device),
               'protocol': meta, 'actors': {name: group['actors'] for name, group in manifest.items()}}
    (args.out / 'metrics.json').write_text(json.dumps(metrics, indent=2), encoding='utf-8')
    print(f"测试准确率 {metrics['test']['accuracy']:.4f}，macro-F1 {metrics['test']['macro_f1']:.4f}")
    print(f'模型保存在 {best_dir}；设置 SPEECH_EMOTION_MODEL={best_dir.resolve()} 后启动边缘服务')


if __name__ == '__main__':
    main()
