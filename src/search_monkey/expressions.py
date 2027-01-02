"""Runs a recipe's jq expressions, walled off: a recipe is made by someone else.

jq can read environment variables and files, and can run for ever. So each expression runs in a process of its own,
with an empty environment and limits on time and memory, and may not load modules.
"""

import json
import os
import re
import subprocess
import sys

SECONDS = 5
MEMORY = 512 * 1024 * 1024
LARGEST = 4 * 1024 * 1024  # of a result
TEXTS = re.compile(r'"(?:\\.|[^"\\])*"')
FILES = re.compile(r"\b(import|include|modulemeta)\b", re.ASCII)

WORKER = """
import json, sys
import jq
try:
    import resource
    resource.setrlimit(resource.RLIMIT_AS, (%d, %d))
    resource.setrlimit(resource.RLIMIT_NOFILE, (3, 3))  # so that nothing more can be opened
except (ImportError, ValueError, OSError):
    pass
program, data, names = json.load(sys.stdin)
try:
    print(json.dumps(jq.compile(program, args=names).input_value(data).first()))
except StopIteration:
    print("null")
except ValueError as exc:
    sys.exit(str(exc))
""" % (MEMORY, MEMORY)


class ExpressionError(ValueError):
    pass


def evaluate(program: str, data, names: dict):
    """The first result of program for data. names: the variables, such as context for $context."""
    # Words inside quotes are only words, unless the quotes work something out, or a comment makes it unclear which are inside.
    code = TEXTS.sub('""', program)
    if "\\(" in program or "#" in code:
        code = program
    if FILES.search(code):
        raise ExpressionError("An expression may not load modules")
    try:
        done = subprocess.run(
            [sys.executable, "-I", "-c", WORKER], input=json.dumps([program, data, names]), env={name: os.environ[name] for name in ("SystemRoot",) if name in os.environ},  # Windows needs it
            capture_output=True, text=True, timeout=SECONDS,
        )
    except subprocess.TimeoutExpired:
        raise ExpressionError(f"{program!r} took too long") from None
    if done.returncode or len(done.stdout) > LARGEST:
        said = (done.stderr.strip().splitlines() or ["it gives too much"])[-1]
        raise ExpressionError(f"Cannot work out {program!r}: {said[:200]}")
    return json.loads(done.stdout)
