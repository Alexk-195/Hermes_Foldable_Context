#!/usr/bin/env python3
# @file_purpose Prints the structure outline (types, methods, line ranges, summary comments) of source files: javadoc doclet for .java, universal-ctags plus comment extraction for the rest
# @keywords outline structure classes methods symbols comments javadoc doclet ctags overview refactoring file lines undocumented
"""Structure outline of source files, so large files need not be read completely.

Usage: scripts/outline.py [--all] [--no-lines] [--undocumented] FILE_OR_DIR...

One line per symbol, nested by scope: line range, kind/visibility, signature and the
summary comment (Javadoc first sentence, docstring, or the //, # comment block above,
shown with its comment marker) or [no comment]. Directories are searched recursively.
  .java   custom javadoc doclet (scripts/outline/OutlineDoclet.java, compiled on demand
          into build/outline-doclet/): all members incl. private, records, constants,
          fields, section banners. Falls back to ctags with a note if javadoc fails.
  others  universal-ctags (sudo apt install universal-ctags) plus comment extraction
          for .py .sh .md .c .h .cpp .js .ts .go .rs; commands/*.def via a regex parser.
--all also shows fields/locals/imports (ctags files only); --no-lines drops the line
range column; --undocumented lists only symbols flagged [no comment].
Then read the interesting part with the Read tool (offset/limit) instead of the whole file.
"""
import json
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCLET_SRC = os.path.join(ROOT, "scripts", "outline", "OutlineDoclet.java")
DOCLET_DIR = os.path.join(ROOT, "build", "outline-doclet")
HIDDEN_KINDS = {"field", "local", "variable", "import", "package", "parameter", "constant", "member"}
SOURCE_SUFFIXES = (".md", ".def", ".java", ".py", ".sh", ".c", ".h", ".cpp", ".js", ".ts", ".go", ".rs")
NO_COMMENT = "[no comment]"
MAXC = 100
_TAG = re.compile(r"<[^>]+>")
_INLINE = re.compile(r"\{@(link|linkplain|code|literal|value)\s+#?([^}]*)}")


def collect_files(paths):
    files = []
    for p in paths:
        if os.path.isdir(p):
            for root, dirs, names in os.walk(p):
                dirs[:] = sorted(d for d in dirs if d not in (".git", "build", "dist", "external", "__pycache__"))
                files += [os.path.join(root, n) for n in sorted(names) if n.endswith(SOURCE_SUFFIXES)]
        elif os.path.isfile(p):
            files.append(p)
        else:
            print(f"outline.py: no such file or directory: {p}", file=sys.stderr)
    return files


def run_ctags(files):
    cmd = ["ctags", "--output-format=json", "--fields=+neKSsz", "--sort=no", "-L", "-", "-o", "-"]
    res = subprocess.run(cmd, input="\n".join(files), capture_output=True, text=True)
    if res.returncode != 0:
        print(res.stderr, file=sys.stderr)
        sys.exit(1)
    return [json.loads(line) for line in res.stdout.splitlines() if line.startswith("{")]


def declaration(tag):
    pattern = tag.get("pattern", "")
    if pattern.startswith("/^") and pattern.endswith("/"):
        pattern = pattern[2:-1]
        if pattern.endswith("$"):
            pattern = pattern[:-1]
    text = pattern.strip().replace("\\/", "/").replace('\\"', '"')
    for tail in (" {", "{"):
        if text.endswith(tail):
            text = text[: -len(tail)].rstrip()
    text = text or tag["name"]
    return text if len(text) <= 100 else text[:97] + "..."


def _clip(t):
    t = re.sub(r"\s+", " ", t).strip()
    return t if len(t) <= MAXC else t[: MAXC - 3] + "..."


def first_sentence(text):
    def inline(m):
        words = m.group(2).split()
        return words[0] if m.group(1).startswith("link") and words else m.group(2)
    text = _TAG.sub("", _INLINE.sub(inline, text)).strip()
    m = re.search(r"^(.*?[.!?])(\s|$)", text, re.S)
    s = m.group(1) if m else text
    if len(s) < 40 and len(text) > len(s):
        s = text
    return s


def comment_for(lines, tag, ext):
    """Comment of the declaration at tag line (1-based): docstring below (.py), Javadoc or //, # block above."""
    i = tag["line"] - 2
    if ext == ".py" and tag["kind"] in ("function", "member", "class"):
        j = tag["line"]
        while j < len(lines) and not lines[j - 1].rstrip().endswith(":"):
            j += 1
        if j < len(lines) and lines[j].strip().startswith(('"""', "'''")):
            q = lines[j].strip()[:3]
            body, k = lines[j].strip()[3:], j
            while q not in body and k + 1 < len(lines):
                k += 1
                body += " " + lines[k].strip()
            return _clip(first_sentence(body.split(q)[0]))
    while i >= 0 and lines[i].strip().startswith("@"):
        i -= 1
    if i >= 0 and lines[i].strip().endswith("*/"):
        k = i
        while k >= 0 and "/*" not in lines[k]:
            k -= 1
        if k >= 0 and "/**" in lines[k]:
            body = " ".join(l.strip().lstrip("/*").rstrip("/").rstrip("*").strip() for l in lines[k : i + 1])
            body = re.split(r"\s@(?:param|return|throws|see|since)\b", body)[0]
            return _clip(first_sentence(body))
    mark = "#" if ext in (".sh", ".py") else "//"
    parts = []
    while i >= 0 and lines[i].strip().startswith(mark) and not re.match(r"^\s*(//|#)\s*[=#-]{5,}", lines[i]):
        parts.insert(0, lines[i].strip()[len(mark):].strip())
        i -= 1
    parts = [p for p in parts if not p.startswith(("@file_purpose", "@keywords", "!"))]
    return mark + " " + _clip(" ".join(parts)) if parts else None


def def_outline(f):
    """commands/*.def: group(...) and command(...) blocks with their description(...)."""
    out = []
    lines = open(f, encoding="utf-8", errors="replace").read().splitlines()
    for n, l in enumerate(lines, 1):
        m = re.match(r"^\s*(group|command)\((\w+)", l)
        if m:
            desc = ""
            for l2 in lines[n : n + 12]:
                d = re.match(r'^\s*description\("(.*)"\)', l2)
                if d:
                    desc = "  -- " + _clip(first_sentence(d.group(1)))
                    break
                if re.match(r"^\s*command\(", l2):
                    break
            out.append(f"  {n:>9}  {'  ' if m.group(1) == 'command' else ''}{m.group(1)} {m.group(2)}{desc}")
    return out


def ctags_outline(f, tags, show_all, show_lines):
    """Outline lines of one non-Java file (or a Java fallback) from its ctags tags."""
    lines = open(f, encoding="utf-8", errors="replace").read().splitlines()
    ext = os.path.splitext(f)[1]
    out = []
    for t in sorted(tags, key=lambda t: (t.get("line", 0), -t.get("end", 0))):
        kind = t.get("kind")
        if kind == "heredoc":
            continue
        if ext == ".py" and kind == "member":
            kind = "method"  # ctags names Python methods "member"; they are not fields
        if not show_all and kind in HIDDEN_KINDS:
            continue
        decl = declaration(t)
        if ext == ".sh" and kind == "function":
            if not re.match(r"^\s*(function\s+[\w:.-]+|[\w:.-]+\s*\(\s*\))", decl):
                continue  # `local x=()` is no function
            if not t.get("end") or t["end"] == t["line"]:
                for k in range(t["line"], len(lines)):
                    if re.match(r"^\}", lines[k]):
                        t["end"] = k + 1
                        break
        depth = t["scope"].count(".") + 1 if "scope" in t else 0
        span = f"{t.get('line', '?')}-{t['end']}" if t.get("end") and t["end"] != t.get("line") else f"{t.get('line', '?')}"
        prefix = f"  {span:>9}  " if show_lines else "  "
        c = None if ext == ".md" else comment_for(lines, t, ext)
        flag = "" if ext == ".md" else "  -- " + (c or NO_COMMENT)
        out.append(f"{prefix}{'  ' * depth}{kind} {decl}{flag}")
    return out


def ensure_doclet():
    """Compile the doclet into build/outline-doclet/ when missing or older than its source; None on failure."""
    cls = os.path.join(DOCLET_DIR, "OutlineDoclet.class")
    if os.path.exists(cls) and os.path.getmtime(cls) >= os.path.getmtime(DOCLET_SRC):
        return DOCLET_DIR
    if shutil.which("javac") is None:
        return None
    os.makedirs(DOCLET_DIR, exist_ok=True)
    res = subprocess.run(["javac", "-d", DOCLET_DIR, DOCLET_SRC], capture_output=True, text=True)
    return DOCLET_DIR if res.returncode == 0 else None


def java_outline(files):
    """Run the doclet on all Java files. Returns ({file: [lines]}, reason or None); a file missing from the dict failed."""
    if shutil.which("javadoc") is None:
        return {}, "javadoc not found"
    docletpath = ensure_doclet()
    if docletpath is None:
        return {}, "doclet could not be compiled"
    cp = subprocess.run([os.path.join(ROOT, "run.sh"), "classpath"], capture_output=True, text=True, cwd=ROOT)
    cmd = ["javadoc", "-quiet", "-private", "-doclet", "OutlineDoclet", "-docletpath", docletpath,
           "-sourcepath", os.path.join(ROOT, "src"), "-cp", cp.stdout.strip()] + files
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    wanted = {os.path.realpath(f): f for f in files}
    blocks, cur = {}, None
    for line in res.stdout.splitlines():
        m = re.match(r"^(\S.*?)  \(\d+ lines, [\d.,]+ KB\)$", line)
        if m:
            cur = wanted.get(os.path.realpath(m.group(1)))
            if cur is not None:
                blocks.setdefault(cur, [line])
            continue
        if cur is not None and line.strip():
            blocks[cur].append(line)
    return blocks, (None if blocks else "javadoc failed")


def file_header(f):
    total = sum(1 for _ in open(f, "rb"))
    return f"{f}  ({total} lines, {os.path.getsize(f) / 1024:.1f} KB)"


def strip_lines(block):
    """Drop the line-range column of doclet output (the first 10 characters of indented lines)."""
    return ["  " + l[10:] if l.startswith(" ") else l for l in block]


def build_outlines(files, show_all, show_lines):
    """Returns {file: [output lines]} for all files (header first)."""
    java = [f for f in files if f.endswith(".java")]
    jblocks, reason = java_outline(java) if java else ({}, None)
    other = [f for f in files if f not in jblocks and not f.endswith(".def")]
    by_file = {}
    if other and shutil.which("ctags") is None:
        print("outline.py: ctags not found. Install it: sudo apt install universal-ctags", file=sys.stderr)
        sys.exit(1)
    if other:
        for t in run_ctags(other):
            by_file.setdefault(t["path"], []).append(t)
    result = {}
    for f in files:
        if f in jblocks:
            block = jblocks[f]
            result[f] = block if show_lines else [block[0]] + strip_lines(block[1:])
        elif f.endswith(".def"):
            result[f] = [file_header(f)] + def_outline(f)
        else:
            note = [f"  (note: {reason or 'javadoc failed for this file'}; ctags outline used)"] if f.endswith(".java") else []
            result[f] = [file_header(f)] + note + ctags_outline(f, by_file.get(f, []), show_all, show_lines)
    return result


def main(argv) -> int:
    show_all = "--all" in argv
    show_lines = "--no-lines" not in argv
    undocumented = "--undocumented" in argv
    paths = [a for a in argv if not a.startswith("--")]
    if not paths:
        print(__doc__)
        return 2
    files = collect_files(paths)
    if not files:
        return 1
    result = build_outlines(files, show_all, show_lines)
    for f in files:
        block = result[f]
        if undocumented:
            body = [l for l in block[1:] if NO_COMMENT in l]
            if not body:
                continue
            block = [block[0]] + body
        print("\n".join(block) + "\n")
    return 0


if __name__ == "__main__":
    exit(main(sys.argv[1:]))
