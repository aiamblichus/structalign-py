from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .json_extractor import (
    ExtractionOptions,
    ExtractionResult,
    extract_all_candidates,
    extract_json,
    filter_chain_of_thought,
    has_chain_of_thought,
)
from .schema_renderer import SchemaRenderOptions, create_prompt_with_schema
from .type_coercer import CoercionOptions, CoercionResult, coerce_value, validate_value


@dataclass(slots=True)
class ParseOptions:
    # Extraction options
    allow_markdown_json: bool = True
    allow_fixes: bool = True
    allow_as_string: bool = True
    find_all_json_objects: bool = True
    normalize_unicode_quotes: bool = True
    max_depth: int = 100

    # Coercion options
    allow_partials: bool = False
    use_defaults: bool = True
    strict: bool = False
    track_coercions: bool = False

    # Parse options
    filter_chain_of_thought: bool = True
    return_all_candidates: bool = False


@dataclass(slots=True)
class ParseResult:
    success: bool
    value: Any
    errors: list[dict[str, str]] = field(default_factory=list)
    is_partial: bool = False
    meta: dict[str, Any] = field(default_factory=dict)


def _opts(options: ParseOptions | dict[str, Any] | None) -> ParseOptions:
    if options is None:
        return ParseOptions()
    if isinstance(options, ParseOptions):
        return options
    return ParseOptions(**options)


def _extraction_options(options: ParseOptions) -> ExtractionOptions:
    return ExtractionOptions(
        allow_markdown_json=options.allow_markdown_json,
        allow_fixes=options.allow_fixes,
        allow_as_string=options.allow_as_string,
        find_all_json_objects=options.find_all_json_objects,
        normalize_unicode_quotes=options.normalize_unicode_quotes,
        max_depth=options.max_depth,
    )


def _coercion_options(options: ParseOptions) -> CoercionOptions:
    return CoercionOptions(
        allow_partials=options.allow_partials,
        use_defaults=options.use_defaults,
        strict=options.strict,
        max_depth=options.max_depth,
        track_coercions=options.track_coercions,
    )


def _parse_response_internal(response: str, schema: Any, options: ParseOptions, *, is_done: bool) -> ParseResult:
    text = response
    chain_of_thought_filtered = False

    if options.filter_chain_of_thought and has_chain_of_thought(response):
        filtered = filter_chain_of_thought(response)
        chain_of_thought_filtered = filtered != response
        text = filtered

    try:
        extraction: ExtractionResult = extract_json(text, _extraction_options(options), is_done=is_done, depth=0)
    except Exception as exc:  # noqa: BLE001
        return ParseResult(
            success=False,
            value=None,
            errors=[{"path": "", "message": f"JSON extraction failed: {exc}"}],
            is_partial=not is_done,
            meta={"raw": response, "chainOfThoughtFiltered": chain_of_thought_filtered},
        )

    coercion: CoercionResult = coerce_value(extraction.value, schema, _coercion_options(options))

    return ParseResult(
        success=coercion.success,
        value=coercion.value,
        errors=[{"path": err.path, "message": err.message} for err in coercion.errors],
        is_partial=extraction.is_partial or coercion.is_partial,
        meta={
            "raw": response,
            "fromMarkdown": extraction.from_markdown,
            "chainOfThoughtFiltered": chain_of_thought_filtered,
            "fixes": extraction.fixes,
            "coercions": coercion.coercions,
        },
    )


def parse_response(response: str, schema: Any, options: ParseOptions | dict[str, Any] | None = None) -> ParseResult:
    """Main SAP entrypoint for parsing a complete LLM response."""
    opts = _opts(options)
    return _parse_response_internal(response, schema, opts, is_done=True)


def parse_partial_response(response: str, schema: Any, options: ParseOptions | dict[str, Any] | None = None) -> ParseResult:
    """Parse partial/streaming response chunks with allow_partials enabled."""
    opts = _opts(options)
    opts.allow_partials = True
    opts.allow_as_string = True
    return _parse_response_internal(response, schema, opts, is_done=False)


def parse_all_candidates(response: str, schema: Any, options: ParseOptions | dict[str, Any] | None = None) -> list[ParseResult]:
    """Parse all JSON-ish candidates found in a response."""
    opts = _opts(options)
    candidates = extract_all_candidates(response)

    results: list[ParseResult] = []
    for candidate in candidates:
        try:
            results.append(parse_response(candidate, schema, opts))
        except Exception:  # noqa: BLE001
            continue

    return results


def parse_best_candidate(response: str, schema: Any, options: ParseOptions | dict[str, Any] | None = None) -> ParseResult | None:
    """Return candidate parse with fewest validation errors."""
    candidates = parse_all_candidates(response, schema, options)
    if not candidates:
        return None

    candidates.sort(key=lambda item: len(item.errors))
    return candidates[0]


def is_valid_response(response: str, schema: Any) -> bool:
    """Quick validity check."""
    try:
        return parse_response(response, schema).success
    except Exception:  # noqa: BLE001
        return False


def debug_parse(response: str, schema: Any) -> dict[str, Any]:
    """Return internal parser diagnostics."""
    filtered_text = filter_chain_of_thought(response) if has_chain_of_thought(response) else response

    extracted_value: Any = None
    extraction_errors: list[str] = []

    try:
        extraction = extract_json(filtered_text)
        extracted_value = extraction.value
    except Exception as exc:  # noqa: BLE001
        extraction_errors.append(str(exc))

    coercion = coerce_value(extracted_value if extracted_value is not None else filtered_text, schema, {"track_coercions": True})

    return {
        "filtered_text": filtered_text,
        "extracted_value": extracted_value,
        "extraction_errors": extraction_errors,
        "coercion_result": coercion,
    }


__all__ = [
    "ParseOptions",
    "ParseResult",
    "create_prompt_with_schema",
    "parse_response",
    "parse_partial_response",
    "parse_all_candidates",
    "parse_best_candidate",
    "is_valid_response",
    "debug_parse",
    "validate_value",
]
