"""Tests for test-command detection and execution."""

import json

from otto.testrunner import detect_test_command, run_tests


def test_detect_pytest_from_pyproject(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n")
    assert detect_test_command(tmp_path) == "pytest -q"


def test_detect_pytest_from_test_file(tmp_path):
    (tmp_path / "test_thing.py").write_text("def test_x():\n    assert True\n")
    assert detect_test_command(tmp_path) == "pytest -q"


def test_detect_npm_test(tmp_path):
    (tmp_path / "package.json").write_text(
        json.dumps({"name": "x", "scripts": {"test": "jest"}})
    )
    assert detect_test_command(tmp_path) == "npm test --silent"


def test_detect_npm_without_test_script_returns_none(tmp_path):
    (tmp_path / "package.json").write_text(json.dumps({"name": "x", "scripts": {"build": "tsc"}}))
    assert detect_test_command(tmp_path) is None


def test_detect_go(tmp_path):
    (tmp_path / "go.mod").write_text("module example.com/x\n")
    assert detect_test_command(tmp_path) == "go test ./..."


def test_detect_none(tmp_path):
    (tmp_path / "data.txt").write_text("nothing here\n")
    assert detect_test_command(tmp_path) is None


def test_run_passing_command(tmp_path):
    result = run_tests(tmp_path, "python3 -c \"print('ok')\"")
    assert result.passed
    assert "ok" in result.output


def test_run_failing_command(tmp_path):
    result = run_tests(tmp_path, "python3 -c \"import sys; sys.exit(2)\"")
    assert not result.passed
    assert result.returncode == 2


def test_run_missing_command(tmp_path):
    result = run_tests(tmp_path, "this-command-does-not-exist-xyz")
    assert not result.passed
    assert result.returncode == 127
