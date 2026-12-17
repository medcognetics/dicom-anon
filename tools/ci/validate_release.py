"""Validate packaged Linux release assets and emit non-sensitive evidence."""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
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
    manifest = (directory / release.CHECKSUM_FILE).read_text(encoding="ascii")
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


def validate_wheel(wheel: Path) -> None:
    # Keep the package in an isolated environment, not a development installation.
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
            "pytest",
            "-q",
            "tests/test_python_binding.py",
        ]
    )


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
        print(f"{name}: FAIL ({type(error).__name__})", file=sys.stderr)
        results[name] = "fail"
        return False
    print(f"{name}: PASS")
    results[name] = "pass"
    return True


def validate(tag: str, assets: Path, report: Path, *, candidate: bool = False) -> bool:
    version = release.check_version(tag, candidate=candidate)
    sha = release.git_commit()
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
    report.write_text(payload, encoding="utf-8")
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
    report = options.report.resolve()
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
