# @file_purpose pytest setup for lynx_blocks: temporary LYNX_BLOCKS_DB per test, package dir on sys.path
# @keywords conftest pytest fixture LYNX_BLOCKS_DB tmp_path sys.path lynx_blocks tests
import sys
from pathlib import Path

import pytest

# make pure-logic modules importable as top-level modules (e.g. `import block_id`)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture(autouse=True)
def lynx_blocks_db(tmp_path, monkeypatch):
    """Point LYNX_BLOCKS_DB at a temporary file so tests never touch the machine-wide database."""
    db = tmp_path / "lynx_blocks.db"
    monkeypatch.setenv("LYNX_BLOCKS_DB", str(db))
    return db
