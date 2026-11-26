import numpy as np

from mhxy_trade.imaging import paste
from mhxy_trade.layout import CLIENT_SIZE
from mhxy_trade.model import Rect


def test_fixture_frame_is_client_size(fixture_frame):
    w, h = CLIENT_SIZE
    assert fixture_frame(1).shape == (h, w, 3)


def test_fixture_raw_is_full_screenshot(fixture_raw):
    assert fixture_raw(1).shape == (831, 1036, 3)


def test_rect_crop_and_paste():
    img = np.zeros((10, 10, 3), np.uint8); r = Rect(2, 3, 4, 5)
    assert r.crop(img).shape == (5, 4, 3) and r.center() == (4, 5)
    paste(img, r, np.full((5, 4, 3), 7, np.uint8))
    assert img[3, 2].tolist() == [7, 7, 7] and img[2, 2].tolist() == [0, 0, 0]
