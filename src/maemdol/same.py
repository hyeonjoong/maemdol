"""Decide when two commands, two errors or two results are the same in all but the details."""

from __future__ import annotations

import re
import zlib

SCAN = 20_000  # characters of one output that are looked at, half from each end
LINE = 400  # characters of one line that are looked at. This also keeps every pattern below fast on hostile text.


def digest(text: str) -> str:
    """A short fingerprint. Loading hashlib takes 5 ms per hook, and a clash here would cost one needless note at worst."""
    data = text.encode("utf-8", "replace")
    return f"{zlib.crc32(data):08x}{zlib.adler32(data):08x}{len(data):x}"


ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
DETAILS = [
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "<id>"),
    (re.compile(r"\b0x[0-9a-f]+\b", re.I), "<address>"),
    (re.compile(r"\b\d{4}-\d\d-\d\d(?:[T ]\d\d:\d\d(?::\d\d)?(?:[.,]\d+)?(?:Z|[+-]\d\d:?\d\d)?)?"), "<time>"),
    (re.compile(r"\b\d{1,2}:\d\d:\d\d(?:[.,]\d+)?\b"), "<time>"),
    (re.compile(r"\b\d+(?:\.\d+)?\s?(?:ms|us|ns|s|sec|secs|seconds?|minutes?|min|m)\b"), "<duration>"),
    (re.compile(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}\b"), "<id>"),
]
# A folder path is cut down to the file name, so that a different file stays a different error.
FOLDERS = re.compile(r"(?:[A-Za-z]:)?(?:[\w.@~+-]*[\\/])+(?=[\w.@~+<-])")
LINE_NUMBER = re.compile(r"(?<=[\w)\]>]):\d+(?::\d+)?\b|\bline \d+|\(\d+,\d+\)", re.I)
NUMBER = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)*(?!\w|\.\w)")  # not the digits in a name: m1.py and m2.py are two files
VALUES = re.compile(r"assert|expect|receiv|actual|\bgot\b|\bwant\b|==|!=", re.I)


def plain(line: str) -> str:
    """One line without the parts that change from run to run."""
    line = ANSI.sub("", line)
    for pattern, name in DETAILS:
        line = pattern.sub(name, line)
    line = LINE_NUMBER.sub("", FOLDERS.sub("", line))
    if not VALUES.search(line):  # "expected 5, got 3" and "expected 5, got 4" are not the same error
        line = NUMBER.sub("N", line)
    return " ".join(line.split())


ERROR = re.compile(
    r"^E\s{2,}|\b\w*(?:Error|Exception)\b|\berror(?:\[\w+\]|\s\w+\d+)?:|\bfatal:|^FAILED\b|^--- FAIL|\bpanic|ERR!|not found|no such file|"
    r"permission denied|\bcannot\b|\bcould not\b|\bunable to\b|\bundefined\b|\bunexpected\b|\bdenied\b|\brefused\b|\btimed out\b|\brate limit",
    re.I,
)
FAILED = re.compile(r"\s*(?:Exit code (?!0\b)\d+|<tool_use_error>|Command timed out|Error:|InputValidationError)")
TRACE = re.compile(r"^Traceback \(most recent call last\)|^error(?:\[\w+\]|\s\w+\d+)?: ", re.M)
TRANSIENT = re.compile(
    r"rate.?limit|too many requests|\b(?:http|status|code|error)\b\W{0,3}(?:code\W{0,3})?(?:429|502|503|504|529)\b|service unavailable|bad gateway|gateway time|overloaded|"
    r"temporarily unavailable|try again (?:later|in)|econnreset|etimedout|econnrefused|connection (?:reset|refused)|timed out|could not resolve (?:host|proxy)|name resolution|network is unreachable",
    re.I,
)
CURL_DOWN = re.compile(r"\s*Exit code (?:6|7|28|35|52|56)\b")  # curl -s says only this when the other side does not answer


LETTERS = str.maketrans("0123456789abcdef", "ghijklmnopqrstuv")


def _rest(text: str) -> str:
    """A fingerprint in letters only, so that plain() does not take it for an id and drop it."""
    return f"#{digest(text).translate(LETTERS)}"


def clip(text: str) -> str:
    """The part that is looked at, without blank lines. What is left out goes in as a fingerprint, so that a difference there still counts."""
    if len(text) > SCAN:
        text = text[: SCAN // 2] + f"\n{_rest(text[SCAN // 2 : -SCAN // 2])}\n" + text[-SCAN // 2 :]
    return "\n".join(x if len(x) <= LINE else f"{x[:LINE]} {_rest(x[LINE:])}" for x in text.splitlines() if x.strip())


def raw_error_lines(text: str) -> list[str]:
    lines = [x for x in clip(text).splitlines() if not FAILED.fullmatch(x)]
    return [x for x in lines if ERROR.search(x)] or lines[-5:]


def error_lines(text: str) -> list[str]:
    return sorted({plain(x) for x in raw_error_lines(text)})[:40]


def amount(text: str) -> int:
    """How many errors there are: the number the program gives itself, or else the lines about errors."""
    said = re.findall(r"\b(\d{1,9}) errors?\b", clip(text))
    return int(said[-1]) if said else len(raw_error_lines(text))


def place(text: str) -> int:
    """The first line number in the lines about errors, 0 if there is none."""
    for line in raw_error_lines(text):
        if m := LINE_NUMBER.search(line):
            return int(re.search(r"\d+", m[0])[0])
    return 0


def temporary(text: str, group: str) -> bool:
    return bool(TRANSIENT.search("\n".join(raw_error_lines(text))) or group == "curl" and CURL_DOWN.match(text))


def failed(text: str) -> bool:
    """Failures of a tool, and failures that a pipe such as "pytest | tail" hides from the exit code."""
    if FAILED.match(text) or TRACE.search(clip(text)):
        return True
    counts = test_counts(text)
    return bool(counts and counts[0])


def error_key(text: str) -> str:
    code = re.match(r"\s*Exit code (\d+)", text)
    return digest("\n".join(error_lines(text)) or f"exit {code[1] if code else '?'}")


def error_name(text: str) -> str:
    """A short name that is safe to repeat: never free text from the output."""
    names = re.findall(r"\b([A-Z][A-Za-z]{2,40}(?:Error|Exception))\b", clip(text))
    code = re.match(r"\s*Exit code (\d+)", text)
    return names[-1] if names else f"exit code {code[1]}" if code else "failure"


def test_counts(text: str) -> tuple[int, int] | None:
    """(failing, passing) from the last test summary in the output, for pytest, unittest, jest, vitest, mocha, cargo and go."""
    text = ANSI.sub("", clip(text))
    for line in reversed(text.splitlines()):
        if re.match(r"\s*(?:Test Suites|Test Files|Snapshots):?\s", line):
            continue
        bad = [int(n) for n in re.findall(r"\b(\d+) (?:failed|failing|errors?)\b(?=\s*(?:,|;|\||in\b|$|\())", line)]
        good = re.search(r"\b(\d+) (?:passed|passing)\b", line)
        if good or (bad and re.search(r"\b\d+ (?:failed|failing)\b", line)):
            if "failing" in line and not good:  # mocha puts the two counts on two lines
                good = re.search(r"\b(\d+) passing\b", text)
            return sum(bad), int(good[1]) if good else 0
        if m := re.match(r"FAILED \((.*)\)\s*$", line):
            wrong = sum(int(n) for n in re.findall(r"(?:failures|errors)=(\d+)", m[1]))
            ran = re.search(r"^Ran (\d+) tests?", text, re.M)
            return wrong, max(0, int(ran[1]) - wrong) if ran else 0
    bad_go = len(re.findall(r"^\s*--- FAIL: ", text, re.M))
    return (bad_go, len(re.findall(r"^\s*--- PASS: ", text, re.M))) if bad_go else None


SETUP = re.compile(r"\s*(?:cd|export|source|\.|set|echo|sleep|mkdir|true|pwd|printf|ulimit|unset|clear)\b|\s*$")
RUNNERS = {"uv", "npx", "poetry", "pnpm", "yarn", "npm", "bundle", "sudo", "time", "timeout", "env", "nohup", "command"}


# Commands that put other code in place, so that the same error afterwards is a new finding. "git checkout HEAD -- file" only undoes an edit.
MOVES = re.compile(r"\bgit (?:bisect (?:good|bad|old|new|skip|start|run)|(?:checkout|switch|pull|merge|rebase|cherry-pick)\b(?! HEAD\s|[^&|;\n]* -- ))")
# What git says when such a command only put files back after an edit, or changed nothing.
UNMOVED = re.compile(r"^(?:Updated \d+ paths? from|Already up to date|Already on |Current branch .{1,200} is up to date)", re.M)
# For these, exit code 1 without a word is an answer ("no match", "there are differences") and not a failure.
ANSWERS = {"grep", "egrep", "fgrep", "rg", "ag", "git grep", "git diff", "diff", "cmp", "test", "[", "pgrep", "which"}
TARGET = re.compile(r"[\w./\\~:@+-]+\.[A-Za-z]\w{0,9}")


def targets(command: str) -> str:
    """The files named in the first line. The same complaint about another file is another error."""
    words = [w.strip("'\"") for w in command.split("\n", 1)[0].split()]
    return " ".join(sorted({re.split(r"[\\/]", w)[-1] for w in words if not w.startswith("-") and TARGET.fullmatch(w)}))


def program(command: str) -> str:
    """The program that a shell line is about: "cd app && python3.12 -m pytest -q | tail" is "pytest"."""
    for part in re.split(r"&&|\|\||[;|\n]", command):
        if SETUP.match(part):
            continue
        words = [w for w in part.split() if not re.match(r"\w+=", w) and w not in "({!"]
        while len(words) > 1 and (words[0] in RUNNERS and words[0] not in ("npm", "yarn", "pnpm") or re.fullmatch(r"-.*|\d+[smh]?|run|exec", words[0])):
            words = words[1:]
        if not words:
            continue
        name = re.split(r"[\\/]", words[0].strip("'\""))[-1].removesuffix(".exe")
        name = re.sub(r"(?<=[a-z])\d+(?:\.\d+)*$", "", name)
        if name in ("python", "py", "node", "bash", "sh", "npm", "yarn", "pnpm", "make", "go", "cargo", "git", "gh", "docker", "kubectl", "ruby"):
            rest = [w for w in words[1:] if not w.startswith("-") and w != "run"]
            if rest:
                target = re.split(r"[\\/]", rest[0].strip("'\""))[-1]
                name = target if name in ("python", "py") and "-m" in words else f"{name} {target}"
        return name[:60]
    return " ".join(command.split())[:60]


WAITS = re.compile(
    r"\bsleep\s+\d|\bwatch\s|\buntil\s|(?<!git )\bstatus\b|\brun (?:view|list|watch)\b|\blogs\b|\btail\b(?!.*\|)|\b(?:ps|pgrep|lsof|nc)\b|"
    r"\bdocker ps\b|\bkubectl (?:get|rollout|describe)\b|\bpr checks\b|\bcurl\b",
    re.I,
)
