from __future__ import annotations

import numpy as np
from PIL import Image as PILImage

from .model import Image, Rect


def load_png(path) -> Image:
    with PILImage.open(path) as im:
        return np.array(im.convert("RGB"), dtype=np.uint8)


def save_png(img: Image, path) -> None:
    PILImage.fromarray(np.ascontiguousarray(img, dtype=np.uint8), "RGB").save(path)


def paste(img: Image, rect: Rect, patch: Image) -> None:
    """In-place paste of patch at rect's top-left."""
    img[rect.y:rect.y + rect.h, rect.x:rect.x + rect.w] = patch


def locate_exact(img: Image, patch: Image, around: tuple[int, int], radius: int) -> tuple[int, int] | None:
    """Top-left (x, y) within around±radius where patch matches img pixel-for-pixel, else None."""
    ph, pw = patch.shape[:2]
    ih, iw = img.shape[:2]
    ax, ay = around
    for y in range(max(0, ay - radius), min(ih - ph, ay + radius) + 1):
        for x in range(max(0, ax - radius), min(iw - pw, ax + radius) + 1):
            if np.array_equal(img[y:y + ph, x:x + pw], patch):
                return (x, y)
    return None
