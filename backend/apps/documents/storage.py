"""Where document files live. Behind an interface: a disk now, S3-compatible later."""

import os
import tempfile
from pathlib import Path, PurePosixPath
from typing import Protocol

from django.conf import settings

from apps.installer import ownership


class DocumentStorage(Protocol):
    def write(self, path: str, data: bytes) -> None: ...
    def read(self, path: str) -> bytes: ...
    def delete(self, path: str) -> None: ...


class FileSystemStorage:
    """Files under one root directory. Callers pass relative paths with `/`."""

    def __init__(
        self, root: Path, *, file_mode: int | None = None, dir_mode: int | None = None
    ) -> None:
        """`file_mode` and `dir_mode`: what new files and directories get (None: `0600`
        files, directories by the umask)."""
        self.root = root
        self.file_mode = file_mode
        self.dir_mode = dir_mode

    def write(self, path: str, data: bytes) -> None:
        target = self._resolve(path)
        self._make_directories(target.parent)
        # Write next to the target and rename: a crash never leaves half a file.
        fd, temp_name = tempfile.mkstemp(dir=target.parent, prefix=".tmp-")
        try:
            if self.file_mode is not None:
                os.fchmod(fd, self.file_mode)
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            os.replace(temp_name, target)
        except BaseException:
            Path(temp_name).unlink(missing_ok=True)
            raise

    def read(self, path: str) -> bytes:
        return self._resolve(path).read_bytes()

    def delete(self, path: str) -> None:
        self._resolve(path).unlink(missing_ok=True)

    def _make_directories(self, directory: Path) -> None:
        if self.dir_mode is None:
            directory.mkdir(parents=True, exist_ok=True)
            return
        missing: list[Path] = []
        while not directory.exists():
            missing.append(directory)
            directory = directory.parent
        for made in reversed(missing):
            try:
                os.mkdir(made, self.dir_mode)
            except FileExistsError:
                continue  # another process made it; its maker set the mode
            # mkdir applies the umask and may drop the setgid bit: set the mode itself.
            handle = os.open(made, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fchmod(handle, self.dir_mode)
            finally:
                os.close(handle)

    def _resolve(self, path: str) -> Path:
        parts = PurePosixPath(path).parts
        if not parts or path.startswith("/") or any(part in ("..", ".") for part in parts):
            raise ValueError(f"Not a storage path: {path!r}")
        return self.root.joinpath(*parts)


def default_storage() -> DocumentStorage:
    file_mode, dir_mode = ownership.document_modes(str(settings.BRIEVIE_LAYOUT))
    return FileSystemStorage(
        Path(settings.BRIEVIE_STORAGE_ROOT), file_mode=file_mode, dir_mode=dir_mode
    )
