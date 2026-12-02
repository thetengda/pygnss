"""Integrate optional, locally downloaded archive data with the offline test suite."""

import json
import os
from pathlib import Path

import pytest

DATA = Path(__file__).resolve().parent / "data"
ARCHIVES = DATA / "archives"
ENVIRONMENT = {
    "GNSSIO_IGS_FIXTURES": "igs",
    "PYGNSS_ANTEX_FIXTURES": "antenna",
    "PYGNSS_AUDIT_INPUT": "igs",
    "PYGNSS_AUX_DATA": "aux",
    "PYGNSS_IONEX_FIXTURES": "igs",
    "PYGNSS_RINEX_ARCHIVE": "rinex",
    "PYGNSS_RINEX_LEGACY": "legacy",
    "PYGNSS_SINEX_SATELLITES": "igs/igs_satellite_metadata.snx",
    "PYGNSS_SINEX_TEST_DATA": "igs",
}


def pytest_addoption(parser):
    """Expose a strict local archive profile, without network access during pytest."""
    parser.addoption("--real-data", action="store_true", help="Require every archive fixture.")


def pytest_configure(config):
    """Activate complete legacy fixture groups or fail on missing strict inputs."""
    rows = json.loads((DATA / "manifest.json").read_text(encoding="utf-8"))
    missing = {row["path"] for row in rows if not (ARCHIVES / row["path"]).is_file()}
    if config.getoption("--real-data") and missing:
        raise pytest.UsageError(
            "Run python tests/data/fetch.py first. Missing archive fixtures:\n"
            + "\n".join(sorted(missing))
        )
    incomplete = {path.split("/")[0] for path in missing}
    for key, name in ENVIRONMENT.items():
        if name.split("/")[0] not in incomplete and (ARCHIVES / name).exists():
            os.environ.setdefault(key, str(ARCHIVES / name))


@pytest.fixture
def archived():
    """Open a named local real-data fixture or explain how to fetch it."""
    def locate(relative):
        sample = ARCHIVES / relative
        if not sample.is_file():
            pytest.skip(f"download {relative} with python tests/data/fetch.py")
        return sample
    return locate


def pytest_sessionfinish(session, exitstatus):
    """Do not allow optional dependencies or missing data to silently skip strict tests."""
    if not session.config.getoption("--real-data") or exitstatus:
        return
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    if reporter and reporter.stats.get("skipped"):
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
