# @file_purpose Tests for session-specific dashboard URLs (ticket 1200): initial ?session=, fallback, replaceState sync, /blocks URL
# @keywords session_url replaceState initialSession encodeURIComponent location.search sync node dom stub dashboard url blocks_command 1200
"""Ticket 1200: the page JS runs in node against a minimal DOM stub that serves real ``load_data`` payloads."""
import json
import shutil
import socket
import subprocess
from urllib.parse import parse_qs, quote, urlparse

import pytest

import viewer
from block_id import encode as E
from ops_parser import parse_ops
from tree_ops import apply_ops
from tree_store import Leaf, Store

NODE = shutil.which("node")
WEIRD = "tg:chat/1?x=a&b=c+d #é%"

HARNESS = r"""
const [pageJson, payloadsJson, search, scenario] = process.argv.slice(1);
const PAGE = JSON.parse(pageJson), PAYLOADS = JSON.parse(payloadsJson);
const script = PAGE.split("<script>")[1].split("</script>")[0];
function mk(tag) {
  const e = {tag, children: [], className: "", textContent: "", value: "", onclick: null,
    classList: {add() {}, remove() {}}, appendChild(c) { this.children.push(c); if (c.selected) this.value = c.value; return c; }};
  return e;
}
const els = {session: mk("select"), refresh: mk("button"), status: mk("span"), blocks: mk("div"), ops: mk("div"), detail: mk("div")};
const log = {fetches: [], replaced: [], navigated: 0};
global.document = {getElementById: (id) => els[id] || (els[id] = mk("x")), createElement: mk};
global.location = {search, pathname: "/", hash: ""};
global.history = {replaceState: (s, t, u) => log.replaced.push(u)};
global.fetch = (url) => {
  log.fetches.push(url);
  const q = new URLSearchParams(url.split("?")[1] || "");
  const want = q.get("session");
  const d = PAYLOADS[want] || PAYLOADS[""];
  return Promise.resolve({json: () => Promise.resolve(d)});
};
const tick = () => new Promise((r) => setTimeout(r, 20));
(async () => {
  new Function(script)();
  await tick();
  const out = {};
  out.afterLoad = {fetches: log.fetches.slice(), replaced: log.replaced.slice(), selector: els.session.value};
  if (scenario === "select_then_refresh") {
    els.session.value = "other";
    await tick();
    out.afterSelect = {fetches: log.fetches.length, replaced: log.replaced.length};
    els.refresh.onclick();
    await tick();
    out.afterRefresh = {fetches: log.fetches.slice(), replaced: log.replaced.slice()};
  }
  console.log(JSON.stringify(out));
})();
"""


def seed(db, session, n=3):
    st = Store(str(db))
    st.register_leaves(session, [Leaf("user" if i % 2 == 0 else "assistant", "m%d of %s" % (i, session), "%s-%d" % (session, i))
                                 for i in range(n)])
    st.close()


def run(db, search, scenario="load", sessions=None):
    payloads = {s: viewer.load_data(str(db), s) for s in sessions}
    payloads[""] = viewer.load_data(str(db))  # no/invalid session -> latest, as the server does
    res = subprocess.run([NODE, "-e", HARNESS, json.dumps(viewer.PAGE), json.dumps(payloads), search, scenario],
                         capture_output=True, text=True, timeout=30)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def req_session(url):
    return parse_qs(urlparse(url).query).get("session", [None])[0]


need_node = pytest.mark.skipif(NODE is None, reason="node not available")


@need_node
def test_valid_session_param_loads_that_session_though_newer_exists(lynx_blocks_db):
    seed(lynx_blocks_db, "old")
    seed(lynx_blocks_db, "new")
    out = run(lynx_blocks_db, "?session=old", sessions=["old", "new"])
    assert [req_session(u) for u in out["afterLoad"]["fetches"]] == ["old"]
    assert out["afterLoad"]["selector"] == "old"
    assert out["afterLoad"]["replaced"] == ["/?session=old"]


@need_node
def test_no_param_selects_latest_and_url_reflects_it(lynx_blocks_db):
    seed(lynx_blocks_db, "old")
    seed(lynx_blocks_db, "new")
    out = run(lynx_blocks_db, "", sessions=["old", "new"])
    assert out["afterLoad"]["fetches"] == ["/api/data"]
    assert out["afterLoad"]["replaced"] == ["/?session=new"]


@need_node
def test_missing_session_falls_back_and_url_shows_actual(lynx_blocks_db):
    seed(lynx_blocks_db, "old")
    seed(lynx_blocks_db, "new")
    out = run(lynx_blocks_db, "?session=ghost", sessions=["old", "new"])
    assert [req_session(u) for u in out["afterLoad"]["fetches"]] == ["ghost"]
    assert out["afterLoad"]["replaced"] == ["/?session=new"]
    assert viewer.load_data(str(lynx_blocks_db), "ghost")["session"] == "new"


@need_node
def test_reserved_characters_round_trip(lynx_blocks_db):
    seed(lynx_blocks_db, "a")
    seed(lynx_blocks_db, WEIRD)
    seed(lynx_blocks_db, "z")
    enc = quote(WEIRD, safe="")
    out = run(lynx_blocks_db, "?session=" + enc, sessions=[WEIRD, "a", "z"])
    assert [req_session(u) for u in out["afterLoad"]["fetches"]] == [WEIRD]
    assert out["afterLoad"]["replaced"] == ["/?session=" + enc]
    assert out["afterLoad"]["selector"] == WEIRD
    assert viewer.load_data(str(lynx_blocks_db), WEIRD)["session"] == WEIRD


@need_node
def test_select_fetches_nothing_refresh_fetches_and_syncs_once(lynx_blocks_db):
    seed(lynx_blocks_db, "other")
    seed(lynx_blocks_db, "new")
    out = run(lynx_blocks_db, "", "select_then_refresh", sessions=["other", "new"])
    assert out["afterSelect"] == {"fetches": 1, "replaced": 1}  # selector change alone: no request, URL unchanged
    fetches, replaced = out["afterRefresh"]["fetches"], out["afterRefresh"]["replaced"]
    assert [req_session(u) for u in fetches] == [None, "other"]  # exactly one more request
    assert replaced == ["/?session=new", "/?session=other"]  # one replaceState per successful response
    # the synced URL reopens the same view
    again = run(lynx_blocks_db, "?session=other", sessions=["other", "new"])
    assert again["afterLoad"]["replaced"] == ["/?session=other"]


def test_page_uses_replacestate_only(lynx_blocks_db):
    page = viewer.PAGE
    assert page.count("history.replaceState(") == 1 and "pushState" not in page
    assert "location.href" not in page and "location.assign" not in page and "location.reload" not in page
    assert page.count("fetch(") == 3  # load(), runSearch(), openHit() (ticket 1210)


# ---------------------------------------------------------------- /blocks URL

def _start(monkeypatch):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        monkeypatch.setenv("LYNX_BLOCKS_VIEWER_PORT", str(sock.getsockname()[1]))
    viewer.controller().stop()
    viewer.blocks_command("dashboard_on")


def test_bare_blocks_prints_full_encoded_session_url(lynx_blocks_db, monkeypatch):
    seed(lynx_blocks_db, WEIRD)
    _start(monkeypatch)
    try:
        out = viewer.blocks_command("", session_id=WEIRD)
        expected = "%s?session=%s" % (viewer.controller().url, quote(WEIRD, safe=""))
        assert "running at " + expected in out
        assert req_session(expected) == WEIRD
        assert viewer.controller().session_url("s 1") == viewer.controller().url + "?session=s%201"
    finally:
        viewer.controller().stop()


def test_bare_blocks_without_session_prints_root_url(lynx_blocks_db, monkeypatch):
    _start(monkeypatch)
    try:
        out = viewer.blocks_command("")
        assert "running at %s" % viewer.controller().url in out and "?session" not in out
        assert viewer.controller().session_url(None) == viewer.controller().url
    finally:
        viewer.controller().stop()


def test_url_in_no_data_reply_and_stopped_has_none(lynx_blocks_db, monkeypatch):
    assert viewer.controller().session_url("x") is None
    assert "stopped" in viewer.blocks_command("", session_id="x")
    _start(monkeypatch)
    try:
        assert "?session=nodata" in viewer.blocks_command("", session_id="nodata")  # no data yet, URL still printed
    finally:
        viewer.controller().stop()


def test_load_data_selection_semantics_unchanged(lynx_blocks_db):
    seed(lynx_blocks_db, "old")
    seed(lynx_blocks_db, "new")
    assert viewer.load_data(str(lynx_blocks_db), "old")["session"] == "old"
    assert viewer.load_data(str(lynx_blocks_db), "")["session"] == "new"
    assert viewer.load_data(str(lynx_blocks_db), "ghost")["session"] == "new"
