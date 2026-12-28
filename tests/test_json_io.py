from __future__ import annotations

import errno
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

import cja_auto_sdr.core.json_io as json_io
from cja_auto_sdr.core.json_io import (
    write_json_atomic,
    write_json_atomic_compatible,
    write_text_atomic_compatible,
)
from tests.os_fake import fake_os

_SKIP_PERMISSION_SEMANTICS = os.name == "nt" or getattr(os, "geteuid", lambda: -1)() == 0


class _StringOnlyValue:
    def __str__(self) -> str:
        return "serialized-via-default"


def _near_name_max_path(tmp_path: Path, suffix: str) -> Path:
    if not hasattr(os, "pathconf"):
        pytest.skip("requires os.pathconf support")
    name_max = os.pathconf(str(tmp_path), "PC_NAME_MAX")
    if name_max <= len(suffix) + 1:
        pytest.skip("filesystem name limit too small for test fixture")
    stem = "a" * (name_max - len(suffix) - 1)
    return tmp_path / f"{stem}{suffix}"


def _set_test_xattr(path: Path, *, value: bytes = b"cja-auto-sdr") -> tuple[str, bytes]:
    if not all(hasattr(os, attr) for attr in ("setxattr", "getxattr", "listxattr")):
        pytest.skip("requires xattr support")

    name = "user.cja_auto_sdr"
    try:
        os.setxattr(path, name, value)
    except OSError as exc:
        pytest.skip(f"xattrs unsupported on test filesystem: {exc}")
    return name, value


def _ls_acl_text(path: Path) -> str:
    return subprocess.check_output(["ls", "-le", str(path)], text=True)


def test_write_json_atomic_supports_default_sort_keys_and_trailing_newline(tmp_path):
    output_path = tmp_path / "payload.json"

    write_json_atomic(
        output_path,
        {
            "z_key": _StringOnlyValue(),
            "a_key": 1,
        },
        sort_keys=True,
        trailing_newline=True,
        default=str,
    )

    raw_text = output_path.read_text(encoding="utf-8")

    assert raw_text.endswith("\n")
    assert raw_text.index('"a_key"') < raw_text.index('"z_key"')
    assert json.loads(raw_text) == {
        "a_key": 1,
        "z_key": "serialized-via-default",
    }


@pytest.mark.skipif(not hasattr(os, "fchmod"), reason="requires os.fchmod support")
def test_write_json_atomic_applies_explicit_file_mode(tmp_path):
    output_path = tmp_path / "secret.json"

    write_json_atomic(output_path, {"token": "value"}, file_mode=0o600)

    assert Path(output_path).exists()
    assert stat.S_IMODE(output_path.stat().st_mode) == 0o600


@pytest.mark.skipif(_SKIP_PERMISSION_SEMANTICS, reason="requires POSIX non-root permission semantics")
def test_write_json_atomic_default_mode_is_owner_only(tmp_path):
    output_path = tmp_path / "cache.json"
    before = os.umask(0o022)
    try:
        write_json_atomic(output_path, {"key": "value"})
    finally:
        os.umask(before)

    assert stat.S_IMODE(output_path.stat().st_mode) == 0o600


@pytest.mark.skipif(_SKIP_PERMISSION_SEMANTICS, reason="requires POSIX non-root permission semantics")
def test_write_json_atomic_default_mode_replaces_wider_existing_file(tmp_path):
    output_path = tmp_path / "cache.json"
    before = os.umask(0o022)
    try:
        # Under umask 022, the old default created this file with mode 0644.
        output_path.write_text("{}", encoding="utf-8")
        assert stat.S_IMODE(output_path.stat().st_mode) == 0o644

        write_json_atomic(output_path, {"key": "value"})
    finally:
        os.umask(before)

    assert stat.S_IMODE(output_path.stat().st_mode) == 0o600
    assert json.loads(output_path.read_text(encoding="utf-8")) == {"key": "value"}


@pytest.mark.skipif(_SKIP_PERMISSION_SEMANTICS, reason="requires POSIX non-root permission semantics")
def test_write_json_atomic_default_mode_still_honours_narrower_umask(tmp_path):
    output_path = tmp_path / "cache.json"
    before = os.umask(0o277)
    try:
        write_json_atomic(output_path, {"key": "value"})
    finally:
        os.umask(before)

    assert stat.S_IMODE(output_path.stat().st_mode) == 0o400


# ---------------------------------------------------------------------------
# Coverage gap tests (moved from test_small_gap_coverage.py)
# ---------------------------------------------------------------------------


def test_json_io_fsync_directory_suppresses_best_effort_errors(tmp_path) -> None:
    with patch.object(*fake_os(json_io, open=Mock(side_effect=OSError(errno.EPERM, "no dir fsync")))):
        assert json_io._fsync_directory(tmp_path) is None


def test_json_io_fsync_directory_reraises_unexpected_errors(tmp_path) -> None:
    with (
        patch.object(*fake_os(json_io, open=Mock(side_effect=OSError(errno.ENOENT, "missing")))),
        pytest.raises(OSError, match="missing"),
    ):
        json_io._fsync_directory(tmp_path)


def test_write_json_atomic_closes_fd_when_fdopen_fails(tmp_path) -> None:
    output_path = tmp_path / "payload.json"

    mock_close = Mock()
    fakes = {"open": Mock(return_value=123), "fdopen": Mock(side_effect=OSError("fdopen boom")), "close": mock_close}
    with (
        patch.object(*fake_os(json_io, **fakes)),
        pytest.raises(OSError, match="fdopen boom"),
    ):
        json_io.write_json_atomic(output_path, {"key": "value"})

    mock_close.assert_called_with(123)


# ---------------------------------------------------------------------------
# Compatibility-preserving atomic helpers (v3.5.7)
# ---------------------------------------------------------------------------


class TestWriteJsonAtomicCompatible:
    """Tests for write_json_atomic_compatible."""

    def test_trailing_newline_by_default(self, tmp_path):
        out = tmp_path / "out.json"
        write_json_atomic_compatible(out, {"key": "value"})
        raw = out.read_text(encoding="utf-8")
        assert raw.endswith("\n")
        assert json.loads(raw) == {"key": "value"}

    def test_no_trailing_newline_when_disabled(self, tmp_path):
        out = tmp_path / "out.json"
        write_json_atomic_compatible(out, {"a": 1}, trailing_newline=False)
        raw = out.read_text(encoding="utf-8")
        assert not raw.endswith("\n")

    def test_supports_default_and_sort_keys(self, tmp_path):
        out = tmp_path / "sorted.json"
        write_json_atomic_compatible(
            out,
            {
                "z_key": _StringOnlyValue(),
                "a_key": 1,
            },
            sort_keys=True,
            default=str,
        )

        raw = out.read_text(encoding="utf-8")
        assert raw.endswith("\n")
        assert raw.index('"a_key"') < raw.index('"z_key"')
        assert json.loads(raw) == {
            "a_key": 1,
            "z_key": "serialized-via-default",
        }

    def test_near_name_max_path_uses_short_temp_name(self, tmp_path):
        out = _near_name_max_path(tmp_path, ".json")

        write_json_atomic_compatible(out, {"ok": True})

        assert json.loads(out.read_text(encoding="utf-8")) == {"ok": True}

    def test_follows_existing_symlink(self, tmp_path):
        real_file = tmp_path / "real.json"
        real_file.write_text("{}", encoding="utf-8")
        link = tmp_path / "link.json"
        link.symlink_to(real_file)

        write_json_atomic_compatible(link, {"via": "symlink"})

        assert link.is_symlink()
        assert json.loads(real_file.read_text(encoding="utf-8")) == {"via": "symlink"}

    def test_preserves_existing_file_mode_on_overwrite(self, tmp_path):
        out = tmp_path / "out.json"
        out.write_text("{}", encoding="utf-8")
        # A new file never gets the execute bit, so this mode shows that the old file was kept.
        os.chmod(out, 0o700)

        write_json_atomic_compatible(out, {"updated": True})

        assert stat.S_IMODE(out.stat().st_mode) == 0o700

    @pytest.mark.skipif(not hasattr(os, "link"), reason="requires hard-link support")
    def test_hard_linked_overwrite_preserves_existing_inode(self, tmp_path):
        out = tmp_path / "out.json"
        alias = tmp_path / "latest.json"
        out.write_text('{"old": true}\n', encoding="utf-8")
        os.link(out, alias)
        inode_before = out.stat().st_ino

        write_json_atomic_compatible(out, {"updated": True})

        assert out.stat().st_ino == inode_before
        assert alias.stat().st_ino == inode_before
        assert json.loads(alias.read_text(encoding="utf-8")) == {"updated": True}

    def test_xattr_bearing_file_preserves_existing_inode_and_xattrs(self, tmp_path):
        out = tmp_path / "tagged.json"
        out.write_text('{"old": true}\n', encoding="utf-8")
        attr_name, attr_value = _set_test_xattr(out)
        inode_before = out.stat().st_ino

        write_json_atomic_compatible(out, {"updated": True})
        assert out.stat().st_ino == inode_before
        assert os.getxattr(out, attr_name) == attr_value
        assert json.loads(out.read_text(encoding="utf-8")) == {"updated": True}

    @pytest.mark.skipif(sys.platform != "darwin", reason="requires macOS ACL support")
    def test_acl_bearing_file_preserves_existing_inode_and_acl(self, tmp_path):
        out = tmp_path / "acl.json"
        out.write_text('{"old": true}\n', encoding="utf-8")
        user = subprocess.check_output(["id", "-un"], text=True).strip()
        acl_entry = f"user:{user} allow read"
        result = subprocess.run(["chmod", "+a", acl_entry, str(out)], capture_output=True, text=True)
        if result.returncode != 0:
            pytest.skip(f"chmod +a unsupported in test environment: {result.stderr.strip()}")
        inode_before = out.stat().st_ino
        before_acl = _ls_acl_text(out)

        write_json_atomic_compatible(out, {"updated": True})

        after_acl = _ls_acl_text(out)
        assert out.stat().st_ino == inode_before
        assert "allow read" in before_acl
        assert "allow read" in after_acl
        assert json.loads(out.read_text(encoding="utf-8")) == {"updated": True}

    def test_explicit_file_mode_overrides_existing(self, tmp_path):
        out = tmp_path / "out.json"
        out.write_text("{}", encoding="utf-8")
        os.chmod(out, 0o700)

        write_json_atomic_compatible(out, {"secret": True}, file_mode=0o600)

        assert stat.S_IMODE(out.stat().st_mode) == 0o600

    def test_new_file_honours_umask(self, tmp_path):
        out = tmp_path / "new.json"
        write_json_atomic_compatible(out, {"new": True})
        assert out.exists()
        # File should exist with umask-driven permissions (not hardcoded)
        mode = stat.S_IMODE(out.stat().st_mode)
        assert mode & 0o600 == 0o600  # owner rw at minimum

    @pytest.mark.skipif(_SKIP_PERMISSION_SEMANTICS, reason="requires POSIX non-root permission semantics")
    def test_new_file_explicit_file_mode_via_atomic_replace(self, tmp_path):
        # New (non-existent) target in a writable dir takes the atomic-replace
        # path; an explicit file_mode chmods the staged temp before replace.
        out = tmp_path / "new-secret.json"

        write_json_atomic_compatible(out, {"secret": True}, file_mode=0o600)

        assert json.loads(out.read_text(encoding="utf-8")) == {"secret": True}
        assert stat.S_IMODE(out.stat().st_mode) == 0o600

    def test_new_file_falls_back_to_direct_write_without_atomic_replace(self, tmp_path):
        # When the destination directory cannot accept temp-file creation and
        # replace, a new target is written directly instead.
        out = tmp_path / "fallback.json"

        with patch.object(json_io, "_directory_supports_atomic_replace", return_value=False):
            result = write_json_atomic_compatible(out, {"fallback": True})

        assert result == out
        assert json.loads(out.read_text(encoding="utf-8")) == {"fallback": True}
        assert list(tmp_path.glob(".*tmp")) == []

    @pytest.mark.skipif(_SKIP_PERMISSION_SEMANTICS, reason="requires POSIX non-root permission semantics")
    def test_read_only_existing_file_matches_open_permissions(self, tmp_path):
        out = tmp_path / "readonly.json"
        out.write_text("{}", encoding="utf-8")
        os.chmod(out, 0o400)

        with pytest.raises(PermissionError):
            write_json_atomic_compatible(out, {"blocked": True})

        assert out.read_text(encoding="utf-8") == "{}"

    def test_broken_symlink_does_not_create_missing_target_parent(self, tmp_path):
        links_dir = tmp_path / "links"
        links_dir.mkdir()
        link = links_dir / "out.json"
        link.symlink_to("../missing/out.json")

        with pytest.raises(FileNotFoundError):
            write_json_atomic_compatible(link, {"blocked": True})

        assert link.is_symlink()
        assert not (tmp_path / "missing").exists()

    def test_symlink_to_missing_target_creates_resolved_file(self, tmp_path):
        target_dir = tmp_path / "target"
        target_dir.mkdir()
        target = target_dir / "created.json"
        link = tmp_path / "link.json"
        link.symlink_to(target)

        write_json_atomic_compatible(link, {"created": True})

        assert link.is_symlink()
        assert json.loads(target.read_text(encoding="utf-8")) == {"created": True}

    @pytest.mark.skipif(_SKIP_PERMISSION_SEMANTICS, reason="requires POSIX non-root permission semantics")
    def test_non_writable_directory_preserves_existing_overwrite_behavior(self, tmp_path):
        out_dir = tmp_path / "output"
        out_dir.mkdir()
        out = out_dir / "report.json"
        out.write_text('{"old": true}', encoding="utf-8")

        os.chmod(out_dir, 0o500)
        try:
            write_json_atomic_compatible(out, {"new": True})
        finally:
            os.chmod(out_dir, 0o700)

        assert json.loads(out.read_text(encoding="utf-8")) == {"new": True}

    def test_serialization_error_leaves_existing_file_untouched(self, tmp_path):
        target = tmp_path / "out.json"
        target.write_text('{"keep": true}')
        with pytest.raises(TypeError):
            write_json_atomic_compatible(target, {"bad": object()})
        assert json.loads(target.read_text()) == {"keep": True}
        assert list(tmp_path.glob(".*tmp")) == []

    def test_output_bytes_identical_to_json_dump(self, tmp_path):
        payload = {"a": [1, 2.5, None, "é"], "b": {"nested": True}}
        write_json_atomic(tmp_path / "x.json", payload, indent=2, ensure_ascii=False, trailing_newline=True)
        assert (tmp_path / "x.json").read_text(encoding="utf-8") == (
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
        )

    def test_temp_cleanup_on_failure(self, tmp_path):
        out = tmp_path / "fail.json"
        with (
            patch("cja_auto_sdr.core.json_io.os.fsync", side_effect=OSError("disk full")),
            pytest.raises(OSError, match="disk full"),
        ):
            write_json_atomic_compatible(out, {"ok": True})

        # No temp files should remain
        remaining = list(tmp_path.glob(".*tmp"))
        assert remaining == []

    def test_atomic_create_replace_failure_cleans_up_temp_file(self, tmp_path):
        out = tmp_path / "create-fail.json"
        with (
            patch("cja_auto_sdr.core.json_io.os.replace", side_effect=PermissionError(errno.EPERM, "replace denied")),
            pytest.raises(PermissionError, match="replace denied"),
        ):
            write_json_atomic_compatible(out, {"created": True})

        assert not out.exists()
        assert list(tmp_path.glob(".*tmp")) == []

    def test_ensure_ascii_matches_json_dump_default(self, tmp_path):
        out = tmp_path / "unicode.json"
        write_json_atomic_compatible(out, {"name": "\u00e9l\u00e8ve"})
        raw = out.read_text(encoding="utf-8")
        assert "\\u00e9l\\u00e8ve" in raw

    def test_ensure_ascii_false_when_requested(self, tmp_path):
        out = tmp_path / "unicode.json"
        write_json_atomic_compatible(out, {"name": "\u00e9l\u00e8ve"}, ensure_ascii=False)
        raw = out.read_text(encoding="utf-8")
        assert "\u00e9l\u00e8ve" in raw


class TestWriteTextAtomicCompatible:
    """Tests for write_text_atomic_compatible."""

    def test_writes_text_content(self, tmp_path):
        out = tmp_path / "out.html"
        write_text_atomic_compatible(out, "<html>hello</html>")
        assert out.read_text(encoding="utf-8") == "<html>hello</html>"

    def test_near_name_max_path_uses_short_temp_name(self, tmp_path):
        out = _near_name_max_path(tmp_path, ".md")

        write_text_atomic_compatible(out, "ok")

        assert out.read_text(encoding="utf-8") == "ok"

    def test_follows_existing_symlink(self, tmp_path):
        real_file = tmp_path / "real.md"
        real_file.write_text("old", encoding="utf-8")
        link = tmp_path / "link.md"
        link.symlink_to(real_file)

        write_text_atomic_compatible(link, "new content")

        assert link.is_symlink()
        assert real_file.read_text(encoding="utf-8") == "new content"

    def test_preserves_existing_file_mode_on_overwrite(self, tmp_path):
        out = tmp_path / "out.md"
        out.write_text("old", encoding="utf-8")
        # A new file never gets the execute bit, so this mode shows that the old file was kept.
        os.chmod(out, 0o700)

        write_text_atomic_compatible(out, "new")

        assert stat.S_IMODE(out.stat().st_mode) == 0o700

    @pytest.mark.skipif(not hasattr(os, "link"), reason="requires hard-link support")
    def test_hard_linked_overwrite_preserves_existing_inode(self, tmp_path):
        out = tmp_path / "out.md"
        alias = tmp_path / "latest.md"
        out.write_text("old", encoding="utf-8")
        os.link(out, alias)
        inode_before = out.stat().st_ino

        write_text_atomic_compatible(out, "new")

        assert out.stat().st_ino == inode_before
        assert alias.stat().st_ino == inode_before
        assert alias.read_text(encoding="utf-8") == "new"

    def test_xattr_bearing_file_preserves_existing_inode_and_xattrs(self, tmp_path):
        out = tmp_path / "tagged.md"
        out.write_text("old", encoding="utf-8")
        attr_name, attr_value = _set_test_xattr(out)
        inode_before = out.stat().st_ino

        write_text_atomic_compatible(out, "new")
        assert out.stat().st_ino == inode_before
        assert os.getxattr(out, attr_name) == attr_value
        assert out.read_text(encoding="utf-8") == "new"

    def test_explicit_file_mode_overrides_existing(self, tmp_path):
        out = tmp_path / "out.md"
        out.write_text("old", encoding="utf-8")
        os.chmod(out, 0o700)

        write_text_atomic_compatible(out, "secret", file_mode=0o600)

        assert stat.S_IMODE(out.stat().st_mode) == 0o600

    def test_temp_cleanup_on_failure(self, tmp_path):
        out = tmp_path / "fail.txt"
        with (
            patch("cja_auto_sdr.core.json_io.os.fsync", side_effect=OSError("disk full")),
            pytest.raises(OSError, match="disk full"),
        ):
            write_text_atomic_compatible(out, "content")

        remaining = list(tmp_path.glob(".*tmp"))
        assert remaining == []

    @pytest.mark.skipif(_SKIP_PERMISSION_SEMANTICS, reason="requires POSIX non-root permission semantics")
    def test_non_writable_directory_preserves_existing_overwrite_behavior(self, tmp_path):
        out_dir = tmp_path / "output"
        out_dir.mkdir()
        out = out_dir / "report.md"
        out.write_text("old", encoding="utf-8")

        os.chmod(out_dir, 0o500)
        try:
            write_text_atomic_compatible(out, "new content")
        finally:
            os.chmod(out_dir, 0o700)

        assert out.read_text(encoding="utf-8") == "new content"


class TestJsonIoUnsearchableParent:
    def test_directory_supports_atomic_replace_false(self, unsearchable_dir):
        from cja_auto_sdr.core.json_io import _directory_supports_atomic_replace

        assert _directory_supports_atomic_replace(unsearchable_dir / "sub") is False

    def test_target_exists_for_compatible_write_false(self, unsearchable_dir):
        from cja_auto_sdr.core.json_io import _target_exists_for_compatible_write

        target = unsearchable_dir / "out.json"
        assert _target_exists_for_compatible_write(target, target) is False

    def test_resolve_dest_returns_target_and_parent(self, unsearchable_dir):
        from cja_auto_sdr.core.json_io import _resolve_dest

        target = unsearchable_dir / "out.json"
        assert _resolve_dest(target) == (target, unsearchable_dir)

    def test_reject_symlink_destination_does_not_raise(self, unsearchable_dir):
        from cja_auto_sdr.core.json_io import _reject_symlink_destination

        assert _reject_symlink_destination(unsearchable_dir / "out.json") is None
