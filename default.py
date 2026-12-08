"""Kodi entry point of the script and the plugin source (``xbmc.python.*`` extension points).

Only puts ``resources/lib`` on ``sys.path`` and hands over to ``picturelib.entry``, where all the
logic lives (tasks T006).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "resources", "lib"))

from picturelib.entry import run_default  # noqa: E402  (needs the sys.path entry above)

run_default()
