"""Unit tests for content-addressed asset storage and path-traversal guards."""

from __future__ import annotations

from pathlib import Path

import pytest

from evalbench.errors import ValidationDomainError
from evalbench.storage.assets import LocalAssetStore, guess_mime_type, resolve_safe_path


def test_local_asset_store_put_get_deduplicates(tmp_path: Path) -> None:
    store = LocalAssetStore(tmp_path / "assets")
    payload = b"\x89PNG\r\n\x1a\nfake-png-bytes"

    first = store.put_bytes(payload, extension=".PNG", mime_type="image/png")
    second = store.put_bytes(payload, extension="png", mime_type="image/png")

    assert first == second
    assert first.uri.endswith(".png")
    assert store.exists(first.uri) is True
    assert store.get_bytes(first.uri) == payload


def test_local_asset_store_missing_asset_raises(tmp_path: Path) -> None:
    store = LocalAssetStore(tmp_path)
    assert store.exists("ab/missing.png") is False
    with pytest.raises(ValidationDomainError, match="Stored asset not found"):
        store.get_bytes("ab/missing.png")


@pytest.mark.parametrize(
    "bad_path",
    [
        "",
        "   ",
        "../secret.png",
        "assets/../../etc/passwd",
        "/etc/passwd",
        "C:\\Windows\\system32\\cmd.exe",
        "assets/bad\x00.png",
    ],
)
def test_resolve_safe_path_rejects_traversal_and_absolutes(tmp_path: Path, bad_path: str) -> None:
    with pytest.raises(ValidationDomainError):
        resolve_safe_path(tmp_path, bad_path)


def test_resolve_safe_path_rejects_symlink(tmp_path: Path) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    root = tmp_path / "bench"
    root.mkdir()
    link = root / "link.txt"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("Symlink creation requires elevated privileges on this Windows host")

    with pytest.raises(ValidationDomainError, match="Symlink"):
        resolve_safe_path(root, "link.txt")


def test_guess_mime_type() -> None:
    assert guess_mime_type(Path("chart.png")) == "image/png"
    assert guess_mime_type(Path("blob.unknownext99")) == "application/octet-stream"
