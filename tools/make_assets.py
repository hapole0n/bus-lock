"""Draws all pictures of docs/assets: ``pip install -e ".[assets]"``, then ``python tools/make_assets.py``.

The films take a few minutes. ``gifsicle`` makes the GIF smaller when it is installed.
"""

from __future__ import annotations

import animations
import pictures

if __name__ == "__main__":
    pictures.main()
    animations.main()
