import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
POSIX_ONLY_MODULES = {"fcntl", "termios", "tty", "pty", "pwd", "grp", "resource"}
IMPORT_EACH_FIRST = """
import importlib, json, pkgutil, sys
import arty_cli
failures = {}
for name in sorted(found.name for found in pkgutil.iter_modules(arty_cli.__path__) if found.name != "__main__"):
    for loaded in [key for key in sys.modules if key.split(".")[0] == "arty_cli"]:
        del sys.modules[loaded]
    try:
        importlib.import_module(f"arty_cli.{name}")
    except ImportError as error:
        failures[name] = {"missing": getattr(error, "name", None), "text": str(error)}
print(json.dumps(failures))
"""


def test_every_module_can_be_the_first_one_imported():
    finished = subprocess.run([sys.executable, "-c", IMPORT_EACH_FIRST], cwd=ROOT, capture_output=True, text=True,
                              timeout=600)
    assert finished.returncode == 0, finished.stderr
    failures = json.loads(finished.stdout.splitlines()[-1])
    assert {name: found["text"] for name, found in failures.items()
            if found["missing"] not in POSIX_ONLY_MODULES} == {}
