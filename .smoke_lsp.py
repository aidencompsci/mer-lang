"""Headless JSON-RPC stdio smoke: verify sync kind + queries survive a change,
the TI-5 diagnostics wire path (flag read, publish on open, clear on
flip-off), and the SH-2 signature help round-trip (in-call hint, outside-call
null, mid-typing through the repair)."""
import json
import subprocess
import sys

DIAGNOSTICS = [True]  # the fake client's answer to workspace/configuration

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


def drain_until(predicate):
    """Pump messages until one satisfies predicate; return it. Server→client
    requests (workspace/configuration) are answered inline, so the server
    never blocks on the fake client."""
    while True:
        m = read()
        if m.get("method") == "workspace/configuration" and "id" in m:
            body = json.dumps({"jsonrpc": "2.0", "id": m["id"],
                               "result": [{"diagnostics": DIAGNOSTICS[0]}]})
            proc.stdin.write(f"Content-Length: {len(body)}\r\n\r\n{body}")
            proc.stdin.flush()
            continue
        if m.get("method") == "textDocument/publishDiagnostics":
            PUBLISHED.append(m["params"])
            continue
        if predicate(m):
            return m


def request(method, params):
    global next_id, buf
    next_id += 1
    send(method, params, _id=next_id)
    proc.stdin.write(buf); proc.stdin.flush(); buf = ""
    # pump until a response with our id arrives (answering server→client
    # requests and recording publishes along the way)
    return drain_until(lambda m: m.get("id") == next_id and "result" in m or m.get("id") == next_id and "error" in m)


def notify(method, params):
    global buf
    send(method, params)
    proc.stdin.write(buf); proc.stdin.flush(); buf = ""


next_id = 0
URI = "file:///probe.mylang"
PUBLISHED = []  # textDocument/publishDiagnostics params seen on the wire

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
assert "signatureHelpProvider" in caps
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

# --- TI-5: flag on → didOpen published the (empty) set for clean SRC ---
PUBLISHED.clear()
notify("textDocument/didChange", {"textDocument": {"uri": URI, "version": 2},
                                 "contentChanges": [{"text": CHANGED}]})
request("textDocument/hover", {"textDocument": {"uri": URI}, "position": dict(zip(("line", "character"), lcp(CHANGED, "5.")))})
assert any(p["uri"] == URI for p in PUBLISHED), "flag on: change publishes diagnostics"

# --- TI-5: a bad document → the diagnostic itself, over the wire ---
# (`other` must be *defined* — an undefined callee is no error, partial by
# design; an arity mismatch against a declared signature is)
BAD = SRC.replace("fn double(self: int): self * 2",
                  "fn double(self: int): self * 2\n\nfn other(): 0").replace(
                  "let m = 5.double()", "let m = other(1)")
notify("textDocument/didChange", {"textDocument": {"uri": URI, "version": 3},
                                 "contentChanges": [{"text": BAD}]})
request("textDocument/hover", {"textDocument": {"uri": URI}, "position": dict(zip(("line", "character"), lcp(BAD, "user.get_age()")))})
bad_pub = next((p for p in PUBLISHED if p["uri"] == URI and p.get("diagnostics")), None)
assert bad_pub is not None, "bad doc publishes a non-empty diagnostic set"
d = bad_pub["diagnostics"][0]
print("published diagnostic:", d["message"], d["range"])
assert "other" in d["message"], d["message"]
assert d["severity"] == 1 and d["source"] == "mylang"

# --- TI-5: flag flips off → empty publish clears the squiggles ---
PUBLISHED.clear()
DIAGNOSTICS[0] = False
notify("workspace/didChangeConfiguration", {"settings": {}})
# the config notification is async on the server; pump messages (a hover
# round-trip works as a barrier) until the clearing publish arrives
deadline = 0
import time
while deadline < 50:
    try:
        request("textDocument/hover", {"textDocument": {"uri": URI}, "position": dict(zip(("line", "character"), lcp(BAD, "user.get_age()")))})
    except Exception:
        pass
    clear = next((p for p in PUBLISHED if p["uri"] == URI and p["diagnostics"] == []), None)
    if clear is not None:
        break
    time.sleep(0.05)
    deadline += 1
assert clear is not None, "flip off publishes an empty list to clear"
print("flip-off clear: ok")

# --- hover still works after all that ---
r = request("textDocument/hover", {"textDocument": {"uri": URI}, "position": dict(zip(("line", "character"), lcp(BAD, "user.get_age()")))})
assert r["result"] is not None, "hover after change"
print("hover after change: ok ->", r["result"]["contents"]["value"].splitlines()[1])

# --- completion mid-word after change: user.get_| ---
r = request("textDocument/completion", {"textDocument": {"uri": URI}, "position": dict(zip(("line", "character"), lcp(BAD, "user.get_", after=True)))})
labels = sorted(i["label"] for i in r["result"]["items"]) if isinstance(r.get("result"), dict) and r["result"].get("items") else (r.get("result") or [])
print("completion mid-word after change:", labels)
assert "get_age" in labels and "age" in labels

# --- signature help over the wire (SH-2) ---
def sigpos(text, needle, after=True):
    return dict(zip(("line", "character"), lcp(text, needle, after=after)))

r = request("textDocument/signatureHelp",
            {"textDocument": {"uri": URI}, "position": sigpos(BAD, "user.get_age(")})
assert r["result"] is not None, "sig help inside user.get_age()"
sig = r["result"]
print("sig help in-call:", sig["signatures"][0]["label"], "active:", sig.get("activeParameter"))
assert sig["signatures"][0]["label"] == "get_age(self: User) -> int", sig
assert sig["signatures"][0]["parameters"][0]["label"] == "self: User"
assert sig["activeSignature"] == 0 and sig["activeParameter"] is None, sig
# the active index rides the signature too (Neovim reads it there first)
assert sig["signatures"][0]["activeParameter"] is None, sig

r = request("textDocument/signatureHelp",
            {"textDocument": {"uri": URI}, "position": sigpos(BAD, "User{age: 10", after=False)})
assert r["result"] is None, "sig help outside any call is null"
print("sig help outside call: null")

# a call with an explicit argument -> a real (non-null) active index rides
# both the result and the signature, over the wire
WITHARG = SRC.replace("let m = 5.double()", "let m = get_age(user)")
notify("textDocument/didChange", {"textDocument": {"uri": URI, "version": 5},
                                  "contentChanges": [{"text": WITHARG}]})
li, ci = lcp(WITHARG, "get_age(user")
r = request("textDocument/signatureHelp",
            {"textDocument": {"uri": URI},
             "position": {"line": li, "character": ci + len("get_age(") + 1}})
assert r["result"] is not None, "sig help inside get_age(user)"
sig = r["result"]
print("sig help explicit arg:", sig["signatures"][0]["label"], "active:", sig.get("activeParameter"))
assert sig["signatures"][0]["activeParameter"] == 0, sig
assert sig["activeParameter"] == 0, sig

# --- mid-typing: the unparseable text still hints, through the repair ---
BROKEN2 = SRC.replace("let m = 5.double()", "let m = 5.double(")
notify("textDocument/didChange", {"textDocument": {"uri": URI, "version": 4},
                                  "contentChanges": [{"text": BROKEN2}]})
r = request("textDocument/signatureHelp",
            {"textDocument": {"uri": URI}, "position": sigpos(BROKEN2, "5.double(")})
assert r["result"] is not None, "sig help mid-typing (repair)"
sig = r["result"]
print("sig help mid-typing:", sig["signatures"][0]["label"], "active:", sig.get("activeParameter"))
assert sig["signatures"][0]["label"] == "double(self: int) -> int", sig
assert sig["activeParameter"] is None, sig

proc.stdin.close()
try:
    proc.wait(timeout=5)
except subprocess.TimeoutExpired:
    proc.kill()
print("SMOKE OK")