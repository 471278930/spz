"""Turn crops taken from the live game into templates, refusing anything ambiguous.

The operator sees these functions only through ``python -m mhxy_trade enroll ...``.  Every
refusal raises :class:`EnrollError` with a Chinese message, because the operator is a game
player, not a programmer.  Nothing is written unless the crop really is what the operator says
it is: an empty slot/row, a blank number box or an absent tooltip is an error, never a silently
stored template.
"""
from __future__ import annotations

import re
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import numpy as np

from .aiming import all_cursor_lost, describe_aim_attempts
from .assets import load_assets
from .digits import (Font, MAX_GLYPH_HEIGHT, MAX_GLYPH_WIDTH, MIN_GLYPH_HEIGHT,
                     MIN_GLYPH_WIDTH, confirmed_valley_segments, glyph_matches,
                     implausible_glyph_index, oversized_glyph_index, segment_count,
                     segment_glyphs, segments_for_enrollment, trim_carets,
                     valley_split_count)
from .hovering import read_hover
from .imaging import save_png
from .layout import park_point, slot_rect
from .model import Clock, Game, Image, Rect
from .pricebook import PriceBook
from .templates import DuplicateIcon, TemplateStore
from .tooltip import DEFAULT_LINES, text_mask, variant_signature
from .ui_state import trade_window_present

_HOVER_POLL_S = 0.05
_BAD_FILENAME = re.compile(r'[\\/:*?"<>|]')


class EnrollError(Exception):
    """The crop cannot be enrolled as the operator asked (Chinese message for the CLI)."""


class _SystemClock:
    def now(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


def _stdin_confirm(input_fn: Callable[[str], str]) -> Callable[[str], bool]:
    """Ask the operator a yes/no question on stdin; anything but y/yes/是 is a refusal."""
    def confirm(prompt: str) -> bool:
        try:
            answer = input_fn(prompt)
        except (EOFError, OSError):
            return False
        return answer.strip().lower() in {"y", "yes", "是"}

    return confirm


def _same(a: Image, b: Image) -> bool:
    return a.shape == b.shape and np.array_equal(a, b)


def enroll_item(icon: Image, store: TemplateStore, book: PriceBook, name: str) -> None:
    """Enrol one item's icon pixels under ``name``."""
    if _same(icon, load_assets().empty_slot):
        raise EnrollError("这个物品格是空的，没有可录入的图标（请让对方先放上物品）")
    try:
        store.add_icon(name, icon)
    except DuplicateIcon as exc:
        message = f"同图标不同名：这张图标已经录入为“{exc.existing}”"
        if book.item_mode(exc.existing) != "悬停":
            message += "。请在价格表里把它改为悬停，再分别录入各个变体"
        raise EnrollError(message) from exc


def enroll_summon(row: Image, store: TemplateStore, book: PriceBook, name: str) -> None:
    """Enrol one summon row's text pixels under ``name``."""
    if _same(row, load_assets().empty_summon_row):
        raise EnrollError("这行召唤兽是空的，没有可录入的名称（请让对方先放上召唤兽）")
    store.add_summon(name, row)


def _poll_capture(capture: Callable[[], Image], text: str, clock: Clock,
                  settle_s: float, step_timeout_s: float) -> tuple[Image, Image | None]:
    """Poll box captures and return ``(last capture, first valley-split fallback)``.

    A capture whose zero-gap segment count equals ``len(text)`` is caret-free and unmerged, so it
    is accepted at once (the first such capture wins) without prompting.  Captures where glyphs
    touch (fewer segments than characters) but a valley split yields exactly ``len(text)`` parts
    are remembered as ``fallback`` for the confirmation flow.  Extra ink (a caret or noise, i.e.
    more segments than characters) is never merged away by a fallback: such a "split" would
    compress the caret into a digit.  Polling uses only the injected clock and stops once
    ``step_timeout_s`` has elapsed; a non-positive ``settle_s`` still advances a fake clock by a
    minimal amount so the loop cannot spin forever.
    """
    pause = settle_s if settle_s > 0 else 0.001
    deadline = clock.now() + step_timeout_s
    fallback: Image | None = None
    while True:
        box = capture()
        count = segment_count(box)
        if count == len(text):
            return box, None
        if (fallback is None and count < len(text)
                and valley_split_count(box, len(text)) == len(text)):
            fallback = box
        if clock.now() >= deadline:
            return box, fallback
        clock.sleep(pause)


def validate_digits_text(text: str) -> None:
    """Refuse anything but a non-empty run of 0-9 before any game input is sent."""
    if not text or any(ch not in "0123456789" for ch in text):
        raise EnrollError(f"只能录入 0-9 的数字（收到 {text!r}）")


def _shape_list(box: Image) -> str:
    """The zero-gap segment sizes of ``box`` as a ``height×width`` list (Chinese separator)."""
    shapes = [segment.shape[:2] for segment in segment_glyphs(box)]
    return "、".join(f"{height}×{width}" for height, width in shapes) if shapes else "无"


def _diagnostic_note(box: Image | None, font: Font, text: str,
                     diag_dir: Path | None) -> str:
    """Evidence appended to a silver enrolment failure: segment shapes, bounds and a saved crop.

    The crop is saved as ``<diag_dir>/enroll-<ts>-<font>-<text>.png`` when a directory is given.
    A failed save is swallowed: it must never replace the real refusal with an I/O error.
    """
    if box is None:
        return ""
    note = (f"（字形尺寸（高×宽）：{_shape_list(box)}；"
            f"限制：宽<{MIN_GLYPH_WIDTH} 或高<{MIN_GLYPH_HEIGHT} 为太小，"
            f"宽>{MAX_GLYPH_WIDTH} 或高>{MAX_GLYPH_HEIGHT} 为太大")
    if diag_dir is not None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        path = Path(diag_dir) / f"enroll-{stamp}-{font}-{text}.png"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            save_png(box, path)
        except Exception:  # noqa: BLE001 - the diagnostic must never mask the real refusal
            pass
        note += f"，诊断截图 {path}"
    return note + "）"


def enroll_digits(box: Image | Callable[[], Image], store: TemplateStore, font: Font, text: str,
                  confirm: Callable[[str], bool] | None = None,
                  input_fn: Callable[[str], str] | None = None, *,
                  clock: Clock | None = None, settle_s: float = 0.0,
                  step_timeout_s: float = 5.0, diag_dir: Path | None = None) -> None:
    """Enrol the glyphs in a quantity/silver box.

    ``box`` may be a crop or a ``capture`` callable that returns a fresh crop.  A blinking text
    caret makes some captures show one extra segment (or a merged last glyph); with a callable we
    poll every ``settle_s`` of injected-clock time, up to ``step_timeout_s``, and use the first
    capture whose zero-gap segment count equals ``len(text)``.  Only when no capture is clean but
    valley splitting would yield ``len(text)`` parts do we fall back to the confirmation gate.

    Segment first: the count must equal ``len(text)`` and every character must be 0-9, so a
    wrong sample writes nothing at all (``TemplateStore.add_glyph`` saves immediately).  When
    zero-gap segmentation found fewer segments than ``text`` has characters (glyphs touch), the
    valley split is only accepted after ``confirm`` says yes; without a ``confirm`` this asks on
    stdin, and a refusal writes nothing.  Clean single/gap-segmented samples never prompt.  A
    segment too small to be a digit (a caret sliver or noise) is refused by position.

    Digits already enrolled are read back by shape before anything is written, except the
    target: the last character of ``text`` is the glyph being (re-)enrolled, so it may overwrite
    a polluted template.  Every earlier digit (and any position sharing the target character) is
    still verified, which catches a caret that merged a suffix into the text.  A digit not yet in
    the store is allowed to be new.  When a silver enrolment fails and ``diag_dir`` is given, the
    last captured box is saved there and its shapes plus the configured bounds are appended to
    the Chinese message.
    """
    validate_digits_text(text)
    if confirm is None:
        confirm = _stdin_confirm(input_fn or input)
    last_box: Image | None = box if not callable(box) else None
    try:
        try:
            if callable(box):
                last, fallback = _poll_capture(box, text, clock or _SystemClock(),
                                               settle_s, step_timeout_s)
                last_box = last
                if segment_count(last) == len(text):
                    segments = segments_for_enrollment(last, text, confirm)
                elif fallback is not None:
                    segments = confirmed_valley_segments(
                        fallback, text, segment_count(fallback), confirm)
                else:
                    segments = segments_for_enrollment(last, text, confirm)
            else:
                segments = segments_for_enrollment(box, text, confirm)
        except ValueError as exc:
            raise EnrollError(str(exc)) from exc
        # A caret glued to the digit makes one over-tall segment; trim it before the size guards
        # and before anything is stored, exactly as read_number does.
        segments = trim_carets(segments, store, font)
        if not segments:
            raise EnrollError("这个框里现在是空的，没有数字可以录入")
        implausible = implausible_glyph_index(segments)
        if implausible is not None:
            height, width = segments[implausible].shape[:2]
            raise EnrollError(
                f"第 {implausible + 1} 个字形只有 {width}×{height} 像素，太小，可能是输入光标"
                "或噪点，不是数字；没有录入任何字模"
            )
        oversized = oversized_glyph_index(segments)
        if oversized is not None:
            height, width = segments[oversized].shape[:2]
            raise EnrollError(
                f"第 {oversized + 1} 个字形有 {width}×{height} 像素，太大，可能是数字粘连在一起"
                "或输入光标粘在数字上，不是单个数字；没有录入任何字模"
            )
        if len(segments) != len(text):
            raise EnrollError(
                f"框里有 {len(segments)} 个字形，但文字“{text}”是 {len(text)} 个字符；"
                "没有录入任何字模"
            )

        # Within one call, never let one glyph be stored under two different digits: a typo like
        # "--text 122" against a box showing "123" would otherwise silently replace 2's glyph.
        # A repeated character is fine (e.g. "100") as long as all its segments are identical.
        for i in range(len(segments)):
            for j in range(i + 1, len(segments)):
                if (text[i] != text[j] and segments[i].shape == segments[j].shape
                        and np.array_equal(segments[i], segments[j])):
                    raise EnrollError(
                        f"第 {i + 1} 个和第 {j + 1} 个字形像素完全相同，却要分别录成"
                        f"“{text[i]}”和“{text[j]}”；没有录入任何字模"
                    )
        for ch in dict.fromkeys(text):
            positions = [i for i, other in enumerate(text) if other == ch]
            if len(positions) < 2:
                continue
            first = segments[positions[0]]
            if any(segments[i].shape != first.shape or not np.array_equal(segments[i], first)
                   for i in positions[1:]):
                raise EnrollError(
                    f"文字“{text}”里数字“{ch}”出现了多次，但对应的字形像素不一致；"
                    "没有录入任何字模"
                )

        known = store.glyphs(font)
        # Read back only the context digits: the last character is the target being enrolled,
        # so its glyph may overwrite whatever is stored (a polluted template must be fixable).
        # Positions sharing the target character are excluded too; every other already-enrolled
        # digit must still look like its template, which catches mid-text insertion/merging.
        target = text[-1]
        for i, ch in enumerate(text):
            if ch == target:
                continue
            if ch in known and not glyph_matches(segments[i], known[ch]):
                raise EnrollError(
                    f"第 {i + 1} 个字形与已录入的数字“{ch}”形状不一致，"
                    "可能是输入光标把数字插进了中间或数字粘连；没有录入任何字模"
                )
        # Check every glyph for a conflict before writing any of them.
        for ch, segment in zip(text, segments):
            for other, existing in known.items():
                if other != ch and existing.shape == segment.shape and np.array_equal(existing, segment):
                    raise EnrollError(
                        f"字模“{ch}”与已录入的字模“{other}”像素完全相同，无法区分；没有录入任何字模"
                    )
        for ch, segment in zip(text, segments):
            try:
                store.add_glyph(font, ch, segment)
            except ValueError as exc:  # pragma: no cover - the pre-check above should catch everything
                raise EnrollError(f"录入字模“{ch}”失败：{exc}") from exc
    except EnrollError as exc:
        if font == "silver":
            try:
                note = _diagnostic_note(last_box, font, text, diag_dir)
            except Exception:  # noqa: BLE001 - diagnostics must never mask the real refusal
                note = ""
            if note:
                raise EnrollError(f"{exc}{note}") from exc
        raise


def capture_tooltip(game: Game, aimer, store: TemplateStore, slot: int, item: str,
                    lines: tuple[int, ...], clock: Clock, settle_s: float, step_timeout_s: float) -> Image:
    """Aim the cursor tip into other-side slot ``slot`` and return its tooltip box (a copy).

    The hover is aimed (``hovering.read_hover``) and guarded like a click: the game window must be in
    front and the trade window on screen before every capture and move.  Raises ``EnrollError`` when no
    tooltip could be read safely; nothing is stored here.
    """
    def capture() -> Image | None:
        if not game.window_ok():
            return None
        frame = game.capture()
        return frame if trade_window_present(frame) else None

    def park() -> bool:
        if capture() is None:
            return False
        game.move_to(*park_point())
        return True

    def move(x: int, y: int) -> bool:
        if capture() is None:
            return False
        game.move_path_to(x, y)
        return True

    result = read_hover(game, aimer, store, slot, item, lines, capture=capture, park=park, move=move,
                        clock=clock, settle_s=settle_s,
                        poll_s=_HOVER_POLL_S, timeout_s=step_timeout_s)
    if result.refused:
        raise EnrollError("录入过程中交易窗口不在最前或已关闭；没有录入任何内容")
    if all_cursor_lost(result.attempts):
        raise EnrollError("找不到游戏光标，没能把光标对准物品格；没有录入任何内容。"
                          + describe_aim_attempts(result.attempts))
    box = result.tooltip
    if box is None:
        raise EnrollError(
            "鼠标停在物品格上后没有出现悬停提示（提示可能被遮挡，或游戏窗口不在前台）；"
            + describe_aim_attempts(result.attempts)
        )
    return box


def enroll_variant(game: Game, store: TemplateStore, book: PriceBook, item: str, variant: str,
                   slot: int, out_dir: Path, *, aimer, clock: Clock | None = None,
                   settle_s: float = 0.0, step_timeout_s: float = 5.0,
                   lines: tuple[int, ...] = DEFAULT_LINES, replace: bool = False) -> Path:
    """Hover an item slot, capture its tooltip and store the variant signature.

    The slot's icon is checked against the enrolled icon for ``item`` *before* hovering, so a
    wrong slot can never store a signature under the wrong name.  The hover itself is aimed
    (``hovering.read_hover``): the game's cursor tip, not the OS pointer, decides what is hovered, and
    a tip in the neighbouring slot would store that slot's tooltip under this name.  Nothing is
    stored unless the tip was measured inside the slot after the tooltip was read.  The tooltip crop
    is saved as ``<out_dir>/<item>-<variant>.png`` and its path is returned so the CLI can ask the
    operator to check it.  Re-enrolling an existing variant with different text means the tooltip
    pixels are unstable; a signature already used by another variant of the item is a mislabelling.
    ``replace=True`` is the operator saying the old signature is stale (the comparison rules changed):
    it overwrites the same variant, but never takes another variant's signature.
    """
    if book.item_mode(item) != "悬停":
        raise EnrollError(f"价格表里“{item}”的识别方式不是悬停，不能录入悬停变体")
    if variant not in book.variants(item):
        raise EnrollError(f"变体“{variant}”不在价格表里“{item}”的变体列中，请先填进价格表")
    if slot not in (0, 1, 2):
        raise EnrollError("物品格编号必须是 0、1 或 2")
    if not store.has_icon(item):
        raise EnrollError(f"模板库里还没有“{item}”的图标模板，请先运行 enroll item 录入图标")

    clock = clock or _SystemClock()
    # Park first and prove the slot really holds `item` before hovering: a wrong slot would
    # otherwise store the wrong variant under this name and later pay the wrong price.  Give
    # the hover glow time to fade first, exactly as the reader does after every move.
    game.move_to(*park_point())
    clock.sleep(settle_s if settle_s > 0 else 0.001)
    parked_frame = game.capture()
    if not game.window_ok() or not trade_window_present(parked_frame):
        raise EnrollError("录入过程中交易窗口不在最前或已关闭；没有录入任何内容")
    slot_crop = slot_rect("other", slot).crop(parked_frame)
    if store.match_icon(slot_crop) != [item]:
        raise EnrollError(
            f"第 {slot} 格显示的图标不是“{item}”的已录入图标，请确认对方放对了物品；"
            "没有录入任何内容"
        )

    box = capture_tooltip(game, aimer, store, slot, item, lines, clock, settle_s, step_timeout_s)

    try:
        signature = variant_signature(text_mask(box, Rect(0, 0, box.shape[1], box.shape[0])), lines)
    except ValueError as exc:
        raise EnrollError(f"悬停提示里没有可用来比对的文字（{exc}）") from exc

    matched = store.match_variant(item, signature)
    if matched is not None and matched != variant:
        raise EnrollError(
            f"这段提示文字已经录入为“{item}”的变体“{matched}”，不能再录成“{variant}”；"
            "没有录入任何内容"
        )
    if variant in store.variants(item) and matched != variant and not replace:
        raise EnrollError(
            f"“{item}”的变体“{variant}”已经录入过，但这次提示文字不同（提示文字不稳定），"
            "没有覆盖旧模板（确定旧模板作废时，加 --replace 重新录入）"
        )
    try:
        store.add_variant(item, variant, signature)
    except ValueError as exc:
        raise EnrollError(f"悬停提示文字与“{item}”已录入的其他变体完全相同：{exc}") from exc

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    image_path = out_dir / f"{_safe(item)}-{_safe(variant)}.png"
    save_png(box.copy(), image_path)
    return image_path


def _safe(name: str) -> str:
    """Keep user-supplied names usable as Windows file names."""
    return _BAD_FILENAME.sub("_", name).strip() or "_"
