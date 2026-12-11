# @file_purpose pytest setup for lynx_blocks: temporary LYNX_BLOCKS_DB per test, package dir on sys.path
# @keywords conftest pytest fixture LYNX_BLOCKS_DB tmp_path sys.path lynx_blocks tests
import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

# Tests that import Hermes must never touch a real Hermes home (not ~/.hermes, and not even the dev home, whose
# auth.json some Hermes code refreshes): a throw-away HERMES_HOME replaces whatever the command line gave, before any
# Hermes module is imported (this file is imported first).
_HERMES_HOME = tempfile.mkdtemp(prefix="lynx_blocks_test_home_")
os.environ["HERMES_HOME"] = _HERMES_HOME
atexit.register(shutil.rmtree, _HERMES_HOME, ignore_errors=True)

# make pure-logic modules importable as top-level modules (e.g. `import block_id`)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture(autouse=True)
def lynx_blocks_db(tmp_path, monkeypatch):
    """Use temporary database and missing config paths so tests never touch machine-wide Lynx Blocks state."""
    db = tmp_path / "lynx_blocks.db"
    monkeypatch.setenv("LYNX_BLOCKS_DB", str(db))
    monkeypatch.setenv("LYNX_BLOCKS_CONFIG", str(tmp_path / "lynx_blocks_config.yaml"))
    for name in ("LYNX_BLOCKS_VIEWER_HOST", "LYNX_BLOCKS_VIEWER_PORT", "LYNX_BLOCKS_VIEWER_ENABLED"):
        monkeypatch.delenv(name, raising=False)  # the machine's dashboard settings must not change the defaults tests expect
    return db
