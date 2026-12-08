# @file_purpose Checks the pytest setup itself: tests get a temporary LYNX_BLOCKS_DB, never the machine-wide database
# @keywords LYNX_BLOCKS_DB temporary database isolation fixture lynx_blocks_db machine-wide
import os
from pathlib import Path


def test_db_env_points_to_temp_file(lynx_blocks_db):
    assert os.environ["LYNX_BLOCKS_DB"] == str(lynx_blocks_db)
    assert Path(os.environ["LYNX_BLOCKS_DB"]).parent != Path.home() / ".local/share/lynx_blocks"
