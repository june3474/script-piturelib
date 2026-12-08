"""Kodi entry point of the "PictureLib..." context menu item (``kodi.context.item``).

Only puts ``resources/lib`` on ``sys.path`` and hands over to ``picturelib.entry``, where all the
logic lives (tasks T006).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "resources", "lib"))

from picturelib.entry import run_context_library  # noqa: E402  (needs the sys.path entry above)

run_context_library()
