"""训练和边缘推理共用的音频解码与确定性裁剪。"""


def decode_audio(path: str, sr: int = 16000, max_seconds: float | None = None):
    """通过 PyAV 解码为单声道 float32；有上限时边解码边检查，避免展开超长音频。"""
    import av
    import numpy as np
    resampler = av.AudioResampler(format="s16", layout="mono", rate=sr)
    chunks, count = [], 0

    def append(frame):
        nonlocal count
        chunk = frame.to_ndarray().reshape(-1)
        count += chunk.size
        if max_seconds is not None and count > int(max_seconds * sr):
            raise ValueError(f"音频不得超过 {max_seconds:g} 秒")
        chunks.append(chunk)

    try:
        with av.open(path) as container:
            if not container.streams.audio:
                raise ValueError("文件中没有音轨")
            for frame in container.decode(audio=0):
                for converted in resampler.resample(frame):
                    append(converted)
            for converted in resampler.resample(None):
                append(converted)
    except (av.error.FFmpegError, EOFError) as e:
        raise ValueError("无法解码音频，请上传 WAV、WebM、Ogg 或 MP3") from e
    if not chunks:
        return np.zeros(0, dtype="float32")
    return np.concatenate(chunks).astype("float32") / 32768.0


def prepare_waveform(waveform, sample_rate: int, max_seconds: float):
    """过长片段居中截取，训练和推理采用相同策略；不做随机裁剪或静音归一化。"""
    import numpy as np
    x = np.asarray(waveform, dtype="float32")
    if x.ndim != 1 or not np.isfinite(x).all():
        raise ValueError("音频必须是有限数值的单声道波形")
    if len(x) < int(sample_rate * 0.25):
        raise ValueError("音频过短，至少需要 0.25 秒")
    limit = int(max_seconds * sample_rate)
    if limit < int(sample_rate * 0.25):
        raise ValueError("模型音频窗口配置无效")
    if len(x) > limit:
        start = (len(x) - limit) // 2
        x = x[start:start + limit]
    if float(np.sqrt(np.mean(x.astype('float64') ** 2))) < 1e-5:
        raise ValueError("音频为静音，无法识别语音情绪")
    return x.copy()
