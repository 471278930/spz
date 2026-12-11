"""PyInstaller entry point for the window (a script, because the packager cannot start ``-m``)."""
from mhxy_trade.gui.launcher import main

if __name__ == "__main__":
    main()
