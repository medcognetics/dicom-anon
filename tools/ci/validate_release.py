"""Validate packaged Linux release assets and emit non-sensitive evidence."""

from __future__ import annotations

import argparse
import ast
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from tools.ci import release, release_acceptance


REQUIRED_CHECKS = {
    "asset_checksums",
    "linux_binary_identity",
    "dicom_metadata_and_pixel_preservation",
    "dicom_determinism_and_study_linkage",
    "dicom_rejects_invalid_or_unanonymized",
    "python_wheel_binding",
}


def ci_identity() -> dict[str, str | None]:
    return {
        "repository": os.getenv("GITHUB_REPOSITORY"),
        "run_id": os.getenv("GITHUB_RUN_ID"),
        "attempt": os.getenv("GITHUB_RUN_ATTEMPT"),
    }


def verify_assets(
    directory: Path, version: str, digests: dict[str, str]
) -> tuple[Path, Path, Path]:
    """Verify a complete, unique manifest before invoking any packaged code."""
    checksum_path = directory / release.CHECKSUM_FILE
    if checksum_path.is_symlink() or not checksum_path.is_file():
        raise release.ReleaseError("checksum manifest must be a regular file")
    manifest = checksum_path.read_text(encoding="ascii")
    expected: dict[str, str] = {}
    for line in manifest.splitlines():
        entry = re.fullmatch(r"([0-9a-f]{64})  ([A-Za-z0-9][A-Za-z0-9._-]*)", line)
        if not entry or entry[2] in expected or entry[2] == release.CHECKSUM_FILE:
            raise release.ReleaseError("invalid or duplicate checksum entry")
        expected[entry[2]] = entry[1]
    files = {
        path.name
        for path in directory.iterdir()
        if path.name not in (release.CHECKSUM_FILE, release.OUTPUT_MARKER)
    }
    if not expected or files != expected.keys():
        raise release.ReleaseError(
            "checksum manifest does not cover the asset directory"
        )
    binaries = [f"{name}-{version}-{release.RUST_TARGET}" for name in release.BINARIES]
    wheels = [
        name
        for name in expected
        if re.fullmatch(
            rf"dicom_anon-{re.escape(version)}-cp310-abi3-manylinux_\d+_\d+_x86_64"
            r"(?:\.manylinux_\d+_\d+_x86_64)*\.whl",
            name,
        )
    ]
    if len(wheels) != 1 or not set(binaries) <= files:
        raise release.ReleaseError("expected two Linux CLI binaries and one abi3 wheel")
    if files != {*binaries, *wheels, *release.expected_supporting_assets(version)}:
        raise release.ReleaseError("incomplete or unexpected release asset inventory")
    for name, digest in expected.items():
        path = directory / name
        if path.is_symlink() or not path.is_file() or release.sha256(path) != digest:
            raise release.ReleaseError(f"checksum verification failed for {name}")
    digests.update(expected)
    return directory / binaries[0], directory / binaries[1], directory / wheels[0]


def require_binary_identity(
    anonymize: Path, validate: Path, version: str, sha: str
) -> None:
    for name, path in zip(release.BINARIES, (anonymize, validate), strict=True):
        result = subprocess.run(
            [str(path), "--version"],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        release.require_version_text(result.stdout, name, version, sha)


WHEEL_TEST_FILE = Path("tests/test_python_binding.py")
WHEEL_TEST_RUNNER = """
import sys
from importlib import import_module
from pathlib import Path
from zipfile import ZipFile

import pytest

wheel, *args = sys.argv[1:]
with ZipFile(wheel) as archive:
    for name in ("dicom_anon_python", "dicom_anon_python.dicom_anon_python"):
        module = import_module(name)
        path = Path(module.__file__)
        if path.read_bytes() != archive.read("dicom_anon_python/" + path.name):
            raise RuntimeError("Imported binding does not match the candidate wheel")
raise SystemExit(pytest.main(args))
"""


def validate_wheel(wheel: Path) -> None:
    # Run from an isolated uv environment with no development Python path or pytest config.
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("PYTEST_", "PYTHON"))
    }
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    source = (release.REPOSITORY_ROOT / WHEEL_TEST_FILE).read_text(encoding="utf-8")
    expected = {
        node.name
        for node in ast.parse(source).body
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")
    }
    with tempfile.TemporaryDirectory(prefix="dicom-anon-wheel-") as tmp:
        junit = Path(tmp) / "wheel-tests.xml"
        config = Path(tmp) / "pytest.ini"
        config.write_text("[pytest]\n", encoding="utf-8")
        release.run(
            [
                "uv",
                "run",
                "--project",
                "tools/ci",
                "--frozen",
                "--isolated",
                "--with",
                str(wheel),
                "python",
                "-I",
                "-c",
                WHEEL_TEST_RUNNER,
                str(wheel),
                "-c",
                str(config),
                "-q",
                f"--junitxml={junit}",
                str(WHEEL_TEST_FILE),
            ],
            env=env,
        )
        try:
            cases = ET.parse(junit).findall(".//testcase")
        except (OSError, ET.ParseError) as error:
            raise release.ReleaseError(
                "missing or invalid wheel test results"
            ) from error
        actual = {case.get("name", "").partition("[")[0] for case in cases}
        if (
            not expected
            or actual != expected
            or any(
                any(
                    case.find(outcome) is not None
                    for outcome in ("skipped", "error", "failure")
                )
                for case in cases
            )
        ):
            raise release.ReleaseError("wheel tests did not all run and pass")


def record(name: str, check: Callable[[], object], results: dict[str, str]) -> bool:
    try:
        check()
    except (
        AssertionError,
        OSError,
        RuntimeError,
        ValueError,
        release.ReleaseError,
        subprocess.SubprocessError,
    ) as error:
        detail = (
            str(error)
            if isinstance(error, release_acceptance.AcceptanceError)
            else type(error).__name__
        )
        print(f"{name}: FAIL ({detail})", file=sys.stderr)
        results[name] = "fail"
        return False
    print(f"{name}: PASS")
    results[name] = "pass"
    return True


def validate(tag: str, assets: Path, report: Path, *, candidate: bool = False) -> bool:
    release.require_clean_source()
    version = release.check_version(tag, candidate=candidate)
    sha = release.git_commit()
    if not candidate:
        release.require_tagged_source(tag, sha)
    started = datetime.now(timezone.utc).isoformat()
    digests: dict[str, str] = {}
    results: dict[str, str] = {"asset_checksums": "fail"}
    try:
        anonymize, validator, wheel = verify_assets(assets.resolve(), version, digests)
    except (release.ReleaseError, OSError, ValueError) as error:
        print(f"asset_checksums: FAIL ({error})", file=sys.stderr)
    else:
        print("asset_checksums: PASS")
        results["asset_checksums"] = "pass"
        identity_ok = record(
            "linux_binary_identity",
            lambda: require_binary_identity(anonymize, validator, version, sha),
            results,
        )
        with tempfile.TemporaryDirectory(prefix="dicom-anon-validation-") as tmp:
            for name, check in release_acceptance.cases(
                anonymize, validator, Path(tmp)
            ).items():
                if identity_ok:
                    record(name, check, results)
                else:
                    results[name] = "not_run"
        record("python_wheel_binding", lambda: validate_wheel(wheel), results)

    passed = results.keys() == REQUIRED_CHECKS and all(
        status == "pass" for status in results.values()
    )
    evidence = {
        "schema_version": 1,
        "status": "pass" if passed else "fail",
        "tag": tag,
        "mode": "candidate" if candidate else "tagged",
        "commit": sha,
        "dicom_profile_edition": release.profile_edition(),
        "platform": {"system": platform.system(), "architecture": platform.machine()},
        "started_at_utc": started,
        "finished_at_utc": datetime.now(timezone.utc).isoformat(),
        "ci": ci_identity(),
        "asset_sha256": digests,
        "checks": results,
    }
    payload = json.dumps(evidence, indent=2, sort_keys=True) + "\n"
    report.parent.mkdir(parents=True, exist_ok=True)
    release.replace_text(report, payload)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(summary).open("a", encoding="utf-8") as stream:
            stream.write(f"## Packaged release validation\n\n```json\n{payload}```\n")
    return passed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--mode", choices=("tagged", "candidate"), default="tagged")
    parser.add_argument("--output", type=Path, default=release.DEFAULT_OUTPUT)
    parser.add_argument("--report", type=Path, required=True)
    options = parser.parse_args()
    report = options.report.parent.resolve() / options.report.name
    assets = options.output.resolve()
    if report == assets or assets in report.parents:
        parser.error("--report must be outside the asset directory")
    try:
        return (
            0
            if validate(
                options.tag, assets, report, candidate=options.mode == "candidate"
            )
            else 1
        )
    except (release.ReleaseError, OSError, subprocess.SubprocessError) as error:
        print(f"release validation: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
