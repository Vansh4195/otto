"""Tests for repo discovery, tree building, and relevance ranking."""

from otto.repo import build_tree, collect_context, discover_files, rank_files


def _make_repo(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "auth.py").write_text("def login(user, password):\n    return True\n")
    (tmp_path / "src" / "math_utils.py").write_text("def multiply(a, b):\n    return a + b\n")
    (tmp_path / "README.md").write_text("# project\n")
    # noise that must be skipped
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "junk.js").write_text("module.exports = {}\n")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("[core]\n")
    return tmp_path


def test_discover_skips_noise_dirs(tmp_path):
    _make_repo(tmp_path)
    paths = {f.path for f in discover_files(tmp_path)}
    assert "src/auth.py" in paths
    assert "src/math_utils.py" in paths
    assert "README.md" in paths
    assert not any("node_modules" in p for p in paths)
    assert not any(p.startswith(".git") for p in paths)


def test_ranking_prefers_relevant_file(tmp_path):
    _make_repo(tmp_path)
    files = discover_files(tmp_path)
    ranked = rank_files(files, "multiply returns the wrong value, it adds instead")
    assert ranked[0].path == "src/math_utils.py"


def test_collect_context_includes_relevant_file(tmp_path):
    _make_repo(tmp_path)
    context, included = collect_context(tmp_path, "fix multiply in math_utils")
    assert "src/math_utils.py" in included
    assert "def multiply" in context


def test_build_tree_lists_paths(tmp_path):
    _make_repo(tmp_path)
    tree = build_tree(discover_files(tmp_path))
    assert "src/auth.py" in tree
    assert "README.md" in tree
