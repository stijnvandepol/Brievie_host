"""Whether a path is a mount point, without looking inside it.

`os.path.ismount` compares the path with `path/..`, which needs search permission on the
folder itself: the scan share is closed to every uid but intake's group, so the api (which
only asks whether there is a scan folder) would always be told no. This compares the
path's device with its parent's, which needs permission on the parent only.

Pure standard library: imported by `brievie.settings` and by `apps.installer.entry`.
"""

import os
import stat


def is_mount_point(path: str) -> bool:
    """True when `path` is a directory on another file system than its parent; False when it
    is missing, a link, not a directory or cannot be looked at."""
    try:
        own = os.lstat(path)
        parent = os.lstat(os.path.dirname(os.path.abspath(path)) or "/")
    except (OSError, ValueError):
        return False
    if not stat.S_ISDIR(own.st_mode):
        return False
    return own.st_dev != parent.st_dev
