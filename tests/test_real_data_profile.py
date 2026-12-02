"""Check the strict archive test profile without requiring the archive itself."""

import subprocess
import sys
from pathlib import Path
from shutil import copyfile

import pytest


@pytest.mark.parametrize(("case", "expected"), [
    ("pass", 0), ("skip", 1), ("collection_skip", 1), ("xfail", 0), ("fail", 1),
])
def test_strict_profile_exit_without_terminal(tmp_path, monkeypatch, case, expected):
    """A real skip fails strict runs independently of reporting; expected failures do not."""
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    copyfile(Path(__file__).with_name("conftest.py"), tmp_path / "conftest.py")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "manifest.json").write_text("[]", encoding="ascii")
    (tmp_path / "test_present.py").write_text("def test_present(): pass\n", encoding="ascii")
    test = {
        "pass": "def test_case(): pass",
        "skip": "def test_case(): pytest.skip('not available')",
        "collection_skip": "pytest.skip('not available', allow_module_level=True)",
        "xfail": "def test_case(): pytest.xfail('expected')",
        "fail": "def test_case(): assert False",
    }[case]
    (tmp_path / "test_case.py").write_text("import pytest\n" + test + "\n", encoding="ascii")
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "--real-data", "-p", "no:terminal", str(tmp_path)],
        cwd=tmp_path, capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == expected, result.stdout + result.stderr
