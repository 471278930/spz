"""Start the window: ``python -m mhxy_trade.gui`` (or the packaged exe; PyInstaller cannot bundle a module named __main__, so tools/gui_entry.py imports this one).  Data lives next to the program."""
from __future__ import annotations

import sys
from pathlib import Path


def base_dir() -> Path:
    """The folder holding data/ and logs/: next to the exe when packaged, the working directory otherwise."""
    return Path(sys.executable).parent if getattr(sys, "frozen", False) else Path.cwd()


def selftest(out: Path) -> bool:
    """Load everything the packaged program needs and write the verdict to ``out`` (a windowed exe has no console)."""
    lines, ok = [], True

    def step(name, fn):
        nonlocal ok
        out.write_text("\n".join(lines) + f"\n正在：{name}\n", encoding="utf-8")    # survives a native crash
        try:
            lines.append(f"通过  {name}：{fn()}")
        except Exception as exc:  # noqa: BLE001
            ok = False
            lines.append(f"失败  {name}：{type(exc).__name__}: {exc}")

    def assets():
        from mhxy_trade.assets import load_assets
        from mhxy_trade.server import SERVERS, use_server
        from mhxy_trade.storage_assets import load_storage_assets
        parts = []
        for server in SERVERS:
            with use_server(server):
                trade = load_assets()
                storage = load_storage_assets()
                parts.append(f"{server}：交易 {trade.title_band.shape[1]}x{trade.title_band.shape[0]}、"
                             f"存仓 {storage.warehouse_title.shape[1]}x{storage.warehouse_title.shape[0]}")
        return "；".join(parts)

    def ort():
        import onnxruntime
        return onnxruntime.__version__

    def ort_session():
        import glob
        import onnxruntime
        import rapidocr_onnxruntime
        model = sorted(glob.glob(str(Path(rapidocr_onnxruntime.__file__).parent / "models" / "*.onnx")))[0]
        onnxruntime.InferenceSession(model, providers=["CPUExecutionProvider"])
        return Path(model).name

    def ocr():
        import numpy as np
        import cv2
        from mhxy_trade.textread import _rapid_engine
        img = np.full((60, 260, 3), 255, np.uint8)
        cv2.putText(img, "ABC 123", (10, 42), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 0, 0), 2)
        return repr(_rapid_engine()(img))

    def glyphs():
        import numpy as np
        from mhxy_trade.glyphtext import cells_of
        return f"{len(cells_of(np.zeros((170, 314, 3), np.uint8)))} 个字"

    def controller():
        import openpyxl  # noqa: F401
        from .controller import Controller
        c = Controller(out.parent / "selftest-data")
        return f"{len(c.goods.goods())} 个货物"

    for name, fn in (("资源图片", assets), ("onnxruntime 导入", ort), ("onnx 模型加载", ort_session), ("OCR 模型", ocr), ("逐字模板", glyphs), ("控制层", controller)):
        step(name, fn)
    out.write_text("\n".join(lines) + ("\n全部通过\n" if ok else "\n有失败\n"), encoding="utf-8")
    return ok


def main() -> None:
    if getattr(sys, "frozen", False):
        import faulthandler
        # a windowed exe has no console: a native crash leaves its Python stack in crash.log instead
        faulthandler.enable(open(base_dir() / "crash.log", "w", encoding="utf-8"))
    if "--selftest" in sys.argv:
        raise SystemExit(0 if selftest(base_dir() / "selftest.txt") else 1)
    from .app import App
    from .controller import Controller
    App(Controller(base_dir())).mainloop()


if __name__ == "__main__":
    main()
