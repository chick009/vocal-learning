from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from vocal_practice.filenames import parse_filename
from vocal_practice.paths import CURVES_SCHEMA_PATH, SONG_SCHEMA_PATH, TAXONOMY_PATH
from vocal_practice.taxonomy import tag_ids


class ContractError(ValueError):
    """Song JSON failed the UI-Ready contract or extra Phase 1 invariants."""


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def song_schema() -> dict[str, Any]:
    return load_json(SONG_SCHEMA_PATH)


def curves_schema() -> dict[str, Any]:
    return load_json(CURVES_SCHEMA_PATH)


def _validator(schema: dict[str, Any]) -> Draft202012Validator:
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def validate_song_document(document: dict[str, Any]) -> list[str]:
    errors = [
        f"{'.'.join(str(part) for part in err.path) or '<root>'}: {err.message}"
        for err in sorted(_validator(song_schema()).iter_errors(document), key=lambda e: list(e.path))
    ]
    errors.extend(_cross_check(document))
    return errors


def validate_song_file(path: Path) -> tuple[dict[str, Any], list[str]]:
    document = load_json(path)
    if not isinstance(document, dict):
        raise ContractError(f"{path} is not a JSON object")
    return document, validate_song_document(document)


def validate_curves_document(document: dict[str, Any]) -> list[str]:
    errors = [
        f"{'.'.join(str(part) for part in err.path) or '<root>'}: {err.message}"
        for err in sorted(_validator(curves_schema()).iter_errors(document), key=lambda e: list(e.path))
    ]
    lengths = [
        len(document.get(key, []))
        for key in ("times_sec", "f0_hz", "cents_error", "voiced", "rms_db")
        if key in document
    ]
    if lengths and len(set(lengths)) != 1:
        errors.append("curve arrays times_sec/f0_hz/cents_error/voiced/rms_db must be the same length")
    return errors


def assert_schema_matches_taxonomy() -> None:
    schema_tags = set(song_schema()["$defs"]["weakness_tag"]["enum"])
    taxonomy = set(tag_ids())
    if schema_tags != taxonomy:
        raise ContractError(
            "Schema weakness_tag enum does not match taxonomy/weakness_tags.json: "
            f"only_in_schema={sorted(schema_tags - taxonomy)} "
            f"only_in_taxonomy={sorted(taxonomy - schema_tags)}"
        )
    if not TAXONOMY_PATH.is_file():
        raise ContractError(f"Missing taxonomy file {TAXONOMY_PATH}")


def _cross_check(document: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    song = document.get("song") or {}
    song_id = song.get("id")
    for section_index, section in enumerate(document.get("sections") or []):
        section_id = section.get("id", "")
        section_slug = section_id.removeprefix("sec_") if isinstance(section_id, str) else ""
        prefix = f"sections[{section_index}]"
        for take_index, take in enumerate(section.get("takes") or []):
            take_prefix = f"{prefix}.takes[{take_index}]"
            audio_file = take.get("audio_file")
            if not isinstance(audio_file, str):
                continue
            try:
                parsed = parse_filename(audio_file)
            except ValueError as exc:
                errors.append(f"{take_prefix}.audio_file: {exc}")
                continue
            if song_id and parsed.song_id != song_id:
                errors.append(
                    f"{take_prefix}.audio_file song_id {parsed.song_id!r} != song.id {song_id!r}"
                )
            if section_slug and parsed.section != section_slug:
                errors.append(
                    f"{take_prefix}.audio_file section {parsed.section!r} != {section_slug!r}"
                )
            if take.get("id") and parsed.take_id != take["id"]:
                errors.append(
                    f"{take_prefix}.audio_file take_id {parsed.take_id!r} != take.id {take['id']!r}"
                )
            if take.get("date") and parsed.iso_date != take["date"]:
                errors.append(
                    f"{take_prefix}.audio_file date {parsed.iso_date} != take.date {take['date']}"
                )
            metrics = take.get("acoustic_metrics") or {}
            for field, value in metrics.items():
                if field in {"unavailable_reasons", "pitch_tracker", "stem_separation", "curve_data_uri"}:
                    continue
                if value is None:
                    reasons = metrics.get("unavailable_reasons") or {}
                    if field not in reasons and "all" not in reasons:
                        errors.append(
                            f"{take_prefix}.acoustic_metrics.{field} is null without unavailable_reasons"
                        )
    return errors
