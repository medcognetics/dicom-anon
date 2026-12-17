# Release validation for Quality

The **Release** workflow validates the actual Linux x86_64 `dicom-anonymize`
and `dicom-validate` binaries and the CPython abi3 wheel. It uses generated
DICOM fixtures and does not need patient data, a GPU, or additional model assets.

## Before a release

1. Open **Actions → Release → Run workflow** and select the branch containing
   the exact candidate commit. A manual run reads the version from the manifests;
   it accepts a version heading marked `Unreleased`, runs the release audit, builds and validates the assets, but creates no tag
   and no GitHub release. Confirm the run is for the intended commit, not just the
   intended branch.
2. In the run's Summary, find **Packaged release validation** and the manifest
   digest under **Release evidence bundle**. Require a successful run and
   `"status": "pass"`. A missing or failed summary is not evidence of a pass.
3. The tagged workflow rebuilds and gates the exact artifacts it attaches to
   the draft release with `release-manifest.json`, `release-validation.json`,
   and `release-notes.md`. Check the manifest SHA-256 against the tagged run's
   summary. Use the manifest to verify `SHA256SUMS` and the evidence files
   before checking the packaged assets against `SHA256SUMS`.
   Keep the release URL, manifest digest, version, source commit and review
   disposition in a durable record. Use the manual run for feedback, not as
   evidence for bytes from a later build. Record the permitted use and any
   exceptions in the review. The bundle is technical evidence, not authorization.
   This library does not require its own product ECR. Products consuming the
   library handle updates under their own change control.

The same check can be run on already packaged assets from a clean checkout of
their source commit:

```sh
uv run --project tools/ci --frozen python -m tools.ci.validate_release \
  --tag vX.Y.Z --mode candidate --report target/release-validation.json
```

Supply `--output` if the package directory is not `target/release-assets`.
For a tagged build, omit `--mode candidate` and check out the tag. If checking
downloaded assets, keep `release-manifest.json`, `release-validation.json`, and
`release-notes.md` outside the package directory. Include all files listed in
`SHA256SUMS` and the checksum file itself. After verifying the hashes against
the reviewed manifest, restore execute permission on the two Linux binaries
before running the check.
`make release-assets RELEASE_TAG=vX.Y.Z RELEASE_MODE=candidate` builds and
validates the package after `make audit`. For a dated release, omit candidate mode and check out the release tag. The JSON is
written outside the asset directory.

## What a pass demonstrates

| Check | Evidence |
| --- | --- |
| Asset checksums | Every packaged file is covered by the manifest; missing or changed assets fail. |
| Binary identity | Both packaged executables run and identify the intended version and commit. |
| DICOM metadata and pixel preservation | The default policy removes synthetic metadata canaries and private content, writes a valid output, and preserves the fixture's pixel samples. |
| Determinism and linkage | Repeat runs with the same test key match, and related DICOM instances keep their shared study/series relationships. |
| Negative handling | Malformed input is rejected without usable output, and the validator rejects unprocessed input. |
| Python wheel | The actual wheel installs in an isolated environment and passes the binding tests. |

The packaged-asset check is not evidence of full PS3.15 conformance,
burned-in text detection across real clinical images, or clinical performance.
It does not validate separately built report, Parquet, Node.js, or CUDA
deliverables. Use the broader CI results, known anomalies and any
use-specific validation separately. No source DICOMs, generated DICOMs, or
test keys are included in the JSON.

A weekly run can use the workflow in candidate mode on the default branch
(schedule events must not publish a release). It is not enabled by default:
the existing nightly already validates and builds the workspace, and an
on-demand run is needed for the exact release candidate in either case.
