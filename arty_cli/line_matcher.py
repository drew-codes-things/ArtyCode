import json
import re
import sys

MATCHED_LINE_CHARS = 5000
SHOWN_LINE_CHARS = 2000


def matching_lines(expression, path: str):
    try:
        with open(path, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except (UnicodeDecodeError, OSError):
        return
    for number, line in enumerate(lines, start=1):
        if expression.search(line[:MATCHED_LINE_CHARS]):
            yield number, line[:SHOWN_LINE_CHARS]


def main() -> int:
    request = json.load(sys.stdin)
    expression = re.compile(request["pattern"])
    for index, path in enumerate(request["files"]):
        for number, line in matching_lines(expression, path):
            sys.stdout.write(json.dumps([index, number, line]) + "\n")
        sys.stdout.write(json.dumps({"file": index}) + "\n")
        sys.stdout.flush()
    sys.stdout.write(json.dumps({"done": True}) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
