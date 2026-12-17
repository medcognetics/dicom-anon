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
2. In the run's Summary, find **Packaged release validation**. Require a
   successful run and `"status": "pass"`. Save the JSON in the controlled
   release record with the run URL, source SHA, version, and the reviewer's
   disposition. A missing or failed summary is not evidence of a pass.
3. The tagged workflow rebuilds the distribution and runs the same gate before
   it creates a draft release. Use evidence from that tagged run for final
   release review. Check that its version and commit match the intended release
   and that the asset digests agree with the release's `SHA256SUMS`. The manual
   run alone is not evidence for the bytes distributed by a later build.

The same check can be run on already packaged assets from a checkout of their
source commit:

```sh
uv run --project tools/ci --frozen python -m tools.ci.validate_release \
  --tag vX.Y.Z --mode candidate --report target/release-validation.json
```

Supply `--output` if the package directory is not `target/release-assets`.
`make release-assets RELEASE_TAG=vX.Y.Z RELEASE_MODE=candidate` builds and
validates the package after `make audit`. Omit candidate mode for a dated release. The JSON is written outside the asset directory.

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
