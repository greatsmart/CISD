#!/usr/bin/env python3
"""Create and verify a hash-bound MetaEditor build evidence manifest.

This utility does not compile MQL5. It verifies the compiler summary supplied
by MetaEditor and binds that report to the exact EA source and .ex5 artifact.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

SCHEMA = "cisd.mql5-build-evidence.v1"
COMPILE_SUMMARY = re.compile(
    r"^\s*(?:Result:\s*)?(\d+)\s+errors?,\s*(\d+)\s+warnings?\b.*$",
    re.IGNORECASE | re.MULTILINE,
)
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _artifact(path_value: str) -> dict[str, Any]:
    path = Path(path_value).expanduser().resolve(strict=True)
    if not path.is_file():
        raise ValueError(f"not a regular file: {path}")
    if path.stat().st_size <= 0:
        raise ValueError(f"evidence file is empty: {path}")
    return {
        "path": str(path),
        "size_bytes": path.stat().st_size,
        "sha256": sha256_file(path),
    }


def _validate_compile_log(path: Path) -> dict[str, int]:
    try:
        text = path.read_text(encoding="utf-8-sig", errors="strict")
    except UnicodeDecodeError as exc:
        raise ValueError("MetaEditor compile report is not valid UTF-8 text") from exc
    summaries = list(COMPILE_SUMMARY.finditer(text))
    if len(summaries) != 1:
        raise ValueError(
            f"expected exactly one compiler result summary; found {len(summaries)}"
        )
    errors, warnings = map(int, summaries[0].groups())
    if errors != 0 or warnings != 0:
        raise ValueError(
            f"compiler result is not clean: {errors} errors, {warnings} warnings"
        )
    return {"errors": errors, "warnings": warnings}


def create_manifest(
    source: Path,
    binary: Path,
    compile_log: Path,
    commit: str,
    output: Path,
    metaeditor_build: str | None = None,
) -> dict[str, Any]:
    if not COMMIT_RE.fullmatch(commit.lower()):
        raise ValueError("--commit must be a full 40-character Git commit SHA")
    if source.suffix.lower() != ".mq5":
        raise ValueError("source artifact must have a .mq5 extension")
    if binary.suffix.lower() != ".ex5":
        raise ValueError("compiled binary must have an .ex5 extension")
    source_artifact = _artifact(str(source))
    binary_artifact = _artifact(str(binary))
    log_artifact = _artifact(str(compile_log))
    paths = {
        source_artifact["path"],
        binary_artifact["path"],
        log_artifact["path"],
    }
    if len(paths) != 3:
        raise ValueError("source, compiled binary and compile report must be distinct files")
    summary = _validate_compile_log(Path(log_artifact["path"]))
    output_path = output.expanduser().resolve()
    if str(output_path) in paths:
        raise ValueError("manifest output must not overwrite an evidence input")
    return {
        "schema": SCHEMA,
        "git_commit": commit.lower(),
        "metaeditor_build": (metaeditor_build or "").strip() or None,
        "compiler_summary": summary,
        "artifacts": {
            "source": source_artifact,
            "compiled_binary": binary_artifact,
            "compile_report": log_artifact,
        },
    }


def verify_manifest(path: Path) -> dict[str, Any]:
    manifest_path = path.expanduser().resolve(strict=True)
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or set(payload) != {
        "schema", "git_commit", "metaeditor_build", "compiler_summary", "artifacts"
    }:
        raise ValueError("manifest has an invalid top-level schema")
    if payload["schema"] != SCHEMA:
        raise ValueError("unsupported build evidence schema")
    if payload["metaeditor_build"] is not None and not isinstance(payload["metaeditor_build"], str):
        raise ValueError("metaeditor_build must be a string or null")
    if not isinstance(payload["git_commit"], str) or not COMMIT_RE.fullmatch(payload["git_commit"]):
        raise ValueError("manifest does not contain a full Git commit SHA")
    summary = payload["compiler_summary"]
    if summary != {"errors": 0, "warnings": 0}:
        raise ValueError("manifest does not attest a zero-error, zero-warning compile")
    artifacts = payload["artifacts"]
    if not isinstance(artifacts, dict) or set(artifacts) != {
        "source", "compiled_binary", "compile_report"
    }:
        raise ValueError("manifest artifact set is incomplete")
    seen: set[str] = set()
    for label, record in artifacts.items():
        if not isinstance(record, dict) or set(record) != {"path", "size_bytes", "sha256"}:
            raise ValueError(f"{label}: invalid artifact record")
        artifact_path = Path(record["path"]).expanduser().resolve(strict=True)
        if not artifact_path.is_file():
            raise ValueError(f"{label}: artifact is not a regular file")
        canonical = str(artifact_path)
        if canonical in seen:
            raise ValueError("manifest contains aliased artifact paths")
        seen.add(canonical)
        expected_suffix = ".mq5" if label == "source" else ".ex5" if label == "compiled_binary" else None
        if expected_suffix and artifact_path.suffix.lower() != expected_suffix:
            raise ValueError(f"{label}: artifact must have a {expected_suffix} extension")
        if artifact_path.stat().st_size <= 0:
            raise ValueError(f"{label}: evidence artifact is empty")
        if not isinstance(record["size_bytes"], int) or record["size_bytes"] < 0:
            raise ValueError(f"{label}: invalid file size")
        if artifact_path.stat().st_size != record["size_bytes"]:
            raise ValueError(f"{label}: file size changed")
        if not isinstance(record["sha256"], str) or not SHA256_RE.fullmatch(record["sha256"]):
            raise ValueError(f"{label}: invalid SHA-256")
        if sha256_file(artifact_path) != record["sha256"]:
            raise ValueError(f"{label}: SHA-256 mismatch")
    _validate_compile_log(Path(artifacts["compile_report"]["path"]))
    return {
        "valid": True,
        "git_commit": payload["git_commit"],
        "verified_artifacts": sorted(artifacts),
        "compiled_binary_sha256": artifacts["compiled_binary"]["sha256"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--create", action="store_true", help="create a build evidence manifest")
    mode.add_argument("--verify", type=Path, help="verify an existing manifest and all artifacts")
    parser.add_argument("--source", type=Path)
    parser.add_argument("--binary", type=Path)
    parser.add_argument("--compile-log", type=Path)
    parser.add_argument("--commit")
    parser.add_argument("--metaeditor-build")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.verify:
            result = verify_manifest(args.verify)
        else:
            missing = [
                name for name in ("source", "binary", "compile_log", "commit", "output")
                if getattr(args, name) is None
            ]
            if missing:
                raise ValueError("missing required create arguments: " + ", ".join(missing))
            manifest = create_manifest(
                args.source, args.binary, args.compile_log, args.commit,
                args.output, args.metaeditor_build,
            )
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(
                json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            result = {
                "valid": True,
                "manifest": str(args.output.resolve()),
                "git_commit": manifest["git_commit"],
                "compiled_binary_sha256": manifest["artifacts"]["compiled_binary"]["sha256"],
            }
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
