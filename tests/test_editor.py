"""Tests for applying structured edits and rendering diffs."""

import pytest

from otto.editor import EditError, apply_edits, render_diff


def test_create_new_file(tmp_path):
    payload = {
        "summary": "add a module",
        "done": True,
        "edits": [{"path": "pkg/mod.py", "action": "create", "contents": "x = 1\n"}],
    }
    result = apply_edits(tmp_path, payload)
    assert result.done is True
    assert (tmp_path / "pkg" / "mod.py").read_text() == "x = 1\n"
    assert result.applied[0].before is None
    assert result.applied[0].after == "x = 1\n"


def test_overwrite_existing_file(tmp_path):
    target = tmp_path / "a.txt"
    target.write_text("old\n")
    payload = {
        "summary": "rewrite",
        "done": True,
        "edits": [{"path": "a.txt", "action": "create", "contents": "new\n"}],
    }
    result = apply_edits(tmp_path, payload)
    assert target.read_text() == "new\n"
    assert result.applied[0].before == "old\n"


def test_delete_file(tmp_path):
    target = tmp_path / "gone.txt"
    target.write_text("bye\n")
    payload = {"summary": "remove", "done": True,
               "edits": [{"path": "gone.txt", "action": "delete"}]}
    apply_edits(tmp_path, payload)
    assert not target.exists()


def test_rejects_path_traversal(tmp_path):
    payload = {"summary": "evil", "done": True,
               "edits": [{"path": "../escape.txt", "action": "create", "contents": "x"}]}
    with pytest.raises(EditError):
        apply_edits(tmp_path, payload)
    assert not (tmp_path.parent / "escape.txt").exists()


def test_rejects_absolute_path(tmp_path):
    payload = {"summary": "evil", "done": True,
               "edits": [{"path": "/tmp/otto_escape.txt", "action": "create", "contents": "x"}]}
    with pytest.raises(EditError):
        apply_edits(tmp_path, payload)


def test_create_missing_contents_errors(tmp_path):
    payload = {"summary": "bad", "done": True,
               "edits": [{"path": "a.txt", "action": "create"}]}
    with pytest.raises(EditError):
        apply_edits(tmp_path, payload)


def test_render_diff_for_modification(tmp_path):
    target = tmp_path / "a.py"
    target.write_text("a = 1\n")
    result = apply_edits(tmp_path, {
        "summary": "", "done": True,
        "edits": [{"path": "a.py", "action": "create", "contents": "a = 2\n"}],
    })
    diff = render_diff(result.applied)
    assert "-a = 1" in diff
    assert "+a = 2" in diff
