"""Seal the exact packaged artifacts and their evidence for handoff."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from tools.ci import release, validate_release


def assemble(tag: str, assets: Path, bundle: Path, *, candidate: bool = False) -> str:
    release.require_clean_source()
    version = release.check_version(tag, candidate=candidate)
    commit = release.git_commit()
    if not candidate:
        release.require_tagged_source(tag, commit)
    edition = release.profile_edition()
    mode = "candidate" if candidate else "tagged"
    report_path = bundle / "release-validation.json"
    notes_path = bundle / "release-notes.md"
    if report_path.is_symlink() or not report_path.is_file():
        raise release.ReleaseError("validation report must be a regular file")
    evidence = json.loads(report_path.read_bytes())
    if not isinstance(evidence, dict):
        raise release.ReleaseError("validation report must be an object")
    ci = validate_release.ci_identity()
    if any(
        evidence.get(key) != expected
        for key, expected in {
            "schema_version": 1,
            "status": "pass",
            "tag": tag,
            "mode": mode,
            "commit": commit,
            "ci": ci,
            "dicom_profile_edition": edition,
        }.items()
    ):
        raise release.ReleaseError("validation report did not pass for this build")
    checks = evidence.get("checks")
    if (
        not isinstance(checks, dict)
        or checks.keys() != validate_release.REQUIRED_CHECKS
        or any(status != "pass" for status in checks.values())
    ):
        raise release.ReleaseError(
            "validation report has missing or non-passing checks"
        )

    digests: dict[str, str] = {}
    anonymize, validator, wheel = validate_release.verify_assets(
        assets, version, digests
    )
    if digests != evidence.get("asset_sha256"):
        raise release.ReleaseError("package contents changed after validation")
    # Generate notes from the verified package, not a pre-existing snapshot.
    notes = release.release_notes(
        tag=tag,
        version=version,
        commit=commit,
        changelog=release.changelog_section(
            (release.REPOSITORY_ROOT / "CHANGELOG.md").read_text(encoding="utf-8"),
            version,
        ),
        edition=edition,
        audit_summary=(assets / f"security-audit-{version}.md").read_text(
            encoding="utf-8"
        ),
        checksums=(assets / release.CHECKSUM_FILE).read_text(encoding="utf-8"),
        candidate=candidate,
    )
    release.replace_text(notes_path, notes)
    manifest = {
        "schema_version": 1,
        "scope": "library_release_evidence",
        "repository": ci["repository"]
        or release.REPOSITORY_URL.removeprefix("https://github.com/"),
        "tag": tag,
        "version": version,
        "mode": mode,
        "commit": commit,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "ci": ci,
        "configuration": {
            "target": release.RUST_TARGET,
            "dicom_profile_edition": edition,
            "build_options": ["--locked", "--release", *release.STRIP_SYMBOLS],
            "runtime_requirements": [
                "Linux x86_64 (glibc)",
                "CPython 3.10+ for the abi3 wheel",
            ],
        },
        "deliverables": [
            {"name": path.name, "sha256": digests[path.name]}
            for path in (anonymize, validator, wheel)
        ],
        "evidence": {
            **{
                name: digest
                for name, digest in digests.items()
                if name not in {anonymize.name, validator.name, wheel.name}
            },
            release.CHECKSUM_FILE: release.sha256(assets / release.CHECKSUM_FILE),
            report_path.name: release.sha256(report_path),
            notes_path.name: release.sha256(notes_path),
        },
    }
    manifest_path = bundle / "release-manifest.json"
    release.replace_text(
        manifest_path, json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    )
    digest = release.sha256(manifest_path)
    line = f"{manifest_path.name} SHA-256: {digest}"
    print(line)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(summary).open("a", encoding="utf-8") as stream:
            stream.write(f"\n## Release evidence bundle\n\n{line}\n\n{notes}")
    return digest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--mode", choices=("tagged", "candidate"), default="tagged")
    parser.add_argument("--output", type=Path, default=release.DEFAULT_OUTPUT)
    parser.add_argument("--bundle", type=Path, required=True)
    args = parser.parse_args()
    assets, bundle = args.output.resolve(), args.bundle.resolve()
    if bundle == assets or assets in bundle.parents:
        parser.error("--bundle must be outside the release asset directory")
    try:
        assemble(args.tag, assets, bundle, candidate=args.mode == "candidate")
    except (release.ReleaseError, OSError, ValueError) as error:
        print(f"release evidence: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
