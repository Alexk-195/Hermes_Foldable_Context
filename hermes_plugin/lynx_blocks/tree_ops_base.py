# @file_purpose Small shared pieces of tree_ops: the _Reject exception, block name helpers, loaded-info text, line range union/subtract (split out of tree_ops.py)
# @keywords tree_ops_base _Reject _name _names _loaded_info _short_text _union _subtract rule_tag line ranges loaded size info
"""Helpers shared by :mod:`tree_ops` and :mod:`tree_ops_parts` (split out in ticket 1260; no behavior of its own).

:mod:`tree_ops` imports every name here again, so ``tree_ops._Reject`` and the others keep their old path.
"""

try:
    from . import block_id
    from .ops_parser import rule_tag
except ImportError:  # loaded as top-level modules (tests, loading by file path)
    import block_id
    from ops_parser import rule_tag


class _Reject(Exception):
    """An op is invalid; the message is the reason. ``rule`` (a key of ``ops_parser.RULES``, ticket 1250) is appended as
    ``(rule: <name>)`` so that the rejection names the rule the model was told."""

    def __init__(self, message, rule=None):
        super().__init__(message + (rule_tag(rule) if rule else ""))


def _name(bid):
    return block_id.encode(bid)


def _names(ids):
    return ", ".join(_name(i) for i in ids)


def _loaded_info(segments, parts, total_chars, chars_per_token):
    """Size of an applied LOD: the ``parsed`` dict (per source block and total) and a short phrase for the result
    line. ``segments``: ``(block, first, last, total_lines, whole)``; ``parts``: the rendered text per segment."""
    names = [_name(b) for b, _, _, _, _ in segments]
    per_block, segs = {}, []
    for (b, f, l, _, whole), part, name in zip(segments, parts, names):
        per_block[name] = per_block.get(name, 0) + len(part)
        segs.append({"block": name, "first": f, "last": l, "chars": len(part), "whole": whole})
    tokens = total_chars // chars_per_token
    if len(segments) == 1 and not segments[0][4]:
        b, f, l, _, _ = segments[0]
        text = "loaded %s:%d-%d %d characters (~%d tokens)" % (_name(b), f, l, len(parts[0]), len(parts[0]) // chars_per_token)
    else:
        text = "loaded %d characters (~%d tokens)" % (total_chars, tokens)
        partials = [s for s in segs if not s["whole"]]
        if partials:
            text += " (" + ", ".join("%s:%d-%d %d characters" % (s["block"], s["first"], s["last"], s["chars"])
                                     for s in partials) + ")"
    return {"blocks": per_block, "total": total_chars, "segments": segs}, text


def _short_text(text, limit=80):
    """Stub or focus as shown in a suggested line: at most ``limit`` characters."""
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 3] + "..."


def _union(ranges):
    """Sorted, merged ``(first, last)`` ranges (touching ranges are merged)."""
    out = []
    for f, l in sorted(ranges):
        if out and f <= out[-1][1] + 1:
            out[-1] = (out[-1][0], max(out[-1][1], l))
        else:
            out.append((f, l))
    return out


def _subtract(ranges, taken):
    """``ranges`` (sorted, merged) without the lines in ``taken`` (any ``(first, last)`` list)."""
    out = []
    for f, l in ranges:
        pos = f
        for tf, tl in _union(taken):
            if tl < pos or tf > l:
                continue
            if tf > pos:
                out.append((pos, tf - 1))
            pos = max(pos, tl + 1)
        if pos <= l:
            out.append((pos, l))
    return out
