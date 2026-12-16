# @file_purpose Tests of the dashboard Search view (ticket 1210): B- ID lookup versus SRC text dispatch, SRC equivalence with context_ops, read-only access, explicit-submit page behaviour, hit-to-detail selection
# @keywords test_viewer_search search_blocks block_detail /api/search /api/block B- lookup SRC equivalence s=here since until phrase prefix OR fallback pending index read-only node harness Enter Search button detail click 1210
"""Ticket 1210. The page JS runs in node against the real dashboard server (stub DOM, real ``fetch``)."""
import json
import shutil
import socket
import sqlite3
import subprocess
import time
import urllib.error
import urllib.request

import pytest

import search
import viewer
from block_id import encode as E
from ops_parser import parse_ops
from test_viewer import snapshot
from tree_ops import apply_ops
from tree_store import Leaf, Store

NODE = shutil.which("node")
NOW = 1_800_000_000.0  # fixed clock for time bounds and the now: line


def reg(st, session, texts, role="user", tag="a"):
    return st.register_leaves(session, [Leaf(role, t, "%s-%s-%d" % (session, tag, i)) for i, t in enumerate(texts)])


@pytest.fixture
def world(lynx_blocks_db):
    """Two sessions; B0 folded, B1 dropped, S/T hits for several queries. Returns (db path, ids dict)."""
    st = Store(str(lynx_blocks_db))
    s = reg(st, "S", ["wezterm config for the terminal", "scratch notes about zebra", "wezterm font size and colours",
                      "quick brown fox jumps", "unrelated gardening text"])
    t = reg(st, "T", ["wezterm in another session", "the quick brown fox again", "foldable stuff here"], tag="b")
    apply_ops(st, "S", parse_ops("FLD %s early stuff" % E(s[0])), now=NOW)
    apply_ops(st, "S", parse_ops("DRP %s" % E(s[1])), now=NOW)
    st.close()
    return str(lynx_blocks_db), {"s": s, "t": t}


def content_lines(res):
    return (res.content or "").splitlines()


def sources_equal(db, query, session, tmp_path, now=NOW, **kw):
    """Run the viewer search and the context_ops SRC op on a copy of the database; return both for comparison."""
    out = viewer.search_blocks(db, query, session, now=now, **{k: v for k, v in kw.items() if k == "settings"})
    copy = tmp_path / ("copy%d.db" % time.monotonic_ns())
    shutil.copy(db, copy)
    shutil.copytree(viewer.blocks_dir_for(db), viewer.blocks_dir_for(str(copy)))
    st = Store(str(copy))
    try:
        ops = parse_ops("SRC " + query, now=now)
        args = {"search_max_hits": kw["settings"]["search"]["max_hits"],
                "search_summary_chars": kw["settings"]["search"]["summary_chars"]} if "settings" in kw else {}
        res = apply_ops(st, session or "NOSESSION", ops, now=now, **args)[0]  # no selected session: SRC default scope is all
    finally:
        st.close()
    return out, res


# ---------------------------------------------------------------- ID lookup

def test_valid_id_returns_exactly_that_block_even_folded_dropped_or_cross_session(world):
    db, ids = world
    for bid in (ids["s"][0], ids["s"][1], ids["t"][2]):  # folded, dropped, other session than the selected one
        out = viewer.search_blocks(db, "  %s  " % E(bid), "S")
        assert out["mode"] == "id" and [h["id"] for h in out["hits"]] == [E(bid)]
        detail = viewer.block_detail(db, out["hits"][0]["id"])
        assert E(bid) in detail["text"].splitlines()[0]
    d = viewer.block_detail(db, E(ids["s"][0]))["text"]
    assert "wezterm config for the terminal" in d and "session: S" in d and "not in the current context" in d
    assert "in the current context of its session" in viewer.block_detail(db, E(ids["s"][2]))["text"]
    assert viewer.block_detail(db, E(ids["t"][2]))["text"].count("session: T") == 1
    assert viewer.block_detail(db, E(ids["t"][0]))["text"].splitlines()[0].endswith("user")  # role in the header


def test_invalid_and_unknown_ids_are_errors_and_never_text_searched(world):
    db, ids = world
    st = Store(db)
    # a block whose text is literally the malformed ID: a text search would find it
    reg(st, "S", ["B-QQQQ1 B-0000"], tag="c")
    st.close()
    for bad in ("B-", "B-!!", "B-QQQQ1", "B-0000", "B-ABC DEF", "B-%s0" % E(ids["s"][0])[2:]):
        out = viewer.search_blocks(db, bad, "S")
        assert "error" in out and "hits" not in out, bad
    unknown = viewer.search_blocks(db, E(9999), "S")
    assert "Unknown block ID" in unknown["error"] and "hits" not in unknown
    assert "Unknown block ID" in viewer.block_detail(db, E(9999))["error"]
    assert "Invalid" in viewer.block_detail(db, "B-!!")["error"]
    assert "error" in viewer.block_detail(db, "")


def test_empty_input_and_missing_database(tmp_path):
    assert "error" in viewer.search_blocks(str(tmp_path / "none.db"), "   ", "S")
    assert viewer.search_blocks(str(tmp_path / "none.db"), "x", "S") == {"error": "no database yet"}
    assert viewer.block_detail(str(tmp_path / "none.db"), E(1)) == {"error": "no database yet"}
    assert not (tmp_path / "none.db").exists()


# ---------------------------------------------------------------- SRC equivalence

QUERIES = [
    ("wezterm", "S"), ("wezterm", None), ("s=here wezterm", "S"), ("s=here wezterm", "T"), ("s=all wezterm", "T"),
    ('"quick brown" fox', "S"), ('"brown fox"', "S"), ("wez*", "S"), ("fold*", "T"),
    ("wezterm zebra", "S"), ("zebra giraffe", "S"), ("quick zzz", "S"),
    ("since=yesterday wezterm", "S"), ("until=2001-01-01 wezterm", "S"), ("since=today", "S"), ("s=here since=1d until=now", "S"),
    ("wezterm font", "S"), ("a:b -x (", "S"),
]


@pytest.mark.parametrize("query,session", QUERIES)
def test_text_search_matches_src_of_context_ops(world, tmp_path, query, session):
    db, _ = world
    out, res = sources_equal(db, query, session, tmp_path)
    if res.status == "rejected":
        assert out == {"error": res.reason.replace("line 1: ", "", 1)} or "error" in out
        return
    lines = content_lines(res)
    hit_lines = [search._hit_line(h) for h in out["hits"]]
    assert [h["id"] for h in out["hits"]] == [l.split()[0] for l in lines if l.startswith("B-")]
    assert out["status"] + hit_lines + [l for l in lines if l.startswith("Load a hit")] == lines


def test_scope_here_uses_the_selected_session_and_default_is_all(world, tmp_path):
    db, ids = world
    here = viewer.search_blocks(db, "s=here wezterm", "T", now=NOW)
    assert [h["id"] for h in here["hits"]] == [E(ids["t"][0])]
    allh = viewer.search_blocks(db, "wezterm", "T", now=NOW)
    assert {E(ids["t"][0]), E(ids["s"][0]), E(ids["s"][2])} == {h["id"] for h in allh["hits"]}
    assert "all sessions" in "\n".join(allh["status"]) and "this session" in "\n".join(here["status"])


def test_or_fallback_phrase_snippet_and_listing_status(world):
    db, _ = world
    out = viewer.search_blocks(db, "wezterm zebra", "S", now=NOW)
    assert any("(OR)" in l for l in out["status"])
    snip = viewer.search_blocks(db, "gardening", "S", now=NOW)["hits"][0]
    assert "«gardening»" in snip["snippet"]
    listing = viewer.search_blocks(db, "since=2000-01-01", "S", now=NOW)
    assert listing["hits"] and all(h["snippet"] == "" for h in listing["hits"])
    assert any(l.startswith("now:") and "range:" in l for l in listing["status"])


def test_configured_limits_are_used(world, tmp_path):
    db, _ = world
    settings = {"search": {"max_hits": 2, "summary_chars": 12}}
    out, res = sources_equal(db, "wezterm", "S", tmp_path, settings=settings)
    assert len(out["hits"]) == 2 and all(len(h["summary"]) <= 12 for h in out["hits"])
    assert "showing 2 of 3" in "\n".join(out["status"])
    assert [h["id"] for h in out["hits"]] == [l.split()[0] for l in content_lines(res) if l.startswith("B-")]


def test_pending_index_is_reported_not_built(lynx_blocks_db):
    st = Store(str(lynx_blocks_db))
    reg(st, "S", ["alpha one", "alpha two", "alpha three"])
    st.close()
    raw = sqlite3.connect(str(lynx_blocks_db))
    raw.execute("DROP TABLE blocks_fts")
    raw.commit()
    raw.close()
    st = Store(str(lynx_blocks_db))  # recreates the empty index
    assert st.unindexed_count() == 3
    st.close()
    before = snapshot(lynx_blocks_db)
    out = viewer.search_blocks(str(lynx_blocks_db), "alpha", "S", now=NOW)
    assert out["pending"] == 3 and any(l.startswith("Note: 3 older blocks are not indexed yet") for l in out["status"])
    assert out["hits"] == []
    assert snapshot(lynx_blocks_db) == before  # nothing indexed
    raw = sqlite3.connect(str(lynx_blocks_db))
    raw.execute("DROP TABLE blocks_fts")
    raw.commit()
    raw.close()
    assert "not available" in viewer.search_blocks(str(lynx_blocks_db), "alpha", "S")["error"]  # old database: no index table


def test_parser_errors_are_shown(world):
    db, _ = world
    for bad, word in (("s=maybe x", "s= takes"), ("since=zzz x", "since"), ('"unterminated', "invalid search syntax"),
                      ("-- ..", "no searchable words"), ("x" * 300, "limit")):
        out = viewer.search_blocks(db, bad, "S", now=NOW)
        assert word in out["error"] and "line 1" not in out["error"] and "hits" not in out


# ---------------------------------------------------------------- read-only

def test_search_and_detail_leave_everything_unchanged(world):
    db, ids = world
    before = snapshot(db)
    ops_before = sqlite3.connect(db).execute("SELECT COUNT(*) FROM ops").fetchone()[0]
    for q in ("wezterm", "s=here wezterm zebra", "since=today", "B-!!", E(ids["s"][0]), E(9999)):
        viewer.search_blocks(db, q, "S", now=NOW)
    for i in ids["s"] + ids["t"]:
        viewer.block_detail(db, E(i))
    assert snapshot(db) == before
    assert sqlite3.connect(db).execute("SELECT COUNT(*) FROM ops").fetchone()[0] == ops_before
    assert sqlite3.connect(db).execute("SELECT COUNT(*) FROM ops WHERE code = 'SRC'").fetchone()[0] == 0


def test_viewer_still_never_instantiates_store():
    here = viewer.Path(viewer.__file__).parent
    for name in ("viewer.py", "viewer_blocks.py"):  # ticket 1260: the /blocks helpers moved to viewer_blocks.py
        assert "Store(" not in (here / name).read_text()


# ---------------------------------------------------------------- HTTP routes

def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def server(world, monkeypatch):
    monkeypatch.setenv("LYNX_BLOCKS_VIEWER_PORT", str(free_port()))
    viewer.controller().stop()
    viewer.blocks_command("dashboard_on")
    yield viewer.controller().url.rstrip("/"), world
    viewer.controller().stop()


def http_get(url):
    with urllib.request.urlopen(url, timeout=5) as r:
        return json.loads(r.read())


def test_routes_are_get_only_and_return_the_same_results(server):
    base, (db, ids) = server
    from urllib.parse import quote
    out = http_get(base + "/api/search?q=%s&session=S" % quote("s=here wezterm"))
    assert {h["id"] for h in out["hits"]} == {E(ids["s"][0]), E(ids["s"][2])}
    assert http_get(base + "/api/search?q=%s" % E(ids["t"][1]))["hits"][0]["id"] == E(ids["t"][1])
    assert "the quick brown fox again" in http_get(base + "/api/block?id=%s" % E(ids["t"][1]))["text"]
    for method in ("POST", "PUT", "DELETE"):
        req = urllib.request.Request(base + "/api/search?q=x", data=b"", method=method)
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(req, timeout=5)
        assert exc.value.code == 405
    req = urllib.request.Request(base + "/api/search?q=x", headers={"Host": "evil.example"})
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req, timeout=5)
    assert exc.value.code == 403


# ---------------------------------------------------------------- page behaviour (node, real server)

HARNESS = r"""
const [pageJson, base, sessionParam] = process.argv.slice(1);
const PAGE = JSON.parse(pageJson);
const script = PAGE.split("<script>")[1].split("</script>")[0];
function mk(tag) {
  const e = {tag, children: [], className: "", _t: "", value: "", onclick: null, parentNode: null, cls: new Set(),
    classList: {add(c) { e.cls.add(c); }, remove(c) { e.cls.delete(c); }},
    appendChild(c) { this.children.push(c); c.parentNode = this; if (c.selected) this.value = c.value; return c; }};
  Object.defineProperty(e, "textContent", {get() { return e._t; }, set(v) { e._t = v; if (v === "") e.children = []; }});
  return e;
}
const els = {};
const get = (id) => els[id] || (els[id] = mk("x"));
const log = {fetches: [], replaced: []};
global.document = {getElementById: get, createElement: mk};
global.location = {search: sessionParam, pathname: "/", hash: ""};
global.history = {replaceState: (s, t, u) => log.replaced.push(u)};
const realFetch = global.fetch;
global.fetch = (u) => { log.fetches.push(u); return realFetch(base + u); };
const tick = () => new Promise((r) => setTimeout(r, 150));
(async () => {
  new Function(script)();
  await tick();
  const out = {}, n0 = log.fetches.length, urls0 = log.replaced.length;
  const q = get("q");
  q.value = "wezterm";
  for (const h of ["oninput", "onkeyup", "onkeypress", "onchange"]) if (q[h]) q[h]({key: "m"});
  q.onkeydown({key: "m"});
  await tick();
  out.afterTyping = log.fetches.length - n0;
  q.onkeydown({key: "Enter", preventDefault() {}});
  await tick();
  out.afterEnter = log.fetches.length - n0;
  const results = get("results");
  out.rows = results.children.map((r) => r.children.map((c) => c.textContent));
  out.status = get("searchstatus").textContent;
  get("searchbtn").onclick();
  await tick();
  out.afterButton = log.fetches.length - n0;
  get("session").value = "T";
  await tick();
  out.afterSelector = log.fetches.length - n0;
  const rows = get("results").children;
  out.details = [];
  for (let i = 0; i < rows.length; i++) {
    const before = log.fetches.length;
    rows[i].onclick();
    await tick();
    out.details.push({fetched: log.fetches.length - before, url: log.fetches[log.fetches.length - 1],
      text: get("detail").textContent, selected: rows.map((r) => r.cls.has("sel"))});
  }
  out.searchUrls = log.fetches.slice(n0).filter((u) => u.startsWith("/api/search"));
  out.urlChanges = log.replaced.length - urls0;
  q.value = "B-!!";
  q.onkeydown({key: "Enter"});
  await tick();
  out.badId = {status: get("searchstatus").textContent, cls: get("searchstatus").className, rows: get("results").children.length};
  console.log(JSON.stringify(out));
})();
"""


@pytest.mark.skipif(NODE is None, reason="node not available")
def test_page_search_is_explicit_and_hits_open_the_detail_pane(server):
    base, (db, ids) = server
    res = subprocess.run([NODE, "-e", HARNESS, json.dumps(viewer.PAGE), base, "?session=S"],
                         capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert out["afterTyping"] == 0  # typing issues no request
    assert out["afterEnter"] == 1  # Enter: exactly one search
    assert out["afterButton"] == 2  # the Search button: exactly one more
    assert out["afterSelector"] == 2  # changing the session selector alone does not search
    assert len(out["searchUrls"]) == 2 and all("q=wezterm" in u and "session=S" in u for u in out["searchUrls"])
    assert len(out["rows"]) == 3 and "SRC" in out["status"]
    wanted = {E(i) for i in (ids["s"][0], ids["s"][2], ids["t"][0])}
    assert {r[0].split()[0] for r in out["rows"]} == wanted
    assert len(out["details"]) == 3
    for i, d in enumerate(out["details"]):  # one detail request per click, the matching block, one highlighted row
        assert d["fetched"] == 1 and d["url"].startswith("/api/block?id=")
        bid = out["rows"][i][0].split()[0]
        assert d["url"].endswith(bid) and d["text"].startswith(bid)
        assert d["selected"] == [j == i for j in range(3)]
    assert any("session: T" in d["text"] for d in out["details"]) and any("session: S" in d["text"] for d in out["details"])
    assert out["urlChanges"] == 0  # search and selection never touch the URL
    assert out["badId"]["cls"] == "err" and "Invalid" in out["badId"]["status"] and out["badId"]["rows"] == 0


def test_page_has_search_view_without_timers_or_html_injection():
    page = viewer.PAGE
    for needle in ('id="q"', 'id="searchbtn"', 'id="results"', ">Search</h2>", ">Search</button>"):
        assert needle in page
    assert "innerHTML" not in page and "setInterval" not in page and "setTimeout" not in page
    assert "oninput" not in page and "onkeyup" not in page and "onchange" not in page


# ---------------------------------------------------------------- children of a fold in the block detail

def test_fold_detail_lists_its_children_and_each_child_names_its_parent(lynx_blocks_db):
    st = Store(str(lynx_blocks_db))
    ids = reg(st, "F", ["first message of the folded stretch\nsecond line", "second message", "third message", "kept"], tag="f")
    apply_ops(st, "F", parse_ops("FLD %s,%s,%s the stretch in one stub" % (E(ids[0]), E(ids[1]), E(ids[2]))), now=NOW)
    fold = next(b for b in st.frontier("F") if st.info(b)["kind"] == "fold")
    st.close()
    text = viewer.block_detail(str(lynx_blocks_db), E(fold))["text"]
    assert "children: 3 blocks replaced by this fold" in text
    lines = text.splitlines()
    child_lines = [ln for ln in lines if ln.startswith("  ") and "leaf/" in ln]
    assert [ln.split()[0] for ln in child_lines] == [E(ids[0]), E(ids[1]), E(ids[2])]  # in fold order
    assert "first message of the folded stretch" in child_lines[0] and "second line" not in child_lines[0]  # first line only
    assert "leaf/folded" in child_lines[0]
    leaf = viewer.block_detail(str(lynx_blocks_db), E(ids[0]))["text"]
    assert "folded into: %s" % E(fold) in leaf and "children:" not in leaf
    assert "children:" not in viewer.block_detail(str(lynx_blocks_db), E(ids[3]))["text"]  # a plain leaf has neither


def test_long_child_list_is_capped_and_counts_the_rest(lynx_blocks_db, monkeypatch):
    st = Store(str(lynx_blocks_db))
    ids = reg(st, "G", ["m%d" % i for i in range(6)], tag="g")
    apply_ops(st, "G", parse_ops("FLD %s,%s,%s,%s,%s stub" % tuple(E(i) for i in ids[:5])), now=NOW)
    fold = next(b for b in st.frontier("G") if st.info(b)["kind"] == "fold")
    st.close()
    monkeypatch.setattr(viewer, "CHILD_LIST_LIMIT", 2)
    text = viewer.block_detail(str(lynx_blocks_db), E(fold))["text"]
    assert "children: 5 blocks" in text and "and 3 more" in text
    assert len([ln for ln in text.splitlines() if "leaf/folded" in ln]) == 2
