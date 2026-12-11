from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Protocol, Sequence

import numpy as np

Image = np.ndarray  # H x W x 3, uint8, RGB

Side = Literal["own", "other"]
View = Literal["items", "summons"]
SlotState = Literal["empty", "known", "unknown"]


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    def crop(self, img: Image) -> Image:
        return img[self.y:self.y + self.h, self.x:self.x + self.w]

    def center(self) -> tuple[int, int]:
        return (self.x + self.w // 2, self.y + self.h // 2)


@dataclass(frozen=True)
class ItemSlot:
    index: int
    state: SlotState
    name: str | None = None
    variant: str | None = None
    qty: int | None = None
    note: str = ""


@dataclass(frozen=True)
class SummonSlot:
    index: int
    state: SlotState
    name: str | None = None
    note: str = ""


@dataclass(frozen=True)
class TradeReading:
    items: tuple[ItemSlot, ...]
    summons: tuple[SummonSlot, ...]
    other_silver: int | None
    # keys like "item0", "summon1": raw crops of unreadable slots/rows, for logging
    unknown_crops: dict[str, Image] = field(default_factory=dict, compare=False, repr=False)
    own_summons_non_empty: bool = field(default=False, compare=False)
    # Clean parked other-side crops captured during reading; re-verified before silver/confirm/trade.
    offer_snapshot: tuple[Image, ...] | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class Decision:
    accept: bool
    total: int | None
    reasons: tuple[str, ...]


class Game(Protocol):
    def capture(self) -> Image: ...  # client area (see layout.CLIENT_SIZE)
    def move_to(self, x: int, y: int) -> None: ...
    def move_path_to(self, x: int, y: int) -> None: ...  # a paced walk onto the point
    def pointer_client(self) -> tuple[int, int]: ...  # the OS pointer, client coordinates
    def press(self) -> None: ...  # left button down and up right where the pointer is
    def right_press(self) -> None: ...  # right button down and up right where the pointer is
    def tap_keys(self, keys: Sequence[str]) -> None: ...  # press keys in order, release in reverse
    def type_digits(self, text: str) -> None: ...
    def press_backspaces(self, times: int) -> None: ...
    def clear_chat_text(self, times: int = 20) -> None: ...
    def input_chat_text(self, text: str) -> None: ...
    def submit_chat(self) -> None: ...
    def window_ok(self) -> bool: ...


class Clock(Protocol):
    def now(self) -> float: ...
    def sleep(self, s: float) -> None: ...
