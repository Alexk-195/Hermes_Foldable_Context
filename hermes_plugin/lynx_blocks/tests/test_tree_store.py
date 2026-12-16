# @file_purpose Tests of tree_store: schema, WAL, block files, append-only guarantees, no content in the database, parallel threads and processes, broken blocks
# @keywords test_tree_store pytest Store register_leaves find_broken reserve mark_unused append-only trigger WAL busy_timeout parallel processes unique block ID read-only file no content in database blocks_dir_for migration legacy blocks folder per database
import os
import re
import sqlite3
import stat
import subprocess
import sys
import threading
from pathlib import Path

import pytest

import block_id
import tree_ops
import tree_store
from ops_parser import parse_ops
from tree_store import Leaf, Store, StoreError

PKG = Path(__file__).resolve().parent.parent
SECRET = "SECRETCONTENT-xyzzy-"


def make_store(lynx_blocks_db):
    return Store()


def test_open_uses_env_path_and_wal(lynx_blocks_db):
    s = Store()
    assert s.db_path == lynx_blocks_db and s.blocks_dir == lynx_blocks_db.parent / "lynx_blocks.blocks"
    assert s.blocks_dir.is_dir()
    assert s.conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert s.conn.execute("PRAGMA busy_timeout").fetchone()[0] == tree_store.BUSY_TIMEOUT_MS
    Store().close()  # opening twice is fine
    assert tree_store.db_path_from_env() == lynx_blocks_db


def test_default_path(monkeypatch):
    monkeypatch.delenv("LYNX_BLOCKS_DB")
    assert str(tree_store.db_path_from_env()).endswith(".local/share/lynx_blocks/lynx_blocks.db")


def test_register_leaves_files_and_ids(lynx_blocks_db):
    s = Store()
    a = s.register_leaf("S", "user", SECRET + "one", "uid-1")
    b, c = s.register_leaves("S", [Leaf("assistant", SECRET + "call", "uid-2"),
                                   Leaf("tool", SECRET + "result", "uid-3", pair_uid="uid-2")])
    assert (a, b, c) == (1, 2, 3)
    assert s.register_leaf("S", "user", "ignored", "uid-1") == a  # idempotent per message_uid
    assert s.frontier("S") == [1, 2, 3]
    f = s.block_path(a)
    assert f.name == block_id.encode(1) + ".md" and f.read_text() == SECRET + "one"
    assert stat.S_IMODE(f.stat().st_mode) == 0o444
    assert s.pair_group(b) == {b, c} == s.pair_group(c)
    assert s.pair_group(a) == {a}
    info = s.info(c)
    assert (info["kind"], info["role"], info["state"], info["pair_of"], info["size"]) == ("leaf", "tool", "visible", b, len(SECRET + "result"))
    assert s.info(99) is None
    r = s.render("S")
    assert [x.text for x in r] == ["[%s] %s" % (block_id.encode(i), SECRET + t) for i, t in ((1, "one"), (2, "call"), (3, "result"))]
    assert s.fill_chars("S") == sum(len(x.text) for x in r)
    assert not list(s.blocks_dir.glob("*.tmp*"))
    assert s.find_broken() == []
    assert s.op_log("S")[0]["code"] == "REG"


def test_database_has_no_content_and_files_only_content(lynx_blocks_db):
    s = Store()
    s.register_leaves("S", [Leaf("user", SECRET + str(i), "u%d" % i) for i in range(6)])
    tree_ops.apply_ops(s, "S", parse_ops("FLD B-1Y..B-3T short stub\nLOD B-1Y"))
    s.log_usage("S", 1, 10, 5, 5, 100)
    conn = sqlite3.connect(str(lynx_blocks_db))
    for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        for row in conn.execute("SELECT * FROM %s" % table):
            assert not any(isinstance(v, str) and SECRET in v for v in row), (table, row)
    conn.close()
    # (the stub text of an FLD line is part of the op log ``ops.raw``, which ticket 1010 requires; it is not content)
    for p in lynx_blocks_db.parent.glob("lynx_blocks.db*"):  # raw bytes, WAL file included
        assert SECRET.encode() not in p.read_bytes()
    files = sorted(s.blocks_dir.glob("*.md"))
    assert len(files) == 8  # 6 leaves, fold, loaded
    assert files[0].read_text().startswith(SECRET)
    for f in files:  # content only: leaf files are exactly the message text, no header
        if f.stem in (block_id.encode(i) for i in range(1, 7)):
            assert f.read_text() == SECRET + str(block_id.decode(f.stem) - 1)


@pytest.mark.parametrize("table", tree_store.TABLES)
def test_triggers_forbid_update_and_delete(lynx_blocks_db, table):
    s = Store()
    s.register_leaf("S", "user", "x", "u1")
    keep = s.register_leaf("S", "user", "y", "u2")
    tree_ops.apply_ops(s, "S", parse_ops("FLD B-1Y stub"))
    s.log_usage("S", 1, 1, 1, 1, 1)
    s.record_commit("S", 1, 3)
    s.add_notice("S", "notice", "turn_start", 1, 1, 1)
    tree_ops.apply_ops(s, "S", parse_ops("PRT %s" % block_id.encode(keep)))  # a row in table protections (ticket 1180)
    for sql in ("UPDATE %s SET rowid = rowid + 1000" % table, "DELETE FROM %s" % table):
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            s.conn.execute(sql)


def test_no_code_deletes_or_rewrites():
    for name in ("tree_store.py", "tree_schema.py", "tree_store_parts.py", "tree_ops.py", "tree_ops_base.py", "tree_ops_parts.py"):  # ticket 1260: split modules
        src = (PKG / name).read_text()
        assert not re.search(r"\bDELETE\s+FROM\b", src, re.I), name
        assert not re.search(r"\bUPDATE\s+\w+\s+SET\b", src, re.I), name
        assert not re.search(r"os\.(remove|unlink|replace)|shutil|rmtree|\.unlink\(|write_text|write_bytes", src), name
        assert not re.search(r"open\([^)]*[\"']w", src), name


def test_files_never_change(lynx_blocks_db):
    s = Store()
    s.register_leaves("S", [Leaf("user", "text %d" % i, "u%d" % i) for i in range(5)])
    before = {f: (f.read_bytes(), f.stat().st_mtime_ns) for f in s.blocks_dir.glob("*.md")}
    tree_ops.apply_ops(s, "S", parse_ops("FLD B-1Y..B-3T s\nDRP B-6M\nLOD B-2W"))
    for f, (data, mtime) in before.items():
        assert (f.read_bytes(), f.stat().st_mtime_ns) == (data, mtime)
        assert stat.S_IMODE(f.stat().st_mode) == 0o444
    with pytest.raises(StoreError):
        s.write_file(1, b"again")  # never overwrites
    assert s.block_path(1).read_text() == "text 0"


def test_parallel_writers_threads(lynx_blocks_db):
    Store().close()
    errors, results = [], []

    def work(n):
        try:
            s = Store()
            for i in range(15):
                results.append(s.register_leaf("T%d" % n, "user", "m%d-%d" % (n, i), "uid-%d-%d" % (n, i)))
            tree_ops.apply_ops(s, "T%d" % n, parse_ops("LOD %s" % block_id.encode(results[0])))
        except Exception as exc:  # e.g. database is locked
            errors.append(repr(exc))

    threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert len(results) == 120 and len(set(results)) == 120
    assert Store().find_broken() == []


CHILD = """
import sys
sys.path.insert(0, %r)
from tree_store import Store
n = sys.argv[1]
s = Store()
ids = [s.register_leaf("P" + n, "user", "m", "uid-%%s-%%d" %% (n, i)) for i in range(25)]
print(" ".join(map(str, ids)))
"""


def test_parallel_processes_get_distinct_ids(lynx_blocks_db):
    Store().close()
    procs = [subprocess.Popen([sys.executable, "-c", CHILD % str(PKG), str(n)], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True, env=dict(os.environ)) for n in range(4)]
    ids = []
    for p in procs:
        out, err = p.communicate(timeout=120)
        assert p.returncode == 0, err
        ids += [int(x) for x in out.split()]
    assert len(ids) == 100 and len(set(ids)) == 100
    s = Store()
    assert s.conn.execute("SELECT COUNT(*) FROM blocks").fetchone()[0] == 100
    assert len({block_id.encode(i) for i in ids}) == 100
    assert len(list(s.blocks_dir.glob("*.md"))) == 100


def test_reserved_but_unfinished_block_is_reported_broken_and_never_reused(lynx_blocks_db):
    s = Store()
    s.register_leaf("S", "user", "a", "u1")
    (n, _), = s.reserve("S", [("leaf", "user", "u2", None)])  # crash between step a and the file
    assert s.info(n) is None  # not a block yet
    assert s.find_broken() == [n]
    assert s.register_leaf("S", "user", "b", "u3") == n + 1  # number is not reused
    s.mark_unused([n])
    assert s.find_broken() == []
    s.block_path(1).chmod(0o644)
    s.block_path(1).unlink()  # a file lost behind our back
    assert s.find_broken() == [1]


def test_failed_call_marks_numbers_unused_and_rolls_back(lynx_blocks_db):
    s = Store()
    s.register_leaves("S", [Leaf("user", "t%d" % i, "u%d" % i) for i in range(3)])
    before_ops = len(s.op_log("S"))
    in_the_way = s.block_path(5)  # next call reserves 4 (fold), 5 (loaded) ...
    in_the_way.write_text("orphan from a crash")
    with pytest.raises(StoreError):
        tree_ops.apply_ops(s, "S", parse_ops("FLD B-1Y,B-2W stub\nLOD B-1Y"))
    assert s.frontier("S") == [1, 2, 3] and len(s.op_log("S")) == before_ops
    assert s.find_broken() == []  # 4 and 5 are marked unused, not broken
    assert in_the_way.read_text() == "orphan from a crash"  # never overwritten
    res = tree_ops.apply_ops(s, "S", parse_ops("FLD B-1Y,B-2W stub"))
    assert res[0].status == "applied" and res[0].new_block == 6  # fresh numbers


def test_reserve_commits_before_file_is_written(lynx_blocks_db, monkeypatch):
    """Step order a, b, c: when the file is written the row is committed and visible to another connection."""
    s = Store()
    seen = []
    orig = Store.write_file

    def spy(self, bid, data):
        other = sqlite3.connect(str(lynx_blocks_db))
        seen.append(other.execute("SELECT COUNT(*) FROM blocks WHERE id = ?", (bid,)).fetchone()[0])
        seen.append(other.execute("SELECT COUNT(*) FROM block_files WHERE block_id = ?", (bid,)).fetchone()[0])
        other.close()
        orig(self, bid, data)

    monkeypatch.setattr(Store, "write_file", spy)
    s.register_leaf("S", "user", "x", "u1")
    assert seen == [1, 0]  # row committed, block_files row (step c) not yet


def test_usage_count_per_session(lynx_blocks_db):
    store = make_store(lynx_blocks_db)
    store.log_usage("A", 1, 10, 0, 0, 5)
    store.log_usage("A", 2, 12, 1, 2, 6)
    store.log_usage("B", 1, 1, 0, 0, 1)
    assert store.usage_count("A") == 2 and store.usage_count("B") == 1 and store.usage_count("C") == 0


def test_commits_and_last_usage(lynx_blocks_db):
    s = Store()
    assert s.last_commit("S") == 0 and s.last_usage("S") is None
    s.record_commit("S", 7, 12)
    s.record_commit("S", 9, 10)
    s.record_commit("T", 3, 1)
    assert s.last_commit("S") == 9 and s.last_commit("T") == 3
    s.log_usage("S", 1, 100, 10, 5, 400)
    s.log_usage("S", 2, 200, 20, 5, 800)
    assert s.last_usage("S")["prompt_tokens"] == 200 and s.last_usage("T") is None


def test_old_global_uid_index_is_dropped_on_open(lynx_blocks_db):
    """A database made before ticket 1016 had a unique index on message_uid alone; opening it removes that index."""
    s = Store()
    s.conn.execute("CREATE UNIQUE INDEX blocks_message_uid ON blocks (message_uid) WHERE message_uid IS NOT NULL")
    s.close()
    s = Store()
    s.register_leaf("A", "user", "x", "same-uid")
    s.register_leaf("B", "user", "x", "same-uid")
    assert s.frontier("A") != s.frontier("B")


def test_old_usage_table_gets_the_1017_columns(lynx_blocks_db):
    old = sqlite3.connect(str(lynx_blocks_db))
    old.execute("CREATE TABLE usage (id INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT NOT NULL, api_call INTEGER, "
                "prompt_tokens INTEGER, cache_read_tokens INTEGER, cache_write_tokens INTEGER, rendered_size INTEGER, "
                "created_at REAL NOT NULL)")
    old.execute("INSERT INTO usage (session, api_call, prompt_tokens, created_at) VALUES ('S', 1, 5, 1.0)")
    old.commit()
    old.close()
    s = Store()
    s.log_usage("S", 2, 7, 0, 0, 10, window_tokens=1000, op_id=3, source="sum")
    assert s.last_usage("S")["prompt_tokens"] == 5 and s.last_usage("S")["source"] == "main"  # old row, default source
    assert s.last_window("S") == 1000


def test_line_range_is_stored_on_the_edge_and_an_older_database_gets_the_columns(tmp_path):
    """Ticket 1020: ``loaded_from`` edges carry the line range (append-only columns); an edges table from before gets them."""
    db = tmp_path / "old.db"
    old = sqlite3.connect(str(db))
    old.execute("CREATE TABLE edges (id INTEGER PRIMARY KEY AUTOINCREMENT, from_block INTEGER NOT NULL, to_block INTEGER NOT NULL, "
                "kind TEXT NOT NULL, position INTEGER NOT NULL, op_id INTEGER)")
    old.close()
    s = Store(db)
    assert {"line_from", "line_to", "line_total"} <= {r["name"] for r in s.conn.execute("PRAGMA table_info(edges)")}
    leaf = s.register_leaf("S", "tool", "\n".join("l%d" % n for n in range(1, 11)), "t1")
    s.register_leaf("S", "user", "x", "u1")
    tree_ops.apply_ops(s, "S", parse_ops("FLD %s stub" % block_id.encode(leaf)))
    res, = tree_ops.apply_ops(s, "S", parse_ops("LOD %s:2-4" % block_id.encode(leaf)))
    assert s.loaded_edges(leaf) == [(res.new_block, 2, 4, 10)] and s.line_ranges(res.new_block) == [(leaf, 2, 4, 10)]
    assert s.render_lines(leaf, 9, 10) == "[LOD %s:9-10 of 10] l9\nl10" % block_id.encode(leaf)
    assert tree_store.split_lines("a\nb\n") == ["a", "b"] and tree_store.split_lines("") == [""]
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        s.conn.execute("UPDATE edges SET line_from = 1")


def _block_file(directory, bid):
    return directory / ("%s.md" % block_id.encode(bid))


def _make_legacy(tmp_path, names):
    """Create databases with one leaf each, then move their per-database folders into one shared legacy blocks/."""
    legacy = tmp_path / "blocks"
    legacy.mkdir()
    ids = {}
    for name in names:
        db = tmp_path / ("%s.db" % name)
        s = Store(db)
        ids[name] = s.register_leaf("S", "user", "content-of-%s" % name, "uid-%s" % name)
        s.close()
        for f in (tmp_path / ("%s.blocks" % name)).iterdir():
            os.replace(f, legacy / f.name)
        (tmp_path / ("%s.blocks" % name)).rmdir()
    return ids


def test_blocks_dir_is_per_database(tmp_path):
    s1 = Store(tmp_path / "one.db")
    s2 = Store(tmp_path / "two.db")
    assert s1.blocks_dir == tmp_path / "one.blocks"
    assert s2.blocks_dir == tmp_path / "two.blocks"
    assert s1.blocks_dir != s2.blocks_dir
    s1.close()
    s2.close()


def test_migration_copies_only_own_files_and_keeps_legacy(tmp_path):
    # one.db owns ids 1..3, two.db owns id 1 (fresh databases collide on row numbers, which is the bug being fixed)
    s1 = Store(tmp_path / "one.db")
    ids1 = [s1.register_leaf("S", "user", "content-%d" % n, "uid-1-%d" % n) for n in (1, 2, 3)]
    s1.close()
    s2 = Store(tmp_path / "two.db")
    ids2 = s2.register_leaf("S", "user", "content-of-two", "uid-2")
    s2.close()
    legacy = tmp_path / "blocks"
    legacy.mkdir()
    for f in (tmp_path / "one.blocks").iterdir():
        os.replace(f, legacy / f.name)
    (tmp_path / "one.blocks").rmdir()
    stash = tmp_path / "stash"
    (tmp_path / "two.blocks").rename(stash)  # two's file is NOT in the shared legacy folder
    s2 = Store(tmp_path / "two.db")  # nothing of two's is in legacy: hash check rejects one's B-1 file
    assert not list((tmp_path / "two.blocks").iterdir())
    s2.close()
    s1 = Store(tmp_path / "one.db")  # one's files match its database: copied
    for n, bid in zip((1, 2, 3), ids1):
        f = _block_file(tmp_path / "one.blocks", bid)
        assert f.read_text() == "content-%d" % n
        assert stat.S_IMODE(f.stat().st_mode) == 0o444
    assert sorted(p.name for p in legacy.iterdir()) == sorted(p.name for p in (tmp_path / "one.blocks").iterdir())
    s1.close()
    # collision case: legacy holds one's ids, two's database expects its own content -> mismatched files are not copied
    (tmp_path / "one.blocks").rename(tmp_path / "one.done")
    for f in stash.iterdir():
        os.replace(f, legacy / f.name)  # overwrites B-1 with content-of-two
    assert _block_file(legacy, ids2).read_text() == "content-of-two"  # legacy untouched by the copies above


def test_migration_second_open_does_not_copy_again(tmp_path, monkeypatch):
    ids = _make_legacy(tmp_path, ["only"])
    s = Store(tmp_path / "only.db")
    s.close()
    assert _block_file(tmp_path / "only.blocks", ids["only"]).exists()

    def boom(path, data):
        raise AssertionError("migration ran again on second open")

    monkeypatch.setattr(tree_store, "_write_block_file", boom)
    s = Store(tmp_path / "only.db")  # must not attempt any copy
    s.close()


def test_migration_skips_file_that_does_not_match_the_database(tmp_path, caplog):
    ids = _make_legacy(tmp_path, ["bad"])
    legacy = tmp_path / "blocks"
    victim = _block_file(legacy, ids["bad"])
    os.chmod(victim, 0o644)
    victim.write_text("tampered content")
    with caplog.at_level("WARNING", logger="lynx_blocks.tree_store"):
        s = Store(tmp_path / "bad.db")
    assert not _block_file(tmp_path / "bad.blocks", ids["bad"]).exists()
    assert victim.read_text() == "tampered content"  # legacy folder untouched
    assert any("not copied" in r.message for r in caplog.records)
    s.close()
