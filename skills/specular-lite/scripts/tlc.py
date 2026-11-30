#!/usr/bin/env python3
"""Run SANY or TLC, preserving output and exit status without a task deadline."""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from prepare import prepare


def _heap_to_mib(value: str) -> int:
    match = re.fullmatch(r"\s*(\d+)\s*([kmgtKMGT]?)[bB]?\s*", value)
    if match is None:
        raise ValueError(f"Invalid --heap size: {value}")
    amount = int(match.group(1))
    unit = match.group(2).lower()
    if amount <= 0:
        raise ValueError(f"--heap must be positive: {value}")
    if unit == "t":
        return amount * 1024 * 1024
    if unit == "g":
        return amount * 1024
    if unit == "m":
        return amount
    if unit == "k":
        return max(1, (amount + 1023) // 1024)
    return max(1, (amount + (1024 * 1024) - 1) // (1024 * 1024))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("parse", "check"))
    parser.add_argument("spec", type=Path)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--heap", default="1g")
    parser.add_argument("--workers", type=int, default=1)
    # Keep flags for the underlying tool separate from the small runner interface.
    arguments = sys.argv[1:]
    separator = arguments.index("--") if "--" in arguments else len(arguments)
    args = parser.parse_args(arguments[:separator])
    extra = arguments[separator + 1 :]
    spec = args.spec.resolve()
    if not spec.is_file():
        parser.error(f"Model not found: {spec}")
    if args.workers < 1:
        parser.error("--workers must be positive")
    if args.config and not (spec.parent / args.config).is_file():
        parser.error(f"Config not found: {spec.parent / args.config}")
    log = args.log.resolve()
    receipt = log.with_name(log.name + ".run.json")
    trace = log.with_name(log.name + ".trace.json")
    if log.exists() or receipt.exists() or trace.exists():
        parser.error(f"Use a fresh log path; preserving existing artifacts: {log}")
    if any(argument.lower() == "-dumptrace" for argument in extra):
        parser.error("The runner already saves JSON counterexamples beside the log; omit -dumptrace")
    environment = prepare()
    if args.mode == "parse":
        if environment.get("sema"):
            command = [str(environment["sema"]), *extra, spec.name]
        else:
            command = [str(environment["tlx"]), "parse", *extra, spec.name]
    else:
        try:
            heap_mib = _heap_to_mib(args.heap)
        except ValueError as error:
            parser.error(str(error))
        command = [
            str(environment["tlx"]),
            "check",
            "-tlc",
            "-maxmem",
            str(heap_mib),
            "-workers",
            str(args.workers),
            "-dumpTrace",
            "json",
            str(trace),
        ]
        if args.config:
            command += ["-config", str(args.config)]
        command += [*extra, spec.name]
    record = {"command": command, "cwd": str(spec.parent), "started_at": datetime.now(timezone.utc).isoformat()}
    log.parent.mkdir(parents=True, exist_ok=True)
    interrupted_signal = signal.SIGINT

    def interrupt(signum: int, _frame: object) -> None:
        nonlocal interrupted_signal
        interrupted_signal = signum
        raise KeyboardInterrupt

    previous_term = signal.signal(signal.SIGTERM, interrupt)
    with log.open("x") as output:
        with receipt.open("x") as metadata:
            json.dump(record, metadata, indent=2)
        print(json.dumps({"log": str(log), "receipt": str(receipt)}), flush=True)
        process = None
        try:
            process = subprocess.Popen(command, cwd=spec.parent, stdout=output, stderr=subprocess.STDOUT)
            record["pid"] = process.pid
            receipt.write_text(json.dumps(record, indent=2) + "\n")
            code = process.wait()
        except KeyboardInterrupt:
            if process is not None:
                if process.poll() is None:
                    process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            record["interrupted"] = True
            code = 128 + interrupted_signal
        except OSError as error:
            record["error"] = str(error)
            code = 1
        record.update(exit_code=code, finished_at=datetime.now(timezone.utc).isoformat())
        receipt.write_text(json.dumps(record, indent=2) + "\n")
    signal.signal(signal.SIGTERM, previous_term)
    print(json.dumps({"exit_code": code, "log": str(log), "receipt": str(receipt)}), flush=True)
    return code if code >= 0 else 128 - code


if __name__ == "__main__":
    raise SystemExit(main())
