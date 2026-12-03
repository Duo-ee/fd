"""Exercise fd's two Windows argument consumers over the normal execution paths."""
import argparse
import base64
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parent
FIXTURE = ROOT / "fixture"
BEFORE = "__fd_validation_before__"
AFTER = "__fd_validation_after__"
MSYS_PRINTF = Path(os.environ["FD_MSYS_PRINTF"])
RECEIVER = ROOT / "native_receiver.py"
PAYLOADS = [
    "",
    "plain",
    "hello world",
    "hello'world'",
    "hello 'world'",
    'hello"world"',
    "unmatched'quote",
    r"hello\'world\'",
    "C:\\path\\ending\\",
    "C:\\space path\\ending\\",
    "中文-🙂",
    "*.txt",
    "a?b",
]
NAMES = ["a.txt", "b'quote.txt", "c space.txt", "d-中文.txt", "e[special].txt"]
MODES = {
    "exec": ["-j", "1", "-x"],
    "exec_buffered": ["-j", "2", "-x"],
    "batch": ["-j", "1", "-X"],
    "batch2": ["-j", "1", "--batch-size", "2", "-X"],
}


def prepare_fixture():
    FIXTURE.mkdir(exist_ok=True)
    for name in NAMES:
        (FIXTURE / name).write_text("fixture\n", encoding="utf-8")


def expected_paths(placeholder, names):
    if placeholder == "{}":
        return Counter("./" + name for name in names)
    if placeholder == "{/}":
        return Counter(names)
    if placeholder == "{/.}":
        return Counter(Path(name).stem for name in names)
    raise ValueError(placeholder)


def parse_native(stdout):
    return [json.loads(line) for line in stdout.decode("utf-8").splitlines()]


def parse_msys(stdout):
    fields = stdout.decode("utf-8").split("\0")
    if fields[-1] != "":
        raise ValueError("printf output is not NUL terminated")
    fields.pop()
    records = []
    offset = 0
    while offset < len(fields):
        begin = fields.index(BEFORE, offset)
        end = fields.index(AFTER, begin)
        if begin != offset + 1:
            raise ValueError("payload was split, expanded, or removed")
        records.append(fields[offset : end + 1])
        offset = end + 1
    return records


def validate(records, payload, placeholder, mode, names):
    if any(record[:2] != [payload, BEFORE] or record[-1] != AFTER for record in records):
        return False, "payload changed"
    paths = [path for record in records for path in record[2:-1]]
    if Counter(paths) != expected_paths(placeholder, names):
        return False, "file placeholders changed"
    sizes = sorted(len(record) - 3 for record in records)
    expected_sizes = {
        "exec": [1] * len(names),
        "exec_buffered": [1] * len(names),
        "batch": [len(names)],
        "batch2": sorted([2] * (len(names) // 2) + ([1] if len(names) % 2 else [])),
    }[mode]
    return (True, "") if sizes == expected_sizes else (False, "batch grouping changed")


def run_case(fd, backend, mode, payload, placeholder, all_files=False):
    names = NAMES if all_files else NAMES[:1]
    pattern = "." if all_files else "^a\\.txt$"
    options = ["--color", "never", "--type", "f", pattern]
    command = [str(fd), *options, *MODES[mode]]
    if backend == "native":
        command += [sys.executable, str(RECEIVER)]
    else:
        command += [str(MSYS_PRINTF), r"%s\0"]
    command += [payload, BEFORE, placeholder, AFTER]
    environment = os.environ.copy()
    environment["PYTHONUTF8"] = "1"
    try:
        result = subprocess.run(
            command, cwd=FIXTURE, env=environment, capture_output=True, timeout=20
        )
        records = (parse_native if backend == "native" else parse_msys)(result.stdout)
        okay, reason = validate(records, payload, placeholder, mode, names)
        if result.returncode:
            okay, reason = False, "child exit status"
        return {
            "backend": backend,
            "mode": mode,
            "payload": payload,
            "placeholder": placeholder,
            "all_files": all_files,
            "command": command,
            "exit": result.returncode,
            "records": records,
            "stdout_base64": base64.b64encode(result.stdout).decode("ascii"),
            "stderr": result.stderr.decode("utf-8", errors="replace"),
            "okay": okay,
            "reason": reason,
        }
    except (subprocess.TimeoutExpired, UnicodeError, ValueError) as error:
        row = {
            "backend": backend,
            "mode": mode,
            "payload": payload,
            "placeholder": placeholder,
            "all_files": all_files,
            "command": command,
            "okay": False,
            "reason": type(error).__name__ + " " + str(error),
        }
        if "result" in locals():
            row.update(
                exit=result.returncode,
                stdout_base64=base64.b64encode(result.stdout).decode("ascii"),
                stderr=result.stderr.decode("utf-8", errors="replace"),
            )
        return row


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--fd", type=Path, required=True)
    parser.add_argument("--label", required=True)
    options = parser.parse_args()
    fd = options.fd.resolve()
    prepare_fixture()
    cases = []
    for backend in ["native", "msys"]:
        for mode in MODES:
            for payload in PAYLOADS:
                cases.append(run_case(fd, backend, mode, payload, "{}"))
            for placeholder in ["{}", "{/}", "{/.}"]:
                cases.append(run_case(fd, backend, mode, "placeholder-control", placeholder, all_files=True))
    summary = {
        "label": options.label,
        "fd": str(fd),
        "fd_sha256": hashlib.sha256(fd.read_bytes()).hexdigest(),
        "msys_printf_sha256": hashlib.sha256(MSYS_PRINTF.read_bytes()).hexdigest(),
        "total": len(cases),
        "passed": sum(case["okay"] for case in cases),
        "cases": cases,
    }
    output = ROOT / (options.label + ".json")
    output.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: value for key, value in summary.items() if key != "cases"}))
    for backend in ["native", "msys"]:
        group = [case for case in cases if case["backend"] == backend]
        print(backend, sum(case["okay"] for case in group), "/", len(group))


if __name__ == "__main__":
    main()
