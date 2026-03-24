from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class ExtractionOptions:
    """Options for JSON extraction from LLM responses."""

    allow_markdown_json: bool = True
    allow_fixes: bool = True
    allow_as_string: bool = True
    find_all_json_objects: bool = True
    normalize_unicode_quotes: bool = True
    max_depth: int = 100


@dataclass(slots=True)
class ExtractionResult:
    """Result of extraction."""

    value: Any
    raw: str
    from_markdown: bool = False
    fixes: list[str] = field(default_factory=list)
    is_partial: bool = False


def _opts(options: ExtractionOptions | dict[str, Any] | None) -> ExtractionOptions:
    if options is None:
        return ExtractionOptions()
    if isinstance(options, ExtractionOptions):
        return options
    return ExtractionOptions(**options)


def extract_json(
    text: str,
    options: ExtractionOptions | dict[str, Any] | None = None,
    is_done: bool = True,
    depth: int = 0,
) -> ExtractionResult:
    """Extract JSON-ish content from a response string."""
    opts = _opts(options)

    if depth > opts.max_depth:
        raise ValueError("Depth limit reached. Likely a circular parsing loop.")

    direct = _try_extract_core(text, opts, is_done, depth)
    if direct is not None:
        return direct

    if opts.normalize_unicode_quotes:
        normalized = _normalize_unicode_quotes(text)
        if normalized != text:
            fallback_opts = ExtractionOptions(
                allow_markdown_json=opts.allow_markdown_json,
                allow_fixes=opts.allow_fixes,
                allow_as_string=False,
                find_all_json_objects=opts.find_all_json_objects,
                normalize_unicode_quotes=False,
                max_depth=opts.max_depth,
            )
            normalized_result = _try_extract_core(normalized, fallback_opts, is_done, depth)
            if normalized_result is not None:
                fixes = list({*normalized_result.fixes, "normalized_unicode_quotes"})
                return ExtractionResult(
                    value=normalized_result.value,
                    raw=text,
                    from_markdown=normalized_result.from_markdown,
                    fixes=fixes,
                    is_partial=normalized_result.is_partial,
                )

    if opts.allow_as_string:
        return ExtractionResult(value=text, raw=text, is_partial=not is_done)

    raise ValueError("Failed to extract JSON from response")


def _try_extract_core(text: str, opts: ExtractionOptions, is_done: bool, depth: int) -> ExtractionResult | None:
    direct = _try_parse_direct(text, is_done)
    if direct is not None:
        return direct

    if opts.allow_markdown_json:
        markdown_result = _try_extract_from_markdown(text, opts, is_done, depth + 1)
        if markdown_result is not None:
            return markdown_result

    if opts.find_all_json_objects:
        multi = _try_extract_multiple_json(text, is_done)
        if multi is not None:
            return multi

    if opts.allow_fixes:
        fixed = _try_fix_json(text, is_done)
        if fixed is not None:
            return fixed

    return None


def _normalize_unicode_quotes(text: str) -> str:
    return text.replace("\u201C", '"').replace("\u201D", '"').replace("\u2018", "'").replace("\u2019", "'")


def _looks_like_json(text: str) -> bool:
    trimmed = text.strip()
    if not trimmed:
        return False

    first = trimmed[0]
    last = trimmed[-1]

    if (first == "{" and last == "}") or (first == "[" and last == "]"):
        return True

    if first == '"' and last == '"':
        return True

    if re.match(r"^-?\d", trimmed):
        return True

    return trimmed in {"true", "false", "null"}


def _try_parse_direct(text: str, is_done: bool) -> ExtractionResult | None:
    trimmed = text.strip()
    if not _looks_like_json(trimmed):
        return None

    try:
        parsed = json.loads(trimmed)
    except Exception:  # noqa: BLE001
        return None

    return ExtractionResult(value=parsed, raw=text, is_partial=not is_done)


def _try_extract_from_markdown(text: str, opts: ExtractionOptions, is_done: bool, depth: int) -> ExtractionResult | None:
    code_block_regex = re.compile(r"```(\w*)\s*\n?([\s\S]*?)```", re.IGNORECASE)
    matches = [(m.group(1).strip().lower(), m.group(2).strip()) for m in code_block_regex.finditer(text)]

    if not matches:
        return None

    json_blocks = [
        (lang, content)
        for lang, content in matches
        if lang in {"json", "", "javascript", "js"} or _looks_like_json(content)
    ]

    if not json_blocks:
        return None

    if len(json_blocks) == 1:
        _, content = json_blocks[0]
        try:
            parsed = extract_json(content, opts, is_done=is_done, depth=depth)
            return ExtractionResult(
                value=parsed.value,
                raw=text,
                from_markdown=True,
                fixes=parsed.fixes,
                is_partial=parsed.is_partial,
            )
        except Exception:  # noqa: BLE001
            pass

    values: list[Any] = []
    fixes: list[str] = []

    for _, content in json_blocks:
        try:
            values.append(json.loads(content))
            continue
        except Exception:  # noqa: BLE001
            pass

        fixed = _try_fix_json(content, is_done)
        if fixed is not None:
            values.append(fixed.value)
            fixes.extend(fixed.fixes)

    if len(values) == 1:
        return ExtractionResult(value=values[0], raw=text, from_markdown=True, fixes=fixes, is_partial=not is_done)

    if len(values) > 1:
        return ExtractionResult(value=values, raw=text, from_markdown=True, fixes=fixes, is_partial=not is_done)

    return None


def _try_extract_multiple_json(text: str, is_done: bool) -> ExtractionResult | None:
    objects: list[Any] = []
    for match in re.finditer(r"\{[\s\S]*?\}|\[[\s\S]*?\]", text):
        candidate = match.group(0)
        try:
            objects.append(json.loads(candidate))
            continue
        except Exception:  # noqa: BLE001
            pass

        try:
            fixed = _apply_json_fixes(candidate)
            objects.append(json.loads(fixed))
        except Exception:  # noqa: BLE001
            pass

    if not objects:
        return None

    if len(objects) == 1:
        return ExtractionResult(value=objects[0], raw=text, is_partial=not is_done)

    return ExtractionResult(value=objects, raw=text, is_partial=not is_done)


def _try_fix_json(text: str, is_done: bool) -> ExtractionResult | None:
    fixes: list[str] = []

    fixed = _apply_json_fixes(text)
    if fixed != text.strip():
        fixes.append("applied_auto_fixes")

    try:
        parsed = json.loads(fixed)
        return ExtractionResult(value=parsed, raw=text, fixes=fixes, is_partial=not is_done)
    except Exception:  # noqa: BLE001
        pass

    partial = _try_extract_partial_json(text)
    if partial is not None:
        fixes.append("extracted_partial")
        return ExtractionResult(value=partial, raw=text, fixes=fixes, is_partial=True)

    return None


def _apply_json_fixes(text: str) -> str:
    fixed = text.strip()

    # trailing commas
    fixed = re.sub(r",(\s*[}\]])", r"\1", fixed)

    # single-quoted property keys
    fixed = re.sub(r"([{,]\s*)'([^']+)'(\s*:)", r'\1"\2"\3', fixed)

    # unquoted keys
    fixed = re.sub(r"([{,]\s*)([a-zA-Z_$][a-zA-Z0-9_$]*)\s*:", r'\1"\2":', fixed)

    return fixed


def _try_extract_partial_json(text: str) -> Any | None:
    fixed = text.strip()

    open_braces = fixed.count("{")
    close_braces = fixed.count("}")
    open_brackets = fixed.count("[")
    close_brackets = fixed.count("]")

    # Close containers in reverse opening order (arrays before objects)
    fixed += "]" * max(0, open_brackets - close_brackets)
    fixed += "}" * max(0, open_braces - close_braces)

    try:
        return json.loads(fixed)
    except Exception:  # noqa: BLE001
        return None


def filter_chain_of_thought(text: str) -> str:
    """Remove obvious reasoning prefixes and return likely JSON segment."""
    patterns = [
        r"here is the json[\s\S]*?:\s*",
        r"output json[\s\S]*?:\s*",
        r"therefore the output json is[\s\S]*?:\s*",
        r"final answer[\s\S]*?:\s*",
        r"answer:[\s\S]*?\n\s*",
        r"```json\s*",
        r"\{[\s\S]*",
    ]

    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            return text[match.start() :].strip()

    return text


def extract_all_candidates(text: str) -> list[str]:
    """Extract all candidate JSON-looking substrings."""
    candidates: list[str] = []

    for match in re.finditer(r"\{[\s\S]*?\}|\[[\s\S]*?\]|\"[^\"]*\"|-?\d+(?:\.\d+)?|true|false|null", text):
        candidates.append(match.group(0))

    for match in re.finditer(r"```(?:json)?\s*\n?([\s\S]*?)```", text, flags=re.IGNORECASE):
        candidates.append(match.group(1).strip())

    # preserve order, remove duplicates
    return list(dict.fromkeys(candidates))


def has_chain_of_thought(text: str) -> bool:
    patterns = [
        r"let me think",
        r"step by step",
        r"first,? ",
        r"reasoning:",
        r"thinking:",
        r"analysis:",
        r"therefore,? ",
        r"in conclusion",
    ]

    lower = text.lower()
    return any(re.search(pattern, lower) is not None for pattern in patterns)
