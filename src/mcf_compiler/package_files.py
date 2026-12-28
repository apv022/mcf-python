"""Resolution of package paths, asset references, and links in rich content."""

from __future__ import annotations

import re
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import unquote

from .package_reader import valid_package_path
from .references import markdown_references

EXTERNAL = re.compile(r"^(?:https?:|youtube:|mailto:|#)", re.IGNORECASE)


class FileError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def path_fault(path: str) -> FileError | None:
    """Why a string is not a package path (Section 5.2), or None."""
    if valid_package_path(path):
        return None
    code = "MCF_PATH_TRAVERSAL" if ".." in path.split("/") else "MCF_PATH_INVALID"
    return FileError(code, f'Invalid package path "{path}".')


class PackageFiles:
    """The files of one package. Without a root, every file is missing."""

    def __init__(self, root: Path | None, assets: Any = None) -> None:
        self.root = root.resolve() if root is not None else None
        self.assets = {
            asset["id"]: asset.get("source")
            for asset in (assets if isinstance(assets, list) else [])
            if isinstance(asset, dict) and isinstance(asset.get("id"), str)
        }

    def path(self, relative: str, *, directory: bool = False) -> Path:
        """The file or directory at a package path. Raises `FileError`."""
        fault = path_fault(relative)
        if fault is not None:
            raise fault
        return self._existing(PurePosixPath(relative), relative, directory)

    def target(self, target: str) -> Path:
        """The file of a package path or an `asset:ID`. Raises `FileError`."""
        if not target.startswith("asset:"):
            return self.path(target)
        source = self.assets.get(target.removeprefix("asset:"))
        if not isinstance(source, str):
            message = f'Asset reference "{target}" does not resolve.'
            raise FileError("MCF_ASSET_REFERENCE_UNRESOLVED", message)
        return self.path(source)

    def link(self, reference: str, containing_file: str) -> Path:
        """The file that a link in rich content of `containing_file` names. Raises `FileError`."""
        if reference.startswith("asset:"):
            return self.target(reference)
        decoded = unquote(reference)
        if "\\" in decoded or "\0" in decoded or decoded.startswith("/"):
            raise FileError("MCF_PATH_INVALID", f'Invalid content path "{decoded}".')
        parts = list(PurePosixPath(containing_file).parent.parts)
        for part in decoded.split("/"):
            if part == "..":
                if not parts:
                    message = f"The content path leaves the package: {decoded}"
                    raise FileError("MCF_PATH_TRAVERSAL", message)
                parts.pop()
            elif part not in {"", "."}:
                parts.append(part)
        path = PurePosixPath(*parts)
        try:
            return self._existing(path, decoded, False)
        except FileError:
            # A link may also name a place within a file.
            name = re.split(r"[#?]", path.name)[0]
            if name in {"", path.name}:
                raise
            return self._existing(path.with_name(name), decoded, False)

    def _existing(self, path: PurePosixPath, shown: str, directory: bool) -> Path:
        kind = "directory" if directory else "file"
        missing = FileError("MCF_FILE_MISSING", f"The referenced {kind} does not exist: {shown}")
        if self.root is None:
            raise missing
        candidate = self.root.joinpath(*path.parts)
        try:
            resolved = candidate.resolve(strict=True)
            found = resolved.is_dir() if directory else resolved.is_file()
        except (OSError, ValueError) as error:
            raise missing from error
        if not found or not resolved.is_relative_to(self.root):
            raise missing
        return candidate

    def rich_faults(self, source: str, file: str) -> list[FileError]:
        """Links, images, and media of rich content in `file` that do not resolve."""
        faults: list[FileError] = []
        if "[" not in source and "<" not in source:
            return faults
        for reference in markdown_references(source):
            if not EXTERNAL.match(reference):
                try:
                    self.link(reference, file)
                except FileError as error:
                    faults.append(error)
        return faults
