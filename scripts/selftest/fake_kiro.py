"""Deterministic stand-in for kiro-cli, used only by scripts/selftest/run-selftest.ps1.

Coder calls (--v2) write files into the current worktree according to the task id and round.
Judge calls (claude-opus-5.5) answer PASS when the acceptance exit code is 0, FAIL otherwise,
except for tasks that exercise malformed output.
"""
import os
import re
import sys
import time

args = sys.argv[1:]

if "--version" in args:
    print("kiro-cli 0.0.0-fake")
    sys.exit(0)
if "--list-models" in args:
    print("Available models (* = default):")
    print("* auto                 1.00x credits      fake")
    print("  claude-opus-5.5      2.00x credits      fake")
    sys.exit(0)

prompt = sys.stdin.read()
print("[fake] progress message before the answer", file=sys.stderr)


def write(path, text):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


if "--v2" in args:  # coder
    task = re.search(r"^TASK: (T-\d+)", prompt, re.M).group(1)
    counter = os.environ.get("FAKE_OUTAGE_FILE")
    if counter and task == "T-001" and os.path.exists(counter):
        left = int(open(counter).read().strip() or "0")
        if left > 0:
            open(counter, "w").write(str(left - 1))
            print("Error: Internal error (code -32603): Encountered an error in the response stream: An unknown error occurred: dispatch failure", file=sys.stderr)
            sys.exit(1)
    rnd = int(re.search(r"^ROUND: (\d+)", prompt, re.M).group(1))
    if task == "T-001":
        if os.environ.get("FAKE_SLOW_T001") == "1":
            time.sleep(120)
        write("src/a.txt", "hello\n")
    elif task == "T-002":
        if rnd == 1:
            write("src/b.txt", "bad\n")
            write("other/x.txt", "outside allowed paths\n")
        else:
            assert "FIX_ORDER" in prompt, "round 2 prompt must carry the fix order"
            write("src/b.txt", "good\n")
    elif task == "T-003":
        write("src/c.txt", "wrong round %d\n" % rnd)
    elif task == "T-005":
        write("src/e.txt", "e\n")
    elif task == "T-006":
        write("src/f.txt", "f\n")
        if rnd == 1:
            write("src/.env", "AWS_KEY=" + "AKIA" + "ABCDEFGHIJKLMNOP" + "\n")
    elif task == "T-007":
        time.sleep(60)
    print("MODIFIED FILES: see worktree\nCOMMANDS RUN: none\nBLOCKERS: none")
    sys.exit(0)

# judge
task = re.search(r"^- ID: (T-\d+)", prompt, re.M).group(1)
exit_code = int(re.search(r"acceptance command exited (-?\d+)", prompt).group(1))
print("Reviewing the diff now.")
if task == "T-005":
    print("Looks fine to me overall.")
    sys.exit(0)
if exit_code == 0:
    print("VERDICT: PASS\n\nAll requirements satisfied.")
else:
    print(
        "VERDICT: FAIL\n\nROOT_CAUSE:\nacceptance failed\n\nFAILED_REQUIREMENTS:\n- content\n\n"
        "FIX_ORDER:\n1. File: src/\n   Required change: write the expected content\n\n"
        "REQUIRED_TESTS:\nacceptance command"
    )
sys.exit(0)
