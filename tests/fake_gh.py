import json
import os
import stat
import sys
from pathlib import Path

SCRIPT = r'''#!{python}
import json
import os
import sys
from pathlib import Path

state = Path(os.environ["FAKE_GH_DIR"])
argv = sys.argv[1:]
stdin = sys.stdin.read() if "--input" in argv else ""
with open(state / "calls.jsonl", "a") as log:
    log.write(json.dumps({{"argv": argv, "stdin": stdin}}) + "\n")
WITH_VALUE = {{"-X", "--hostname", "--input", "-H", "-f", "-F", "--jq", "-R", "--repo"}}


def key_of(words):
    if words[0] == "api":
        method, path, index = "GET", "", 1
        while index < len(words):
            word = words[index]
            if word == "-X":
                method = words[index + 1]
            if word in WITH_VALUE:
                index += 2
                continue
            if not word.startswith("-") and not path:
                path = word.split("?")[0]
            index += 1
        return method + " " + path
    if words[:2] == ["run", "view"]:
        return "run view " + words[2]
    return " ".join(words[:2])


routes = json.loads((state / "routes.json").read_text())
key = key_of(argv)
answer = routes.get(key)
if isinstance(answer, list):
    counts_file = state / "counts.json"
    counts = json.loads(counts_file.read_text()) if counts_file.exists() else {{}}
    index = counts.get(key, 0)
    counts[key] = index + 1
    counts_file.write_text(json.dumps(counts))
    answer = answer[min(index, len(answer) - 1)]
if answer is None:
    sys.stderr.write("fake gh: no route for " + key + "\n")
    sys.exit(1)
body = answer.get("stdout", "")
sys.stdout.write(body if isinstance(body, str) else json.dumps(body))
sys.stderr.write(answer.get("stderr", ""))
sys.exit(answer.get("code", 0))
'''


class FakeGh:
    def __init__(self, folder: Path):
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        self.program = folder / "gh"
        self.program.write_text(SCRIPT.format(python=sys.executable))
        self.program.chmod(self.program.stat().st_mode | stat.S_IXUSR)
        self.routes = {}
        self.save()

    def save(self):
        (self.folder / "routes.json").write_text(json.dumps(self.routes))

    def route(self, key, stdout="", code=0, stderr=""):
        self.routes[key] = {"stdout": stdout, "code": code, "stderr": stderr}
        self.save()

    def route_sequence(self, key, answers):
        self.routes[key] = [{"stdout": stdout, "code": 0, "stderr": ""} for stdout in answers]
        self.save()

    def calls(self):
        log = self.folder / "calls.jsonl"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def environment(self):
        return {"FAKE_GH_DIR": str(self.folder)}

    def apply(self, monkeypatch, admin):
        real = admin.system_program
        found = str(self.program)

        def system_program(name, project=None, environ=os.environ):
            return found if name == "gh" else real(name, project, environ)

        monkeypatch.setattr(admin, "system_program", system_program)
        monkeypatch.setenv("FAKE_GH_DIR", str(self.folder))
