"""Synthetic end-to-end checks for the packaged DICOM command-line programs.

The fixture and small Explicit VR Little Endian reader are independent of Rust
and the packaged Python extension. They cover a deliberately narrow baseline,
not general DICOM parsing or de-identification effectiveness.
"""

from __future__ import annotations

import json
import struct
import subprocess
from collections.abc import Callable
from pathlib import Path

Tag = tuple[int, int]
TRANSFER_SYNTAX = b"1.2.840.10008.1.2.1"
SOP_CLASS = b"1.2.840.10008.5.1.4.1.1.7"
STUDY = b"2.25.227218182845904523536028747135266249"
SERIES = b"2.25.427218182845904523536028747135266249"
INSTANCES = (
    b"2.25.627218182845904523536028747135266249",
    b"2.25.827218182845904523536028747135266249",
)
NAME = b"Synthetic^AcceptanceCanary"
PATIENT = b"SYNTH-RELEASE-PATIENT"
PRIVATE = b"SYNTH-RELEASE-PRIVATE-CANARY"
PRIVATE_CREATOR = b"SYNTH-RELEASE-CREATOR"
PIXELS = bytes((0, 8, 42, 160, 218, 255))
KEY = b"synthetic-release-test-key-only!0"
LONG_VRS = {
    b"OB",
    b"OD",
    b"OF",
    b"OL",
    b"OV",
    b"OW",
    b"SQ",
    b"SV",
    b"UC",
    b"UN",
    b"UR",
    b"UT",
    b"UV",
}
UNDEFINED = 0xFFFFFFFF


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise RuntimeError(reason)


def element(tag: Tag, vr: bytes, value: bytes) -> bytes:
    if len(value) % 2:
        value += b"\0" if vr == b"UI" else b" "
    size = (
        b"\0\0" + struct.pack("<I", len(value))
        if vr in LONG_VRS
        else struct.pack("<H", len(value))
    )
    return struct.pack("<HH", *tag) + vr + size + value


def fixture(instance: bytes) -> bytes:
    meta = b"".join(
        element(tag, vr, value)
        for tag, vr, value in (
            ((2, 1), b"OB", b"\0\1"),
            ((2, 2), b"UI", SOP_CLASS),
            ((2, 3), b"UI", instance),
            ((2, 16), b"UI", TRANSFER_SYNTAX),
            ((2, 18), b"UI", b"2.25.1"),
        )
    )
    dataset = (
        ((0x0008, 0x0016), b"UI", SOP_CLASS),
        ((0x0008, 0x0018), b"UI", instance),
        ((0x0008, 0x0020), b"DA", b"20240102"),
        ((0x0008, 0x0060), b"CS", b"OT"),
        ((0x0010, 0x0010), b"PN", NAME),
        ((0x0010, 0x0020), b"LO", PATIENT),
        ((0x0011, 0x0010), b"LO", PRIVATE_CREATOR),
        ((0x0011, 0x1010), b"LO", PRIVATE),
        ((0x0020, 0x000D), b"UI", STUDY),
        ((0x0020, 0x000E), b"UI", SERIES),
        ((0x0028, 0x0002), b"US", struct.pack("<H", 1)),
        ((0x0028, 0x0004), b"CS", b"MONOCHROME2"),
        ((0x0028, 0x0010), b"US", struct.pack("<H", 2)),
        ((0x0028, 0x0011), b"US", struct.pack("<H", 3)),
        ((0x0028, 0x0100), b"US", struct.pack("<H", 8)),
        ((0x0028, 0x0101), b"US", struct.pack("<H", 8)),
        ((0x0028, 0x0102), b"US", struct.pack("<H", 7)),
        ((0x0028, 0x0103), b"US", struct.pack("<H", 0)),
        ((0x7FE0, 0x0010), b"OB", PIXELS),
    )
    return (
        b"\0" * 128
        + b"DICM"
        + element((2, 0), b"UL", struct.pack("<I", len(meta)))
        + meta
        + b"".join(element(tag, vr, value) for tag, vr, value in dataset)
    )


def fields(data: bytes) -> dict[Tag, bytes]:
    """Collect top-level scalar values; skip sequence contents, including undefined lengths."""
    require(data[128:132] == b"DICM", "Output is not DICOM Part 10")

    def scan(start: int, stop: Tag | None, values: dict[Tag, bytes] | None) -> int:
        offset = start
        while offset < len(data):
            require(offset + 8 <= len(data), "Truncated DICOM output header")
            tag = struct.unpack_from("<HH", data, offset)
            if tag[0] == 0xFFFE:
                length = struct.unpack_from("<I", data, offset + 4)[0]
                offset += 8
                if tag == stop:
                    require(length == 0, "Malformed DICOM output delimiter")
                    return offset
                require(tag == (0xFFFE, 0xE000), "Unexpected DICOM output delimiter")
                offset = (
                    scan(offset, (0xFFFE, 0xE00D), None)
                    if length == UNDEFINED
                    else offset + length
                )
                continue
            vr = data[offset + 4 : offset + 6]
            require(vr.isalpha() and vr.isupper(), "Expected Explicit VR output")
            if vr in LONG_VRS:
                require(offset + 12 <= len(data), "Truncated DICOM output length")
                length = struct.unpack_from("<I", data, offset + 8)[0]
                offset += 12
            else:
                length = struct.unpack_from("<H", data, offset + 6)[0]
                offset += 8
            if length == UNDEFINED:
                require(vr == b"SQ", "Unexpected undefined-length scalar output")
                offset = scan(offset, (0xFFFE, 0xE0DD), None)
            else:
                end = offset + length
                require(end <= len(data), "Truncated DICOM output value")
                if values is not None and vr != b"SQ":
                    require(tag not in values, "Duplicate DICOM output value")
                    values[tag] = data[offset:end]
                offset = end
        require(stop is None and offset == len(data), "Unterminated DICOM output")
        return offset

    values: dict[Tag, bytes] = {}
    scan(132, None, values)
    require(
        values.get((2, 16), b"").rstrip(b"\0") == TRANSFER_SYNTAX,
        "Unexpected transfer syntax",
    )
    return values


def run(*command: Path | str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(command, capture_output=True, check=False, timeout=30)


def prepare(
    scratch: Path, name: str, instance: bytes = INSTANCES[0]
) -> tuple[Path, Path, Path]:
    directory = scratch / name
    directory.mkdir()
    key = directory / "fixture.key"
    key.write_bytes(KEY)
    source = directory / "synthetic.dcm"
    source.write_bytes(fixture(instance))
    return key, source, directory / "anonymized.dcm"


def cases(
    anonymize: Path, validate: Path, scratch: Path
) -> dict[str, Callable[[], None]]:
    def metadata_and_pixels() -> None:
        key, source, output = prepare(scratch, "metadata")
        result = run(anonymize, source, output, "--key-file", key)
        require(
            result.returncode == 0 and not result.stdout, "Packaged anonymizer failed"
        )
        data = output.read_bytes()
        values = fields(data)
        require(
            not any(
                value in data
                for value in (
                    NAME,
                    PATIENT,
                    PRIVATE,
                    PRIVATE_CREATOR,
                    STUDY,
                    SERIES,
                    INSTANCES[0],
                )
            ),
            "Original identifying fixture canary survived",
        )
        require(
            values.get((0x0012, 0x0062)) == b"YES ",
            "Patient Identity Removed marker is missing",
        )
        require(
            values.get((0x0008, 0x0016), b"").rstrip(b"\0") == SOP_CLASS,
            "SOP class changed",
        )
        instance = values.get((0x0008, 0x0018), b"")
        require(
            bool(instance) and values.get((2, 3)) == instance,
            "File meta and dataset instance UID disagree",
        )
        require(
            values.get((0x7FE0, 0x0010)) == PIXELS,
            "Default profile changed synthetic pixel bytes",
        )
        check = run(validate, output, "--format", "json")
        require(check.returncode == 0, "Packaged validator rejected anonymized fixture")
        require(
            json.loads(check.stdout).get("conformant") is True,
            "Validation report is not conformant",
        )

    def determinism_and_linkage() -> None:
        key, source, output = prepare(scratch, "linkage-a")
        _, next_source, next_output = prepare(scratch, "linkage-b", INSTANCES[1])
        repeat = output.with_name("repeat.dcm")
        for fixture_input, destination in (
            (source, output),
            (source, repeat),
            (next_source, next_output),
        ):
            require(
                run(anonymize, fixture_input, destination, "--key-file", key).returncode
                == 0,
                "Packaged anonymizer failed on linkage fixture",
            )
        baseline = output.read_bytes()
        require(
            baseline == repeat.read_bytes(),
            "Same input and key produced different bytes",
        )
        first = fields(baseline)
        second = fields(next_output.read_bytes())
        for tag in ((0x0010, 0x0020), (0x0020, 0x000D), (0x0020, 0x000E)):
            require(
                bool(first.get(tag)) and first[tag] == second.get(tag),
                "Patient or study linkage was not preserved",
            )
        instance_tag = (0x0008, 0x0018)
        require(
            bool(first.get(instance_tag))
            and bool(second.get(instance_tag))
            and first[instance_tag] != second[instance_tag],
            "Distinct instances did not retain distinct replacement UIDs",
        )

    def rejects_invalid_or_unanonymized() -> None:
        key, source, output = prepare(scratch, "negative")
        check = run(validate, source, "--format", "json")
        require(
            check.returncode == 1,
            "Validator did not reject valid but unanonymized DICOM",
        )
        require(
            json.loads(check.stdout).get("conformant") is False,
            "Unanonymized fixture was marked conformant",
        )
        malformed = source.with_name("malformed.dcm")
        malformed.write_bytes(b"not a DICOM Part 10 file")
        rejected = run(anonymize, malformed, output, "--key-file", key)
        require(
            rejected.returncode == 2 and not rejected.stdout,
            "Malformed input did not fail closed",
        )
        require(not output.exists(), "Malformed input left an output file")
        malformed_check = run(validate, malformed, "--format", "json")
        require(
            malformed_check.returncode == 2, "Validator did not reject malformed input"
        )

    return {
        "dicom_metadata_and_pixel_preservation": metadata_and_pixels,
        "dicom_determinism_and_study_linkage": determinism_and_linkage,
        "dicom_rejects_invalid_or_unanonymized": rejects_invalid_or_unanonymized,
    }
