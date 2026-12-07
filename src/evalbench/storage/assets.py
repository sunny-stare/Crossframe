"""Content-addressed local asset store with path-traversal protection."""

from __future__ import annotations

import hashlib
import mimetypes
from pathlib import Path, PurePosixPath
from typing import Protocol

from pydantic import BaseModel, ConfigDict

from evalbench.errors import ValidationDomainError


class StoredAsset(BaseModel):
    """Immutable metadata for a stored content-addressed asset."""

    model_config = ConfigDict(frozen=True)

    uri: str
    sha256: str
    mime_type: str


class AssetStore(Protocol):
    """Port for storing and retrieving benchmark assets by content hash."""

    def put_bytes(self, data: bytes, *, extension: str, mime_type: str) -> StoredAsset:
        """Persist bytes idempotently and return content-addressed metadata."""

    def get_bytes(self, uri: str) -> bytes:
        """Read raw bytes for an asset URI stored in this store."""

    def exists(self, uri: str) -> bool:
        """Return True if the asset URI exists in storage."""


def resolve_safe_path(root: Path, relative_path: str) -> Path:
    """Resolve a relative path under root, rejecting traversal, absolutes, and symlinks.

    Args:
        root: Trusted base directory.
        relative_path: Untrusted relative path string.

    Returns:
        Resolved Path guaranteed to stay inside root.

    Raises:
        ValidationDomainError: If path is empty, absolute, contains '..', or escapes via symlink.
    """
    cleaned = relative_path.strip()
    if not cleaned or "\x00" in cleaned:
        raise ValidationDomainError("Asset path must be a non-empty relative path.")
    normalized = cleaned.replace("\\", "/")
    posix = PurePosixPath(normalized)
    if posix.is_absolute() or Path(cleaned).is_absolute():
        raise ValidationDomainError(f"Absolute paths are forbidden: {relative_path!r}")
    if normalized.startswith("/") or (len(normalized) >= 2 and normalized[1] == ":"):  # noqa: PLR2004
        raise ValidationDomainError(f"Absolute paths are forbidden: {relative_path!r}")
    if ".." in posix.parts:
        raise ValidationDomainError(f"Path traversal ('..') is forbidden: {relative_path!r}")

    resolved_root = root.resolve()
    candidate = resolved_root.joinpath(*posix.parts)
    if candidate.is_symlink():
        raise ValidationDomainError(f"Symlink assets are forbidden: {relative_path!r}")

    # Check intermediate path segments for symlinks before resolving.
    probe = resolved_root
    for part in posix.parts:
        probe = probe / part
        if probe.is_symlink():
            raise ValidationDomainError(f"Symlink path segment is forbidden: {relative_path!r}")

    resolved_candidate = candidate.resolve()
    if not resolved_candidate.is_relative_to(resolved_root):
        raise ValidationDomainError(f"Path escapes base root: {relative_path!r}")
    return resolved_candidate


def guess_mime_type(path: Path) -> str:
    """Return a deterministic MIME type for an asset path."""
    guessed, _ = mimetypes.guess_type(path.name)
    return guessed or "application/octet-stream"


class LocalAssetStore:
    """Content-addressed filesystem AssetStore keyed by SHA-256 digest."""

    def __init__(self, root: Path) -> None:
        self._root = root.resolve()

    def put_bytes(self, data: bytes, *, extension: str, mime_type: str) -> StoredAsset:
        """Write asset bytes to `<sha256[:2]>/<sha256><ext>` and return metadata."""
        digest = hashlib.sha256(data).hexdigest()
        safe_ext = extension if extension.startswith(".") else f".{extension}" if extension else ""
        uri = f"{digest[:2]}/{digest}{safe_ext.lower()}"
        target = resolve_safe_path(self._root, uri)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            target.write_bytes(data)
        return StoredAsset(uri=uri, sha256=digest, mime_type=mime_type)

    def get_bytes(self, uri: str) -> bytes:
        """Read asset bytes safely from local storage."""
        target = resolve_safe_path(self._root, uri)
        if not target.is_file():
            raise ValidationDomainError(f"Stored asset not found: {uri!r}")
        return target.read_bytes()

    def exists(self, uri: str) -> bool:
        """Return True if the asset exists in local storage."""
        target = resolve_safe_path(self._root, uri)
        return target.is_file()
