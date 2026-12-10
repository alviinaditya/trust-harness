"""Output guard (escaping, reserved lines), say_result, die and small text helpers."""

from __future__ import annotations

import contextlib
import re
import sys
import unicodedata


MAX_LISTED = 40


ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


# Output lines that start like this are the trust protocol or a gate result: only say_reserved (trust protocol, NEXT) and say_result (harness's own result lines) may print one.
# Any line that merely looks like one (indented, "NEXT:", "- RESULT", any case) or tells the reader to run something is neutralized too.
RUN_YOURSELF = re.compile(r"run yourself", re.I)


LOOKALIKE = re.compile(r"^[\W\d_]*(untrusted|next|trusted|trust|result|pass|fail|verified|verdict|state|skipped|reason|evidence"
                       r"|converged|not converged|spec|commit footer)\b|" + RUN_YOURSELF.pattern, re.I)


INVISIBLE = ("Mn", "Me", "Cf")


def escape_controls(text: str, keep_newline: bool = False) -> str:
    """text with every control, line-breaking or invisible character (categories Mn, Me, Cf) escaped (a newline stays when keep_newline)."""
    return "".join(c if (c.isprintable() and unicodedata.category(c) not in INVISIBLE) or (keep_newline and c == "\n")
                   else c.encode("unicode_escape").decode() for c in text)


class LineGuard:
    """Stands in for stdout or stderr: escapes control characters, and prefixes with '> ' every line that
    starts like a trust line, so no text a repo supplies can forge one. Lines are held until complete."""

    def __init__(self, stream):
        self.stream = stream
        self.held = ""

    def write(self, text: str) -> int:
        *lines, self.held = (self.held + escape_controls(text, keep_newline=True)).split("\n")
        for line in lines:
            self.stream.write(self.safe(line) + "\n")
        return len(text)

    @staticmethod
    def safe(line: str) -> str:
        return "> " + line if LOOKALIKE.search(line) else line

    def say(self, line: str) -> None:
        self.finish()
        self.stream.write(escape_controls(line) + "\n")

    def finish(self) -> None:
        if self.held:
            self.stream.write(self.safe(self.held) + "\n")
            self.held = ""

    def flush(self) -> None:
        self.stream.flush()

    def __getattr__(self, name: str):
        return getattr(self.stream, name)


@contextlib.contextmanager
def guarded_output():
    real = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = LineGuard(real[0]), LineGuard(real[1])
    try:
        yield
    finally:
        sys.stdout.finish()
        sys.stderr.finish()
        sys.stdout, sys.stderr = real


def say_reserved(line: str) -> None:
    """Print a reserved line (trust protocol or a NEXT instruction from the trust code or harness): the one way past the guard."""
    sys.stdout.say(line)


def say_result(line: str) -> None:
    """Print a result line of harness.py itself past the guard, unless it tells the reader to run something: it may carry repo text, so it stays guarded."""
    if RUN_YOURSELF.search(line):
        print(line)
    else:
        sys.stdout.say(line)


def die(message: str) -> None:
    print(f"ERROR: {escape_controls(message)}", file=sys.stderr)
    sys.exit(2)


def print_list(items: list[str], indent: str = "  ") -> None:
    for item in items[:MAX_LISTED]:
        print(f"{indent}{one_line(item)}")
    if len(items) > MAX_LISTED:
        print(f"{indent}... +{len(items) - MAX_LISTED} more")


def tail(text: str, lines: int) -> str:
    clean = ANSI.sub("", text).rstrip().splitlines()
    return "\n".join(clean[-lines:])


def one_line(text: str) -> str:
    """text with control characters escaped, so a command can never fake an output line."""
    return escape_controls(text)


def report(title: str, problems: list[str]) -> int:
    print(f"{'OK  ' if not problems else 'WARN'} {one_line(title)}: {len(problems)}")
    print_list(problems, indent="     ")
    return len(problems)


def frontmatter(text: str) -> str:
    match = re.match(r"---\n(.*?)\n---\n", text, re.S)
    return match.group(1) if match else ""
