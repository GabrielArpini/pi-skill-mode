#!/usr/bin/env python3
import json, os, pathlib, queue, re, shutil, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

EXTENSION = pathlib.Path(__file__).resolve().parent.parent / "extensions" / "skill-mode.ts"
PI = shutil.which("pi") or sys.exit("`pi` is not on PATH")
SCRATCH = pathlib.Path(tempfile.mkdtemp(prefix="skill-mode-test-"))
REQUESTS, FAILURES = [], []


class FakeModel(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        REQUESTS.append(json.loads(self.rfile.read(int(self.headers["content-length"]))))
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        for delta, finish in (({"role": "assistant", "content": "ok " * 40}, None), ({}, "stop")):
            chunk = {"id": "x", "object": "chat.completion.chunk", "model": "m",
                     "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")


SERVER = ThreadingHTTPServer(("127.0.0.1", 0), FakeModel)
threading.Thread(target=SERVER.serve_forever, daemon=True).start()


def check(name, got, want):
    if got == want:
        print(f"  ok    {name}")
    else:
        FAILURES.append(name)
        print(f"  FAIL  {name}: got {got!r}, want {want!r}")


def machine(skills=("alpha", "beta"), config=None, mid=False):
    root = pathlib.Path(tempfile.mkdtemp(dir=SCRATCH))
    agent = root / "agent"
    (agent / "skills").mkdir(parents=True)
    (root / "work").mkdir()
    for name in skills:
        (agent / "skills" / name).mkdir()
        (agent / "skills" / name / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: test skill\n---\nMARKER-{name}-END\n")
    (agent / "models.json").write_text(json.dumps({"providers": {"fake": {
        "baseUrl": f"http://127.0.0.1:{SERVER.server_port}/v1", "api": "openai-completions", "apiKey": "x",
        "models": [{"id": "m", "compat": {"supportsMidConvoSystemMessages": mid}}]}}}))
    (agent / "settings.json").write_text(json.dumps({"compaction": {"keepRecentTokens": 1}}))
    if config is not None:
        (agent / "skill-mode.json").write_text(config)
    return root


def default(name):
    return json.dumps({"defaultSkill": name})


def config_of(root):
    path = root / "agent" / "skill-mode.json"
    return json.loads(path.read_text()) if path.exists() else None


def invocation(root, args, before=()):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("PI_") and not k.endswith(("_API_KEY", "_TOKEN"))}
    env.update(HOME=str(root), PI_CODING_AGENT_DIR=str(root / "agent"), PI_OFFLINE="1")
    extensions = [arg for path in (*before, EXTENSION) for arg in ("-e", str(path))]
    return [PI, "--no-extensions", *extensions, "--no-context-files", "--no-mcp", "--model", "fake/m", *args], env


def markers():
    return sorted(re.findall(r"MARKER-(\w+)-END", json.dumps(REQUESTS[-1]["messages"])))


class Session:
    def __init__(self, root, *args, before=()):
        command, env = invocation(root, ["--mode", "rpc", "--session-dir", str(root / "sessions"), *args], before)
        self.process = subprocess.Popen(command, env=env, cwd=root / "work", stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.lines, self.ui, self.count = queue.Queue(), [], 0
        threading.Thread(target=lambda: [self.lines.put(l) for l in self.process.stdout], daemon=True).start()

    def __enter__(self):
        return self

    def __exit__(self, *error):
        self.process.stdin.close()
        try:
            self.process.wait(10)
        except subprocess.TimeoutExpired:
            self.process.kill()

    def send(self, message):
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()

    def wait(self, matches):
        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                message = json.loads(self.lines.get(timeout=0.2))
            except (queue.Empty, ValueError):
                continue
            if message.get("type") == "extension_ui_request":
                self.ui.append(message)
            if matches(message):
                return message
        raise TimeoutError(f"pi did not answer; last UI events: {self.ui[-3:]}")

    def call(self, kind, **fields):
        self.count += 1
        ident = str(self.count)
        self.send({"id": ident, "type": kind, **fields})
        reply = self.wait(lambda m: m.get("type") == "response" and m.get("id") == ident)
        if not reply["success"]:
            raise RuntimeError(reply)
        return reply.get("data")

    def command(self, text):
        self.call("prompt", message=text)

    def ask(self, text="hi"):
        before = len(REQUESTS)
        self.command(text)
        self.wait(lambda m: m.get("type") == "agent_settled")
        assert len(REQUESTS) > before, "no model request"
        return markers()

    def pick(self, text, value):
        self.send({"id": "pick", "type": "prompt", "message": text})
        question = self.wait(lambda m: m.get("method") == "select")
        self.send({"type": "extension_ui_response", "id": question["id"], "value": value})
        self.wait(lambda m: m.get("type") == "response" and m.get("id") == "pick")
        return question

    def badge(self):
        values = [u.get("statusText") for u in self.ui if u["method"] == "setStatus"]
        return values[-1] if values else None

    def errors(self):
        return [u["message"] for u in self.ui if u["method"] == "notify" and u.get("notifyType") == "error"]


def print_mode(root, *args):
    command, env = invocation(root, ["-p", "--no-session", *args, "hi"])
    return subprocess.run(command, env=env, cwd=root / "work", capture_output=True, text=True, timeout=60)


print("fresh install")
root = machine()
with Session(root) as s:
    check("no skill is sent", s.ask(), [])
    check("no badge", s.badge(), None)
    check("no error", s.errors(), [])
check("no config file is created", config_of(root), None)

print("choose, switch, turn off")
for mid in (False, True):
    with Session(machine(mid=mid)) as s:
        s.ask()
        s.command("/skill-mode alpha")
        check(f"selected (mid-conversation={mid})", s.ask(), ["alpha"])
        check("badge", s.badge(), "Mode: alpha")
        s.command("/skill-mode beta")
        check(f"switch leaves no old text (mid-conversation={mid})", s.ask(), ["beta"])
        s.command("/skill-mode off")
        check(f"off leaves no old text (mid-conversation={mid})", s.ask(), [])
        s.command("/skill-mode alpha")
        check(f"on again, sent once (mid-conversation={mid})", s.ask(), ["alpha"])

print("default")
root = machine()
with Session(root) as s:
    s.command("/skill-mode default alpha")
    check("saved to the config file", config_of(root), {"defaultSkill": "alpha"})
    check("applied to this session", s.ask(), ["alpha"])
with Session(root) as s:
    check("loaded by the next process", s.ask(), ["alpha"])
    s.command("/skill-mode beta")
    s.ask()
    s.call("new_session")
    check("loaded again after /new", s.ask(), ["alpha"])
    s.command("/skill-mode default off")
    check("removed from the config file", config_of(root), {})
    check("current session unchanged", s.ask(), ["alpha"])
with Session(root) as s:
    check("next process has no mode", s.ask(), [])

root = machine(config=json.dumps({"defaultSkill": "alpha", "other": 1}))
with Session(root) as s:
    s.command("/skill-mode default beta")
    check("unknown keys are kept", config_of(root), {"defaultSkill": "beta", "other": 1})
    s.command("/skill-mode default nope")
    check("unknown name is not saved", config_of(root), {"defaultSkill": "beta", "other": 1})

root = machine(config=default("alpha"))
with Session(root) as s:
    s.command("/skill-mode default off")
    check("removing the default before the first prompt keeps this session", s.ask(), ["alpha"])
    s.command("/skill-mode nope")
    check("a mistyped name keeps the current skill", s.ask(), ["alpha"])

print("picker")
root = machine()
with Session(root) as s:
    s.pick("/skill-mode", "beta")
    check("session choice", s.ask(), ["beta"])
    check("session choice is not saved as default", config_of(root), None)
    question = s.pick("/skill-mode default", "alpha")
    check("default picker offers off", sorted(question["options"]), ["alpha", "beta", "off"])
    check("default choice saved", config_of(root), {"defaultSkill": "alpha"})

print("saved session choice beats the default")
for choice, want in (("beta", ["beta"]), ("off", [])):
    root = machine(config=default("alpha"))
    with Session(root) as s:
        s.command(f"/skill-mode {choice}")
        s.ask()
    with Session(root, "-c") as s:
        check(f"resume after choosing {choice}", s.ask(), want)

print("--skill-mode")
root = machine()
with Session(root) as s:
    s.command("/skill-mode alpha")
    s.ask()
with Session(root, "-c", "--skill-mode", "beta") as s:
    s.call("get_state")
    check("badge shows the flag's skill before the first prompt", s.badge(), "Mode: beta (pending)")
    check("flag beats the saved choice", s.ask(), ["beta"])
with Session(machine(config=default("alpha")), "--skill-mode", "beta") as s:
    check("beats the default", s.ask(), ["beta"])
    s.call("new_session")
    check("still applies after /new", s.ask(), ["beta"])
with Session(machine(config=default("alpha")), "--skill-mode", "typo") as s:
    check("unknown name activates nothing", s.ask(), [])
    s.ask()
    check("unknown name is reported once", len(s.errors()), 1)
    check("badge", s.badge(), "Mode: unavailable")
result = print_mode(machine(), "--skill-mode", "typo")
check("print mode exits 1 for an unknown name", (result.returncode, "typo" in result.stderr), (1, True))
result = print_mode(machine())
check("print mode is silent without config", (result.returncode, result.stderr), (0, ""))
result = print_mode(machine(config=default("alpha")))
check("print mode loads the default", (result.returncode, markers()), (0, ["alpha"]))

print("bad config")
with Session(machine(config=default("gone"))) as s:
    check("missing default skill activates nothing", s.ask(), [])
    check("and is reported", ['"gone"' in e for e in s.errors()], [True])
root = machine(config="{not json")
with Session(root) as s:
    check("broken file activates nothing", s.ask(), [])
    check("broken file is reported", len(s.errors()), 1)
    s.command("/skill-mode default alpha")
    check("broken file is not overwritten", (root / "agent/skill-mode.json").read_text(), "{not json")

print("next to other extensions")
others = {
    "adds a section": 'e.systemPromptOptions.sections.other = "OTHER-TEXT";',
    "replaces the prompt": 'return { systemPrompt: e.systemPrompt + "\\nOTHER-TEXT" };',
}
for kind, body in others.items():
    for other_first in (True, False):
        for mid in (False, True):
            root = machine(mid=mid)
            other = root / "other.ts"
            other.write_text(f'export default (pi) => {{ pi.on("before_agent_start", (e) => {{ {body} }}); }};')
            before = (other,) if other_first else ()
            after = () if other_first else ("-e", str(other))
            label = f"other {kind}, loaded {'first' if other_first else 'last'}, mid-conversation={mid}"
            with Session(root, *after, before=before) as s:
                s.command("/skill-mode alpha")
                first = s.ask()
                s.command("/skill-mode beta")
                second = s.ask()
                kept = "OTHER-TEXT" in json.dumps(REQUESTS[-1]["messages"])
                s.command("/skill-mode off")
                third = s.ask()
            check(label, (first, second, third, kept), (["alpha"], ["beta"], [], True))

print("compaction, reload, tree, fork")
for mid in (False, True):
    root = machine(mid=mid)
    helper = root / "helper.ts"
    helper.write_text('export default (pi) => {'
                      ' pi.registerCommand("t-reload", { handler: async (a, ctx) => { await ctx.reload(); } });'
                      ' pi.registerCommand("t-tree", { handler: async (id, ctx) => { await ctx.navigateTree(id); } }); };')
    with Session(root, "-e", str(helper)) as s:
        s.command("/skill-mode alpha")
        s.ask("one " * 50)
        s.ask("two " * 50)
        s.call("compact")
        check(f"after compaction (mid-conversation={mid})", s.ask(), ["alpha"])
        s.command("/skill-mode beta")
        check("switch after compaction", s.ask(), ["beta"])
        s.command("/t-reload")
        check("after /reload", s.ask(), ["beta"])
        first = s.call("get_fork_messages")["messages"][0]["entryId"]
        s.command(f"/t-tree {first}")
        check("tree jump back to the first message restores its mode", s.ask(), ["alpha"])
        s.call("fork", entryId=s.call("get_fork_messages")["messages"][0]["entryId"])
        check("fork from the first message", s.ask(), ["alpha"])

SERVER.shutdown()
shutil.rmtree(SCRATCH, ignore_errors=True)
print(f"\n{len(FAILURES)} failed" if FAILURES else "\nall passed")
sys.exit(bool(FAILURES))
