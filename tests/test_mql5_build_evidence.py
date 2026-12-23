import json

import pytest

from mql5_build_evidence import create_manifest, main, verify_manifest


def _inputs(tmp_path, compile_text="Result: 0 errors, 0 warnings, 123 msec elapsed"):
    source = tmp_path / "CISD_Master_EA.mq5"
    binary = tmp_path / "CISD_Master_EA.ex5"
    log = tmp_path / "metaeditor_compile.log"
    output = tmp_path / "build_evidence.json"
    source.write_text("// source\n", encoding="utf-8")
    binary.write_bytes(b"compiled-expert-advisor")
    log.write_text(compile_text + "\n", encoding="utf-8")
    return source, binary, log, output


def test_create_and_verify_manifest_binds_source_binary_and_clean_compile(tmp_path):
    source, binary, log, output = _inputs(tmp_path)
    manifest = create_manifest(
        source, binary, log, "a" * 40, output, "MetaEditor 5 build 5555"
    )
    output.write_text(json.dumps(manifest), encoding="utf-8")
    result = verify_manifest(output)
    assert result["valid"] is True
    assert result["git_commit"] == "a" * 40
    assert result["compiled_binary_sha256"] == manifest["artifacts"]["compiled_binary"]["sha256"]
    assert set(result["verified_artifacts"]) == {
        "source", "compiled_binary", "compile_report"
    }


@pytest.mark.parametrize(
    "summary",
    [
        "Result: 1 errors, 0 warnings",
        "Result: 0 errors, 1 warnings",
        "Result: 2 errors, 3 warnings",
    ],
)
def test_create_rejects_non_clean_compiler_summary(tmp_path, summary):
    source, binary, log, output = _inputs(tmp_path, summary)
    with pytest.raises(ValueError, match="not clean"):
        create_manifest(source, binary, log, "b" * 40, output)


def test_create_requires_exactly_one_compiler_summary(tmp_path):
    source, binary, log, output = _inputs(
        tmp_path, "Result: 0 errors, 0 warnings\nResult: 0 errors, 0 warnings"
    )
    with pytest.raises(ValueError, match="exactly one"):
        create_manifest(source, binary, log, "b" * 40, output)


def test_create_rejects_short_commit_sha(tmp_path):
    source, binary, log, output = _inputs(tmp_path)
    with pytest.raises(ValueError, match="40-character"):
        create_manifest(source, binary, log, "abc123", output)


def test_create_rejects_manifest_output_aliasing_an_input(tmp_path):
    source, binary, log, _ = _inputs(tmp_path)
    with pytest.raises(ValueError, match="must not overwrite"):
        create_manifest(source, binary, log, "c" * 40, source)


def test_verify_detects_binary_tampering(tmp_path):
    source, binary, log, output = _inputs(tmp_path)
    manifest = create_manifest(source, binary, log, "d" * 40, output)
    output.write_text(json.dumps(manifest), encoding="utf-8")
    binary.write_bytes(b"replaced binary")
    with pytest.raises(ValueError, match="file size changed|SHA-256 mismatch"):
        verify_manifest(output)


def test_verify_rejects_artifact_path_aliases(tmp_path):
    source, binary, log, output = _inputs(tmp_path)
    manifest = create_manifest(source, binary, log, "e" * 40, output)
    manifest["artifacts"]["compiled_binary"] = dict(manifest["artifacts"]["source"])
    output.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="aliased"):
        verify_manifest(output)



def test_create_rejects_wrong_source_or_binary_extensions(tmp_path):
    source, binary, log, output = _inputs(tmp_path)
    wrong_source = tmp_path / "source.txt"
    wrong_source.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    with pytest.raises(ValueError, match=".mq5"):
        create_manifest(wrong_source, binary, log, "f" * 40, output)
    wrong_binary = tmp_path / "compiled.bin"
    wrong_binary.write_bytes(binary.read_bytes())
    with pytest.raises(ValueError, match=".ex5"):
        create_manifest(source, wrong_binary, log, "f" * 40, output)


def test_create_rejects_empty_compiled_binary(tmp_path):
    source, binary, log, output = _inputs(tmp_path)
    binary.write_bytes(b"")
    with pytest.raises(ValueError, match="empty"):
        create_manifest(source, binary, log, "f" * 40, output)



def test_verify_cli_does_not_require_an_unused_output_argument(tmp_path):
    source, binary, log, output = _inputs(tmp_path)
    manifest = create_manifest(source, binary, log, "1" * 40, output)
    output.write_text(json.dumps(manifest), encoding="utf-8")
    assert main(["--verify", str(output)]) == 0
