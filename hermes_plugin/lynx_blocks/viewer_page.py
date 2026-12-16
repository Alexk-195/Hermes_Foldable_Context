# @file_purpose HTML, CSS and JavaScript of the lynx_blocks dashboard page (one string constant), served by viewer.py
# @keywords PAGE viewer_page dashboard html css javascript single page refresh search block detail ops table frontier
"""The dashboard page (ticket 1160, search view 1210) as one constant. Split out of :mod:`viewer` (ticket 1260); no logic here."""

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>lynx_blocks dashboard</title>
<style>
body{font:13px/1.4 sans-serif;margin:0;display:flex;flex-direction:column;height:100vh}
header{padding:6px 10px;background:#eee;border-bottom:1px solid #ccc;display:flex;gap:10px;align-items:center}
#status{color:#555}
main{flex:1;display:flex;gap:6px;padding:6px;min-height:0}
section{flex:1;display:flex;flex-direction:column;min-width:0}
h2{font-size:13px;margin:0 0 4px}
.list{flex:1;overflow:auto;border:1px solid #ccc}
.row{padding:3px 6px;border-bottom:1px solid #eee;cursor:pointer}
.row.role-user{background:#e3f0ff}
.row.role-assistant{background:#e6f6e6}
.row.role-tool{background:#fff3d6}
.row.role-other,.row.op-other{background:#f2f2f2}
.row.op-FLD{background:#e8e3ff}
.row.op-LOD{background:#dff5f5}
.row.op-DRP{background:#ffe6d6}
.row.op-PRT{background:#e6f4d9}
.row.op-SRC{background:#e1f0fa}
.row.op-LST{background:#e1f0fa}
.row.op-ERR{background:#fde0e8}
.row.rejected{border-left:6px solid #b00020;background-image:repeating-linear-gradient(135deg,rgba(176,0,32,.10) 0 6px,transparent 6px 12px)}
.row.sel{background:#9cc3f0;outline:3px solid #0b3d91;outline-offset:-3px;background-image:none}
.row .head{font-weight:bold}
.searchbar{display:flex;gap:4px;margin-bottom:4px}
.searchbar input{flex:1;min-width:0}
#searchstatus{color:#555;white-space:pre-wrap;word-break:break-word;margin-bottom:4px}
#searchstatus.err{color:#b00020}
.row.hit{background:#f7f7f7}
.row .body{max-height:2.8em;overflow:hidden;white-space:pre-wrap;word-break:break-word;color:#333}
#detail{height:34vh;overflow:auto;margin:0 6px 6px;padding:6px;border:1px solid #ccc;white-space:pre-wrap;word-break:break-word}
</style></head><body>
<header><b>lynx_blocks</b><label>Session <select id="session"></select></label>
<button id="refresh">Refresh</button><span id="status"></span></header>
<main><section><h2>Current context blocks</h2><div class="list" id="blocks"></div></section>
<section><h2>Newest operations</h2><div class="list" id="ops"></div></section>
<section><h2>Search</h2><div class="searchbar"><input id="q" type="text" placeholder="B-... or text (SRC syntax: s=here since=today words)" autocomplete="off">
<button id="searchbtn">Search</button></div><div id="searchstatus"></div><div class="list" id="results"></div></section></main>
<div id="detail">Click a row to see its full content.</div>
<script>
"use strict";
var data = null, selected = null;
function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; }
function select(row, text) {
  if (selected) selected.classList.remove("sel");
  selected = row; row.classList.add("sel");
  document.getElementById("detail").textContent = text;
}
var ROLES = ["user", "assistant", "tool"], OPCODES = ["FLD", "LOD", "DRP", "PRT", "SRC", "LST", "ERR"];
function opText(o) {
  var lines = ["op " + o.op_id + "  " + o.code + "  " + o.result, "session: " + o.session, "author: " + o.author, "turn: " + o.turn,
    "time: " + o.time_text, "fill: " + o.fill_before + " -> " + o.fill_after, "", "raw:", o.raw, ""];
  if (o.user_reason) lines.push("reason given by the requester (DRP reason=):", o.user_reason, "");
  lines.push("parsed:", o.parsed, "", (o.result === "rejected" ? "rejection reason (system):" : "result detail (system):"), o.reason);
  (o.outputs || []).forEach(function (f) { lines.push("", "fold output " + f.id + ":", f.text); });
  return lines.join("\\n");
}
function render() {
  var blocks = document.getElementById("blocks"), ops = document.getElementById("ops"), sel = document.getElementById("session");
  blocks.textContent = ""; ops.textContent = ""; sel.textContent = "";
  if (selected && selected.parentNode !== document.getElementById("results")) selected = null;  // a selected search hit survives Refresh
  data.sessions.forEach(function (s) { var o = el("option", "", s); o.value = s; if (s === data.session) o.selected = true; sel.appendChild(o); });
  data.blocks.forEach(function (b) {
    var r = el("div", "row role-" + (ROLES.indexOf(b.role) >= 0 ? b.role : "other")); r.appendChild(el("div", "head", b.id + "  " + b.kind + (b.role ? "  " + b.role : "") + (b.protected ? "  [protected]" : "")));
    r.appendChild(el("div", "body", b.text));
    r.onclick = function () { select(r, b.id + "  " + b.kind + (b.role ? "  " + b.role : "") + "\\nprotection: " + (b.protected ? "protected permanently (PRT)" : "not permanently protected") + "\\n\\n" + b.text); };
    blocks.appendChild(r);
  });
  data.ops.forEach(function (o) {
    var rej = o.result === "rejected";
    var r = el("div", "row op-" + (OPCODES.indexOf(o.code) >= 0 ? o.code : "other") + (rej ? " rejected" : ""));
    r.appendChild(el("div", "head", (rej ? "\\u2717 REJECTED  " : "") + o.op_id + "  " + o.code + "  " + o.result + "  " + o.author));
    r.appendChild(el("div", "body", o.raw));
    r.onclick = function () { select(r, opText(o)); };
    ops.appendChild(r);
  });
  document.getElementById("status").textContent = data.session ? data.blocks.length + " blocks, " + data.ops.length + " ops" : "no sessions";
}
function showStatus(lines, isErr) {
  var st = document.getElementById("searchstatus");
  st.textContent = lines.join("\\n"); st.className = isErr ? "err" : "";
}
function hitRow(h) {  // one search result row; every value is put in with textContent
  var r = el("div", "row hit");
  r.appendChild(el("div", "head", h.id + "  " + h.kind + "/" + h.state + "  " + h.size + " chars  " + (h.here ? "here" : "other") + " " + h.date +
    (h.dropped ? "  [dropped on user request]" : h.in_context ? "  [in context]" : "")));
  r.appendChild(el("div", "body", h.summary + (h.snippet ? "  | match: " + h.snippet : "")));
  r.onclick = function () { openHit(r, h.id); };
  return r;
}
function openHit(row, id) {  // ticket 1210: the only request a click causes; it neither changes the session nor the URL
  select(row, "Loading " + id + " ...");
  fetch("/api/block?id=" + encodeURIComponent(id)).then(function (r) { return r.json(); })
    .then(function (d) { if (selected === row) document.getElementById("detail").textContent = d.error ? d.error : d.text; })
    .catch(function (e) { if (selected === row) document.getElementById("detail").textContent = "error: " + e; });
}
function runSearch() {  // only called by Enter in the input and by the Search button
  var q = document.getElementById("q").value, results = document.getElementById("results");
  var s = document.getElementById("session").value || (data && data.session) || "";
  fetch("/api/search?q=" + encodeURIComponent(q) + (s ? "&session=" + encodeURIComponent(s) : "")).then(function (r) { return r.json(); })
    .then(function (d) {
      if (selected && selected.parentNode === results) selected = null;
      results.textContent = "";
      showStatus(d.error ? [d.error] : d.status, !!d.error);
      (d.hits || []).forEach(function (h) { results.appendChild(hitRow(h)); });
    })
    .catch(function (e) { showStatus(["error: " + e], true); });
}
document.getElementById("q").onkeydown = function (e) { if (e.key === "Enter") { e.preventDefault && e.preventDefault(); runSearch(); } };
document.getElementById("searchbtn").onclick = runSearch;
function sync(session) {  // ticket 1200: keep ?session= equal to the displayed session; replaceState neither fetches nor navigates
  var u = location.pathname + (session ? "?session=" + encodeURIComponent(session) : "") + location.hash;
  history.replaceState(null, "", u);
}
var initialSession = new URLSearchParams(location.search).get("session");
function load() {
  var s = document.getElementById("session").value || initialSession;
  fetch("/api/data" + (s ? "?session=" + encodeURIComponent(s) : "")).then(function (r) { return r.json(); })
    .then(function (d) { data = d; render(); sync(d.session); })
    .catch(function (e) { document.getElementById("status").textContent = "error: " + e; });
}
document.getElementById("refresh").onclick = load;
load();
</script></body></html>
"""
