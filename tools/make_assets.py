"""Draws all pictures of docs/assets: ``pip install -e ".[assets]"``, then ``python tools/make_assets.py``.

The GIFs take about a minute. ``gifsicle`` makes them smaller when it is installed.
"""

from __future__ import annotations

import animations
import pictures

if __name__ == "__main__":
    pictures.main()
    animations.main()
