import numpy as np
import pytest

from mhxy_trade.imaging import locate_exact
from mhxy_trade.winapi import LiveGame


def test_locate_exact_finds_shifted_patch():
    rng = np.random.default_rng(0)
    img = rng.integers(0, 255, (200, 200, 3), dtype=np.uint8)
    patch = img[50:90, 60:120].copy()
    assert locate_exact(img, patch, around=(58, 48), radius=5) == (60, 50)


def test_locate_exact_returns_none_when_absent_or_out_of_radius():
    rng = np.random.default_rng(1)
    img = rng.integers(0, 255, (200, 200, 3), dtype=np.uint8)
    patch = img[50:90, 60:120].copy()
    assert locate_exact(img, patch, around=(10, 10), radius=3) is None
    patch[0, 0] ^= 1
    assert locate_exact(img, patch, around=(60, 50), radius=2) is None


def test_type_digits_rejects_non_digits():
    with pytest.raises(ValueError):
        LiveGame.validate_digits("12a")
