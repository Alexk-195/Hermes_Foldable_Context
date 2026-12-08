# @file_purpose Test helper: a fake Hermes conversation (rows with message_uid, request copy with system head) for message_blocks, context_ops_tool and engine tests
# @keywords Conv conversation helper fake rows message_uid api request system head is_real_user tool_call_id test helper
import json
import uuid


def real_user(msg):
    """Stand-in for Hermes' real user test: user rows that are not marked as injected."""
    return msg.get("role") == "user" and not msg.get("injected")


class Conv:
    """Conversation rows as Hermes keeps them; ``request()`` builds the request copy (system first, no ids)."""

    def __init__(self, system="SYS"):
        self.system = system
        self.rows = []
        self.n = 0

    def add(self, role, content="", uid=True, **extra):
        row = {"role": role, "content": content}
        row.update(extra)
        if uid:
            row["message_uid"] = uuid.uuid4().hex
        self.rows.append(row)
        return row

    def user(self, text, **kw):
        return self.add("user", text, **kw)

    def assistant(self, text="", **kw):
        return self.add("assistant", text, **kw)

    def call(self, name="tool", args=None, result="result", call_id=None, text="", result_uid=True, **kw):
        """An assistant row with one tool call and its result row; returns (assistant, tool)."""
        self.n += 1
        cid = call_id or "call_%d" % self.n
        a = self.add("assistant", text, tool_calls=[{"id": cid, "type": "function", "function": {
            "name": name, "arguments": json.dumps(args or {"n": self.n})}}], **kw)
        t = self.add("tool", result, tool_call_id=cid, uid=result_uid)
        return a, t

    def request(self, rows=None):
        """Request copy: the system message plus a copy of every row without ``message_uid`` (stripped like Hermes)."""
        rows = self.rows if rows is None else rows
        return [{"role": "system", "content": self.system}] + [
            {k: v for k, v in r.items() if k != "message_uid"} for r in rows]

    def clones(self):
        return [dict(r) for r in self.rows]
