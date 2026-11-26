"""Headless JSON-RPC stdio smoke: verify sync kind + queries survive a change."""
import json
import subprocess
import sys

REPO = "/home/localuser/code/lang/mylang/mylang-fork"
SRC = """type User {
  age: int,
}

fn get_age(self: User): self.age

fn double(self: int): self * 2

fn probe() {
  let user = User{age: 10}
  let n = user.get_age()
  let m = 5.double()
}
"""
CHANGED = SRC.replace("let m = 5.double()", "let m2 = 5.double()")

proc = subprocess.Popen(
    [sys.executable, "-m", "src.lsp.server"],
    cwd=REPO, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    text=True,
)
buf = ""


def send(method, params, _id=None):
    global buf
    msg = {"jsonrpc": "2.0", "method": method, "params": params}
    if _id is not None:
        msg["id"] = _id
    body = json.dumps(msg)
    buf += f"Content-Length: {len(body)}\r\n\r\n{body}"


def read():
    # read one length-prefixed JSON message from stdout
    headers = {}
    while True:
        line = proc.stdout.readline()
        if line in ("\r\n", "\n", ""):
            break
        k, _, v = line.partition(":")
        headers[k.strip().lower()] = v.strip()
    n = int(headers["content-length"])
    return json.loads(proc.stdout.read(n))


def request(method, params):
    global next_id, buf
    next_id += 1
    send(method, params, _id=next_id)
    proc.stdin.write(buf); proc.stdin.flush(); buf = ""
    # pump until a response with our id arrives
    while True:
        m = read()
        if m.get("id") == next_id:
            return m


def notify(method, params):
    global buf
    send(method, params)
    proc.stdin.write(buf); proc.stdin.flush(); buf = ""


next_id = 0
URI = "file:///probe.mylang"

# --- initialize ---
r = request("initialize", {"processId": None, "rootUri": "file://" + REPO, "capabilities": {}})
caps = r["result"]["capabilities"]
sync = caps.get("textDocumentSync")
print("sync kind:", sync)
assert sync.get("change") == 1, f"expected Full (change: 1), got {sync}"
triggers = (caps.get("completionProvider") or {}).get("triggerCharacters")
print("completion triggers:", triggers)
assert triggers == ["."], f"expected '.' trigger, got {triggers}"
assert "hoverProvider" in caps and "definitionProvider" in caps
assert "referencesProvider" in caps and "completionProvider" in caps
notify("initialized", {})

def lcp(text, needle, line_offset=0, after=False):
    """(line, col) of the first occurrence of needle in text — computed, not
    hand-tracked, so editing SRC above never shifts these silently."""
    lines = text.split("\n")
    i = text.split("\n").index(next(l for l in lines if needle in l))
    return i + line_offset, lines[i].index(needle) + (len(needle) if after else 0)


# --- open, hover works ---
notify("textDocument/didOpen", {"textDocument": {"uri": URI, "languageId": "mylang", "version": 1, "text": SRC}})
r = request("textDocument/hover", {"textDocument": {"uri": URI}, "position": dict(zip(("line", "character"), lcp(SRC, "user.get_age()")))})
assert r["result"] is not None, "hover after open"
print("hover after open: ok ->", r["result"]["contents"]["value"].splitlines()[1])

# --- change: full text, then hover still works ---
notify("textDocument/didChange", {"textDocument": {"uri": URI, "version": 2},
                                 "contentChanges": [{"text": CHANGED}]})
r = request("textDocument/hover", {"textDocument": {"uri": URI}, "position": dict(zip(("line", "character"), lcp(CHANGED, "user.get_age()")))})
assert r["result"] is not None, "hover after change"
print("hover after change: ok ->", r["result"]["contents"]["value"].splitlines()[1])

# --- completion mid-word after change: user.get_| ---
r = request("textDocument/completion", {"textDocument": {"uri": URI}, "position": dict(zip(("line", "character"), lcp(CHANGED, "user.get_", after=True)))})
labels = sorted(i["label"] for i in r["result"]["items"]) if isinstance(r.get("result"), dict) and r["result"].get("items") else (r.get("result") or [])
print("completion mid-word after change:", labels)
assert "get_age" in labels and "age" in labels

# --- completion after 5. ---
r = request("textDocument/completion", {"textDocument": {"uri": URI}, "position": dict(zip(("line", "character"), lcp(CHANGED, "5.", after=True)))})
labels = sorted(i["label"] for i in r["result"]["items"]) if isinstance(r.get("result"), dict) and r["result"].get("items") else (r.get("result") or [])
print("completion after 5. :", labels)
assert "double" in labels, "5.double() needs fn double in the document"
proc.stdin.close()
print("SMOKE OK")
proc.stdin.close()
print("SMOKE OK")