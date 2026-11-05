"""ImageFolder validation and ONNX inference share this image preprocessing."""

import numpy as np
from PIL import Image, ImageOps


def image_to_tensor(rgb: np.ndarray, meta: dict) -> np.ndarray:
    """Return one normalized CHW float32 image, matching torchvision PIL Resize."""
    image = Image.fromarray(rgb)
    if meta.get("grayscale"):
        image = ImageOps.grayscale(image).convert("RGB")
    size = meta["img_size"]
    image = image.resize((size, size), Image.Resampling.BILINEAR)
    x = np.asarray(image, dtype=np.float32) / 255.0
    mean = np.asarray(meta["mean"], dtype=np.float32)
    std = np.asarray(meta["std"], dtype=np.float32)
    return ((x - mean) / std).transpose(2, 0, 1)
