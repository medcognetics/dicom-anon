# Known anomalies

This list records the known anomalies of `dicom-anon` for SOUP evaluation (IEC 62304 7.1.3). Each release reviews and updates it before the tag. The release notes link to the copy of this file at the tag, and they include the dependency audit result from the release build.

The list applies to the version in the heading. It is not a risk assessment. The user of this software must evaluate each anomaly against the intended use and record the result in the user's own quality system.

## Version 0.2.0

Reviewed: 2026-10-19, at `master` commit `d06f0fc` plus the release-tooling change for [#22](https://github.com/medcognetics/dicom-anon/issues/22). Updated 2026-10-23 for the move to GitHub-hosted CI ([#10](https://github.com/medcognetics/dicom-anon/issues/10), [#45](https://github.com/medcognetics/dicom-anon/issues/45)), and 2026-12-14 for the Nightly text-detector failure ([#56](https://github.com/medcognetics/dicom-anon/issues/56)) and to make the CUDA check optional for a release ([#45](https://github.com/medcognetics/dicom-anon/issues/45)).

Closed before this release: [#18](https://github.com/medcognetics/dicom-anon/issues/18) (pixel-risk gates and JPEG 2000 comment removal; JPEG and JPEG-LS segment removal followed in [#28](https://github.com/medcognetics/dicom-anon/pull/28)), [#19](https://github.com/medcognetics/dicom-anon/issues/19) (Safe Harbor UID listing and generation), [#20](https://github.com/medcognetics/dicom-anon/issues/20) (fail-closed descriptor dummies), [#21](https://github.com/medcognetics/dicom-anon/issues/21) (mammography and JPEG 2000 fixtures), and [#14](https://github.com/medcognetics/dicom-anon/issues/14) and [#57](https://github.com/medcognetics/dicom-anon/issues/57) (scheduled security audit; the Rust, npm, Python and workflow findings were resolved, and the Security audit job of [Dependency Health run 49340951634](https://github.com/medcognetics/dicom-anon/actions/runs/49340951634) passed at `f216572`). See the changelog. This list was updated 2026-12-14 for the security audit at `master` commit `b1390a4` plus the change for [#57](https://github.com/medcognetics/dicom-anon/issues/57): the closure of #14 and #57, and the new `chrono` supplier risk.

### Open defects and gaps

| ID | Anomaly | Effect | Workaround or control |
|---|---|---|---|
| [#56](https://github.com/medcognetics/dicom-anon/issues/56) | The scheduled Nightly job failed from 2026-11-17, because rust-cache saved the installed text detector as an empty folder and `make test-text-detector` checked it instead of installing. It replaces [#10](https://github.com/medcognetics/dicom-anon/issues/10), the earlier failure on the self-hosted `beryl` runner; Nightly now runs on GitHub-hosted Linux. | Until a Nightly run passes on the release commit, the release precondition "nightly validation passes on the tagged commit" is not met. This is a CI defect, not a product defect. | Run the Nightly workflow on the release commit before the tag. |
| [#45](https://github.com/medcognetics/dicom-anon/issues/45) | GitHub Actions no longer runs the CUDA report job (CPU and CUDA semantic parity, CUDA CLI), because the public repository uses only GitHub-hosted runners. | CUDA execution-provider behavior is not verified automatically. CI runs the pinned model on CPU (`make report-integration`) on every pull request, but not the 84% coverage floor. | A release does not require a CUDA run; its release notes say whether `--device cuda` was verified. Before relying on `--device cuda`, run `make report-cuda-integration` on a controlled GPU host and keep the result. Before a release, run `make report-integration-coverage` and keep the result. |

### Supplier risks (unmaintained dependencies)

| Advisory | Crate | Reason it is present | Status |
|---|---|---|---|
| [RUSTSEC-2021-0153](https://rustsec.org/advisories/RUSTSEC-2021-0153.html) | `encoding` 0.2.33 (unmaintained) | `dicom-rs` 0.10 uses it to decode DICOM Specific Character Sets. | No vulnerability is reported. A replacement needs an upstream change or a behavior-sensitive fork. Reassess when `dicom-rs` changes. |
| [RUSTSEC-2026-0543](https://rustsec.org/advisories/RUSTSEC-2026-0543.html) | `chrono` 0.4.42 (unmaintained) | The workspace pins it directly: the anonymizer uses it for DA, DT and TM date shifting (`core/src/temporal.rs`). `dicom-rs` 0.10 and the Arrow crates of the Parquet export also use it for date and time values. | No vulnerability is reported. Reassess when the workspace `chrono` pin, `dicom-rs` or `arrow` changes. A replacement changes the date-shift path and needs its anonymization verification again. |
| [RUSTSEC-2024-0436](https://rustsec.org/advisories/RUSTSEC-2024-0436.html) | `paste` 1.0.15 (unmaintained) | Transitive dependency of the Parquet and tokenizer crates. It is a compile-time macro crate. | No vulnerability is reported. Reassess when `parquet` or `tokenizers` changes. |

`make audit` reports these advisories as non-blocking warnings. See [Key management and disclosure safety](security.md#dependency-audit).

### Scope limits

These limits are design boundaries, not defects. [Conformance and scope](conformance.md) is the normative statement.

- Under `dicom` and `dicom-extended`, `burned_in_text` = `auto` turns the check off, so the tool does not decode or inspect pixel samples. Under `safe-harbor-metadata`, a heuristic detector censors burned-in text in the pixel samples ([#47](https://github.com/medcognetics/dicom-anon/issues/47)). It can miss text: low-contrast, dark or semi-transparent text, short text next to tissue, rotated, very large or very small text, and text in overlays or other objects. It does not inspect faces, and it does not claim the Clean Pixel Data or Clean Recognizable Visual Features options. It fails closed on a transfer syntax or frame that it cannot decode or whose decoded samples do not match the header, and on a text line with tissue in its region. Text in a lossy image usually fails closed too, because ringing around it is not exact background. The optional Burned In Annotation and SOP Class gates and the removal of codestream comment and application segments reduce the risk further. Burned-in text that the detector misses stays a caller risk, also when Burned In Annotation is `NO`. See [Burned-in text](conformance.md#burned-in-text). The optional pinned text-detection model (`--burned-in-text-detector model` or `both`) finds more text, but its recall on real MG and DBT has not been measured, and its output can differ between processor types, an accepted exception to output determinism: run source-aware validation on the anonymizing host or the same processor type.
- A passing `dicom-validate` report is a confidentiality-policy result. It is not a complete SOP Class or IOD validation, and it does not show that Type 1 and Type 2 requirements are satisfied.
- In `safe-harbor-metadata` mode, the caller is responsible for the patient scope, the UID map, descriptor outputs, and safe-private entries, and for whether they contain or encode PHI.
- The covered entity keeps the Safe Harbor re-identification-code controls and the "actual knowledge" determination.
- Filenames, paths, archives, manifests, logs, and linked databases are outside the tool.
- Cross-file consistency is a caller-level batch check.
- `report-anon` detection is fallible. Its output always has `human_review_required=true`.
- Release binaries and the wheel are for Linux x86_64 with glibc. They are built in an Ubuntu 24.04 container (glibc 2.39). The wheel platform tag states the minimum glibc version that maturin found. Test the binaries on the target system. Other platforms must build from source.
- The software makes no HIPAA, GDPR, FDA, or ISO 13485 compliance claim.
