"""Start another copy of this program, detached from the terminal."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from . import config


def spawn(*args: str) -> subprocess.Popen:
    # -P: without it Python would first import from the current folder, whatever is in there.
    argv = [sys.executable, "-P", "-m", "dictation_polish", *args]
    kwargs: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
                    "env": config.child_env()}
    if sys.platform == "win32":
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        if pythonw.exists():
            argv[0] = str(pythonw)
        kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(argv, **kwargs)
