"""Unit tests for release version checks, checksums, and notes."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import tomllib
from collections.abc import Callable
from pathlib import Path

import pytest

from tools.ci import release, release_acceptance, release_evidence, validate_release
from tools.ci.release import ReleaseError


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
CHANGELOG = """# Changelog

## [1.2.0] - 2026-11-01

### Added

- New output marker.

## [1.1.0] - 2026-10-01

- Older change.
"""


def make_repository(tmp_path: Path, version: str, changelog: str = CHANGELOG) -> Path:
    """Copy the manifests that carry the version into a temporary tree."""
    for relative in (
        "Cargo.toml",
        "bindings/python/pyproject.toml",
        "bindings/node/package.json",
        "bindings/node/package-lock.json",
        "core/src/profile.rs",
    ):
        destination = tmp_path / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPOSITORY_ROOT / relative, destination)
    current = release.manifest_versions(tmp_path)[
        "Cargo.toml workspace.package.version"
    ]
    for relative in ("Cargo.toml", "bindings/python/pyproject.toml"):
        path = tmp_path / relative
        path.write_text(
            path.read_text(encoding="utf-8").replace(
                f'version = "{current}"', f'version = "{version}"', 1
            ),
            encoding="utf-8",
        )
    for relative in ("bindings/node/package.json", "bindings/node/package-lock.json"):
        path = tmp_path / relative
        document = json.loads(path.read_text(encoding="utf-8"))
        document["version"] = version
        path.write_text(json.dumps(document), encoding="utf-8")
    (tmp_path / "CHANGELOG.md").write_text(changelog, encoding="utf-8")
    return tmp_path


def test_repository_manifests_declare_one_version() -> None:
    versions = set(release.manifest_versions().values())

    assert len(versions) == 1
    assert release.workspace_members() == [
        "core",
        "report",
        "parquet",
        "bindings/python",
        "bindings/node",
    ]


def test_repository_changelog_has_a_section_for_the_manifest_version() -> None:
    version = release.manifest_versions()["Cargo.toml workspace.package.version"]
    changelog = (REPOSITORY_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")

    assert release.changelog_section(changelog, version)
    assert release.profile_edition() == "2026c"


@pytest.mark.parametrize(
    ("tag", "version"),
    [("v0.2.0", "0.2.0"), ("v10.0.3", "10.0.3")],
)
def test_version_from_tag_accepts_semantic_versions(tag: str, version: str) -> None:
    assert release.version_from_tag(tag) == version


@pytest.mark.parametrize(
    "tag", ["0.2.0", "v0.2", "v01.2.0", "v0.2.0+build", "v0.2.0-", "v1.0.0-rc.1"]
)
def test_version_from_tag_rejects_other_names(tag: str) -> None:
    with pytest.raises(ReleaseError):
        release.version_from_tag(tag)


def test_changelog_section_stops_at_the_next_release() -> None:
    assert release.changelog_section(CHANGELOG, "1.2.0") == (
        "### Added\n\n- New output marker."
    )
    assert release.changelog_section(CHANGELOG, "1.1.0") == "- Older change."
    with pytest.raises(ReleaseError, match=r"no '## \[9.9.9\]' section"):
        release.changelog_section(CHANGELOG, "9.9.9")


def test_check_version_accepts_a_consistent_dated_release(tmp_path: Path) -> None:
    root = make_repository(tmp_path, "1.2.0")

    assert release.check_version("v1.2.0", root) == "1.2.0"


def test_check_version_rejects_a_manifest_mismatch(tmp_path: Path) -> None:
    root = make_repository(tmp_path, "1.2.0")
    package = root / "bindings" / "node" / "package.json"
    package.write_text(json.dumps({"version": "1.1.0"}), encoding="utf-8")

    with pytest.raises(ReleaseError, match="package.json version is 1.1.0"):
        release.check_version("v1.2.0", root)
    with pytest.raises(ReleaseError, match="requires version 1.1.0"):
        release.check_version("v1.1.0", root)


def test_check_version_rejects_an_undated_changelog_section(tmp_path: Path) -> None:
    root = make_repository(
        tmp_path,
        "1.2.0",
        CHANGELOG.replace("[1.2.0] - 2026-11-01", "[1.2.0] - Unreleased"),
    )

    with pytest.raises(ReleaseError, match="YYYY-MM-DD"):
        release.check_version("v1.2.0", root)
    assert release.check_version("v1.2.0", root, candidate=True) == "1.2.0"


def test_checksums_use_sha256sum_format(tmp_path: Path) -> None:
    (tmp_path / "b.bin").write_bytes(b"second")
    (tmp_path / "a.bin").write_bytes(b"first")

    checksum_path = release.write_checksums(tmp_path, ["b.bin", "a.bin"])

    assert checksum_path.read_text(encoding="utf-8") == (
        f"{hashlib.sha256(b'first').hexdigest()}  a.bin\n"
        f"{hashlib.sha256(b'second').hexdigest()}  b.bin\n"
    )


def test_version_text_must_name_the_release_commit() -> None:
    commit = "a" * 40
    release.require_version_text(
        f"dicom-anonymize 1.2.0 (commit {commit})\n", "dicom-anonymize", "1.2.0", commit
    )
    for text in (
        "dicom-anonymize 1.2.0 (commit unknown)",
        f"dicom-anonymize 1.1.0 (commit {commit})",
    ):
        with pytest.raises(ReleaseError):
            release.require_version_text(text, "dicom-anonymize", "1.2.0", commit)


def test_release_notes_contain_required_sections() -> None:
    text = release.release_notes(
        tag="v1.2.0",
        version="1.2.0",
        commit="b" * 40,
        changelog="- New output marker.",
        edition="2026c",
        audit_summary="# Dependency security audit\n\n| `cargo-audit` | warnings | 0 |\n",
        checksums="0" * 64 + "  dicom-anonymize-1.2.0-x86_64-unknown-linux-gnu\n",
    )

    assert "DICOM PS3.15 edition: `2026c`" in text
    assert "blob/v1.2.0/docs/known-anomalies.md" in text
    assert "blob/v1.2.0/docs/conformance.md" in text
    assert "- New output marker." in text
    assert "| `cargo-audit` | warnings | 0 |" in text
    assert "# Dependency security audit" not in text
    assert "dicom-anonymize-1.2.0-x86_64-unknown-linux-gnu" in text
    assert "no HIPAA, GDPR, or regulatory compliance claim" in text


def test_prepare_output_refuses_a_directory_it_did_not_create(tmp_path: Path) -> None:
    unrelated = tmp_path / "checkout"
    unrelated.mkdir()
    (unrelated / "keep.txt").write_text("unrelated", encoding="utf-8")

    with pytest.raises(ReleaseError, match="not a release asset directory"):
        release.prepare_output(unrelated)
    assert (unrelated / "keep.txt").read_text(encoding="utf-8") == "unrelated"


def test_prepare_output_replaces_only_its_own_directory(tmp_path: Path) -> None:
    output = tmp_path / "release-assets"
    release.prepare_output(output)
    (output / "old-asset").write_text("old", encoding="utf-8")

    release.prepare_output(output)

    assert [path.name for path in output.iterdir()] == [release.OUTPUT_MARKER]
    empty = tmp_path / "empty"
    empty.mkdir()
    release.prepare_output(empty)
    assert (empty / release.OUTPUT_MARKER).is_file()


def write_manifest(directory: Path, commit: str, statuses: list[str]) -> None:
    (directory / "manifest.json").write_text(
        json.dumps(
            {"commit": commit, "results": [{"status": status} for status in statuses]}
        ),
        encoding="utf-8",
    )


def test_audit_evidence_must_pass_on_the_release_commit(tmp_path: Path) -> None:
    commit = "c" * 40
    with pytest.raises(ReleaseError, match="run 'make audit' first"):
        release.require_current_audit(commit, tmp_path)

    write_manifest(tmp_path, commit, ["clean", "warnings"])
    release.require_current_audit(commit, tmp_path)

    write_manifest(tmp_path, "d" * 40, ["clean"])
    with pytest.raises(ReleaseError, match="not from the release commit"):
        release.require_current_audit(commit, tmp_path)
    for statuses in (["clean", "findings"], ["incomplete"], []):
        write_manifest(tmp_path, commit, statuses)
        with pytest.raises(ReleaseError, match="blocking or incomplete"):
            release.require_current_audit(commit, tmp_path)


class _StopAfterBuild(Exception):
    pass


@pytest.mark.parametrize(
    "build",
    [
        lambda output: release.build_binaries(output, "0.2.0", "0" * 40),
        lambda output: release.build_wheel(output, "0.2.0"),
    ],
    ids=["binaries", "wheel"],
)
def test_release_builds_strip_symbols(
    build: Callable[[Path], object], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The workspace profile keeps symbols for macOS source builds (#41); the
    # published Linux artifacts must still be stripped.
    commands: list[list[str]] = []

    def record(command: list[str], **_: object) -> None:
        commands.append(list(command))
        raise _StopAfterBuild

    monkeypatch.setattr(release, "run", record)
    with pytest.raises(_StopAfterBuild):
        build(tmp_path)

    (command,) = commands
    assert command[:2] in (["cargo", "build"], ["maturin", "build"])
    assert "--config" in command
    index = command.index("--config")
    assert command[index : index + 2] == ["--config", 'profile.release.strip="symbols"']


def test_workspace_release_profile_does_not_strip() -> None:
    # On macOS 27, rustc strips with its bundled rust-objcopy, and dyld rejects the
    # stripped extension modules for both "symbols" and "debuginfo" (#41).
    manifest = tomllib.loads((release.REPOSITORY_ROOT / "Cargo.toml").read_text())
    assert manifest["profile"]["release"]["strip"] == "none"


def packaged_assets(tmp_path: Path) -> tuple[Path, list[str]]:
    assets = tmp_path / "assets"
    assets.mkdir()
    names = [
        *(f"{name}-1.2.0-{release.RUST_TARGET}" for name in release.BINARIES),
        "dicom_anon-1.2.0-cp310-abi3-manylinux_2_28_x86_64.whl",
        "cargo-audit-1.2.0.json",
        "security-audit-1.2.0.md",
        "sbom-node-build-tools-1.2.0.cdx.json",
        "sbom-python-build-tools-1.2.0.cdx.json",
        "sbom-rust-dicom-anon-1.2.0.cdx.json",
        "sbom-rust-dicom-anon-node-1.2.0.cdx.json",
        "sbom-rust-dicom-anon-parquet-1.2.0.cdx.json",
        "sbom-rust-dicom-anon-python-1.2.0.cdx.json",
        "sbom-rust-dicom-anon-report-1.2.0.cdx.json",
    ]
    for name in names:
        (assets / name).write_text(name, encoding="utf-8")
    release.write_checksums(assets, names)
    return assets, names


@pytest.mark.parametrize(
    "change", ["modified", "extra", "missing", "duplicate", "traversal"]
)
def test_package_checksums_fail_closed(tmp_path: Path, change: str) -> None:
    assets, names = packaged_assets(tmp_path)
    manifest = assets / release.CHECKSUM_FILE
    if change == "modified":
        (assets / names[0]).write_bytes(b"edited")
    elif change == "extra":
        (assets / "unlisted.txt").touch()
    elif change == "missing":
        (assets / names[0]).unlink()
    elif change == "duplicate":
        content = manifest.read_text(encoding="ascii")
        manifest.write_text(content + content.splitlines()[0] + "\n", encoding="ascii")
    else:
        manifest.write_text(f"{'a' * 64}  ../outside\n", encoding="ascii")
    digests: dict[str, str] = {}
    with pytest.raises(release.ReleaseError):
        validate_release.verify_assets(assets, "1.2.0", digests)
    assert not digests


@pytest.mark.parametrize("cli_fails", [False, True])
def test_validation_writes_commit_bound_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cli_fails: bool
) -> None:
    assets, names = packaged_assets(tmp_path)
    report = tmp_path / "evidence.json"
    report.hardlink_to(assets / names[0])
    original_asset = (assets / names[0]).read_bytes()
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setenv("GITHUB_RUN_ID", "123")
    monkeypatch.setattr(release, "require_clean_source", lambda: None)
    monkeypatch.setattr(release, "check_version", lambda _tag, **_kwargs: "1.2.0")
    monkeypatch.setattr(release, "git_commit", lambda: "a" * 40)
    monkeypatch.setattr(release, "require_tagged_source", lambda *_args: None)
    monkeypatch.setattr(
        validate_release, "require_binary_identity", lambda *_args: None
    )

    def acceptance() -> None:
        if cli_fails:
            raise AssertionError("must not persist diagnostic text")

    monkeypatch.setattr(
        validate_release.release_acceptance,
        "cases",
        lambda *_args: {"synthetic_cli": acceptance},
    )
    monkeypatch.setattr(
        validate_release,
        "REQUIRED_CHECKS",
        {
            "asset_checksums",
            "linux_binary_identity",
            "synthetic_cli",
            "python_wheel_binding",
        },
    )
    installed: list[Path] = []
    monkeypatch.setattr(validate_release, "validate_wheel", installed.append)

    assert validate_release.validate("v1.2.0", assets, report) is not cli_fails
    assert (assets / names[0]).read_bytes() == original_asset
    evidence = json.loads(report.read_text(encoding="utf-8"))
    expected = "fail" if cli_fails else "pass"
    assert evidence["commit"] == "a" * 40
    assert evidence["tag"] == "v1.2.0"
    assert evidence["mode"] == "tagged"
    assert evidence["ci"]["run_id"] == "123"
    assert evidence["status"] == expected
    assert evidence["checks"]["synthetic_cli"] == expected
    assert evidence["checks"]["python_wheel_binding"] == "pass"
    assert evidence["asset_sha256"] == {
        name: release.sha256(assets / name) for name in names
    }
    assert installed == [assets / names[2]]
    assert report.read_text(encoding="utf-8") in summary.read_text(encoding="utf-8")
    assert "diagnostic text" not in summary.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "mismatch", [None, "commit", "checks", "run", "edition", "assets", "report_alias"]
)
def test_release_bundle_binds_evidence_and_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mismatch: str | None
) -> None:
    assets, names = packaged_assets(tmp_path)
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setenv("GITHUB_RUN_ID", "123")
    monkeypatch.setattr(release, "require_clean_source", lambda: None)
    monkeypatch.setattr(release, "check_version", lambda _tag, **_kwargs: "1.2.0")
    monkeypatch.setattr(release, "git_commit", lambda: "a" * 40)
    monkeypatch.setattr(release, "require_tagged_source", lambda *_args: None)
    evidence = {
        "schema_version": 1,
        "status": "pass",
        "tag": "v1.2.0",
        "mode": "tagged",
        "commit": "b" * 40 if mismatch == "commit" else "a" * 40,
        "ci": {} if mismatch == "run" else validate_release.ci_identity(),
        "dicom_profile_edition": "2025a"
        if mismatch == "edition"
        else release.profile_edition(),
        "asset_sha256": {name: release.sha256(assets / name) for name in names},
        "checks": {}
        if mismatch == "checks"
        else dict.fromkeys(validate_release.REQUIRED_CHECKS, "pass"),
    }
    report = bundle / "release-validation.json"
    report.write_text(json.dumps(evidence), encoding="utf-8")
    notes = bundle / "release-notes.md"
    notes.symlink_to(report)
    report_bytes = report.read_bytes()
    path = bundle / "release-manifest.json"
    if mismatch:
        if mismatch == "report_alias":
            notes.unlink()
            report.rename(notes)
            report.symlink_to(notes)
        if mismatch == "assets":
            (assets / names[0]).write_text("rebuilt after validation", encoding="utf-8")
            release.write_checksums(assets, names)
        with pytest.raises(release.ReleaseError):
            release_evidence.assemble("v1.2.0", assets, bundle)
        assert not path.exists()
        return

    monkeypatch.setattr(
        release, "changelog_section", lambda *_args: "Current changelog"
    )
    digest = release_evidence.assemble("v1.2.0", assets, bundle)
    assert "Current changelog" in notes.read_text(encoding="utf-8")
    assert report.read_bytes() == report_bytes and not notes.is_symlink()
    assert "Current changelog" in summary.read_text(encoding="utf-8")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    assert digest == release.sha256(path) and digest in summary.read_text(
        encoding="utf-8"
    )
    assert manifest["commit"] == evidence["commit"]
    assert manifest["evidence"][report.name] == release.sha256(report)
    assert manifest["evidence"][notes.name] == release.sha256(notes)
    assert manifest["evidence"][release.CHECKSUM_FILE] == release.sha256(
        assets / release.CHECKSUM_FILE
    )
    assert path.name not in manifest["evidence"]
    assert {item["name"] for item in manifest["deliverables"]} == set(names[:3])


def test_checksum_manifest_cannot_omit_sbom(tmp_path: Path) -> None:
    assets, names = packaged_assets(tmp_path)
    (assets / names[-1]).unlink()
    release.write_checksums(assets, names[:-1])
    with pytest.raises(release.ReleaseError, match="release asset inventory"):
        validate_release.verify_assets(assets, "1.2.0", {})


def test_linkage_check_rejects_replacement_uid_collision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_run(*args: Path | str) -> subprocess.CompletedProcess[bytes]:
        Path(args[2]).write_bytes(b"fixture")
        return subprocess.CompletedProcess(args, 0, b"", b"")

    def opaque_fields(_: bytes) -> dict[release_acceptance.Tag, bytes]:
        # The first two instances (called sequentially) share study/series, but
        # each has its own SOP instance UID.
        index = len(instances)
        instances.append(index)
        return {
            (0x0010, 0x0020): b"patient",
            (0x0020, 0x000D): b"2.25.1",
            (0x0020, 0x000E): b"2.25.1",
            (0x0008, 0x0018): f"2.25.{index + 2}".encode(),
            (2, 3): f"2.25.{index + 2}".encode(),
        }

    instances: list[int] = []
    monkeypatch.setattr(release_acceptance, "run", fake_run)
    monkeypatch.setattr(release_acceptance, "fields", opaque_fields)
    check = release_acceptance.cases(Path("anon"), Path("validate"), tmp_path)
    with pytest.raises(RuntimeError, match="UIDs collided"):
        check["dicom_determinism_and_study_linkage"]()


def test_wrong_validator_report_shape_records_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        release_acceptance,
        "run",
        lambda *args: subprocess.CompletedProcess(args, 1, b"[]", b""),
    )
    check = release_acceptance.cases(Path("anon"), Path("validate"), tmp_path)
    results: dict[str, str] = {}
    name = "dicom_rejects_invalid_or_unanonymized"
    assert not validate_release.record(name, check[name], results)
    assert results == {name: "fail"}


def test_release_rejects_dirty_source(monkeypatch: pytest.MonkeyPatch) -> None:
    def git_status(command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        assert command[:3] == ["git", "status", "--porcelain"]
        return subprocess.CompletedProcess(
            command, 0, " M bindings/python/src/lib.rs\n", ""
        )

    monkeypatch.setattr(release, "run", git_status)
    with pytest.raises(release.ReleaseError, match="clean source checkout"):
        release.require_clean_source()


def test_default_profile_checks_pixel_interpretation() -> None:
    source = release_acceptance.fields(
        release_acceptance.fixture(release_acceptance.INSTANCES[0])
    )
    modified = {**source, (0x0028, 0x0103): b"\x01\x00"}
    with pytest.raises(RuntimeError, match="pixel.*interpretation"):
        release_acceptance.require_preserved_pixels(source, modified)


def test_second_instance_original_uid_is_a_canary() -> None:
    with pytest.raises(RuntimeError, match="canary survived"):
        release_acceptance.require_no_source_canaries(release_acceptance.INSTANCES[1])


@pytest.mark.parametrize("date", [b"20240231", b"20240102", b"19000101", b"2024AA01"])
def test_release_rejects_invalid_or_unchanged_study_date(date: bytes) -> None:
    with pytest.raises((RuntimeError, ValueError)):
        release_acceptance.require_shifted_date(date, date)


@pytest.mark.parametrize("escaped", [False, True])
def test_validator_report_cannot_expose_original_id(escaped: bool) -> None:
    report = json.dumps(
        {"conformant": False, "source": release_acceptance.PATIENT.decode("ascii")}
    ).encode()
    if escaped:
        report = report.replace(b"-", rb"\u002d")
    with pytest.raises(RuntimeError, match="canary survived"):
        release_acceptance.require_validation_report(report, conformant=False)


@pytest.mark.parametrize(
    "value",
    [
        b"\0\0",
        b"2.25.01\0",
        b"2.25.3.",
        b"2.25.10",
        b"2.25.1\0",
        b"9.99.1",
        b"2.25.340282366920938463463374607431768211456",
    ],
)
def test_release_rejects_invalid_uid(value: bytes) -> None:
    with pytest.raises(RuntimeError, match="Invalid replacement UID"):
        release_acceptance.valid_uid(value)


@pytest.mark.parametrize(
    "token", [release_acceptance.KEY, release_acceptance.STUDY_DATE]
)
def test_release_rejects_sensitive_fixture_diagnostics(
    monkeypatch: pytest.MonkeyPatch, token: bytes
) -> None:
    monkeypatch.setattr(
        release_acceptance.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args, 1, b"", token),
    )
    with pytest.raises(RuntimeError, match="canary survived"):
        release_acceptance.run("dicom-anonymize")


def test_release_rejects_pixel_frame_count_change() -> None:
    source = release_acceptance.fields(
        release_acceptance.fixture(release_acceptance.INSTANCES[0])
    )
    with pytest.raises(RuntimeError, match="pixel.*interpretation"):
        release_acceptance.require_preserved_pixels(
            source, {**source, (0x0028, 0x0008): b"2 "}
        )


@pytest.mark.parametrize("name", release_acceptance.NAME.split(b"^"))
def test_individual_patient_name_components_are_canaries(name: bytes) -> None:
    with pytest.raises(RuntimeError, match="canary survived"):
        release_acceptance.require_no_source_canaries(name)


@pytest.mark.parametrize(
    "header", [b"\x28\x00\x10\x00US", b"\x20\x00\x0d\x00UI", b"\x10\x00\x20\x00LO"]
)
def test_release_rejects_wrong_synthetic_attribute_vr(header: bytes) -> None:
    fixture = release_acceptance.fixture(release_acceptance.INSTANCES[0])
    altered = fixture.replace(header, header[:4] + b"SH")
    assert altered != fixture
    with pytest.raises(RuntimeError, match="synthetic attribute VR"):
        release_acceptance.fields(altered)


@pytest.mark.parametrize("case_count", [0, 1, 2])
def test_wheel_requires_executed_tests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case_count: int
) -> None:
    monkeypatch.setenv("PYTEST_ADDOPTS", "--collect-only")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    monkeypatch.setattr(release, "REPOSITORY_ROOT", tmp_path)
    suite = tmp_path / validate_release.WHEEL_TEST_FILE
    suite.parent.mkdir()
    suite.write_text("def test_first(): ...\ndef test_second(): ...\n")

    def fake_run(command: list[str], *, env: dict[str, str]) -> None:
        assert "PYTEST_ADDOPTS" not in env and "PYTHONPATH" not in env
        assert "-I" in command
        junit = next(arg for arg in command if arg.startswith("--junitxml="))
        cases = "".join(
            f"<testcase name='{name}'/>"
            for name in ("test_first", "test_second")[:case_count]
        )
        Path(junit.split("=", 1)[1]).write_text(f"<testsuite>{cases}</testsuite>")

    monkeypatch.setattr(release, "run", fake_run)
    wheel = tmp_path / "candidate.whl"
    if case_count == 2:
        validate_release.validate_wheel(wheel)
    else:
        with pytest.raises(release.ReleaseError, match="did not all run and pass"):
            validate_release.validate_wheel(wheel)


@pytest.mark.parametrize("tag_commit", ["a" * 40, "b" * 40, None])
def test_tagged_source_must_match(
    monkeypatch: pytest.MonkeyPatch, tag_commit: str | None
) -> None:
    def fake_run(
        command: list[str], *, capture: bool
    ) -> subprocess.CompletedProcess[str]:
        assert capture and command == [
            "git",
            "rev-parse",
            "--verify",
            "refs/tags/v1.2.0^{commit}",
        ]
        if tag_commit is None:
            raise subprocess.CalledProcessError(1, command)
        return subprocess.CompletedProcess(command, 0, tag_commit + "\n", "")

    monkeypatch.setattr(release, "run", fake_run)
    if tag_commit == "a" * 40:
        release.require_tagged_source("v1.2.0", "a" * 40)
    else:
        with pytest.raises(release.ReleaseError, match="release tag"):
            release.require_tagged_source("v1.2.0", "a" * 40)


def test_release_checksum_manifest_does_not_follow_symlinks(tmp_path: Path) -> None:
    assets, _ = packaged_assets(tmp_path)
    manifest = assets / release.CHECKSUM_FILE
    target = tmp_path / "manifest"
    manifest.rename(target)
    manifest.symlink_to(target)
    with pytest.raises(release.ReleaseError, match="manifest must be a regular file"):
        validate_release.verify_assets(assets, "1.2.0", {})


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX named pipes only")
def test_evidence_writer_does_not_replace_a_named_pipe(tmp_path: Path) -> None:
    path = tmp_path / "report.json"
    os.mkfifo(path)
    with pytest.raises(
        release.ReleaseError, match="destination must be a regular file"
    ):
        release.replace_text(path, "evidence")
    assert stat.S_ISFIFO(path.lstat().st_mode)
