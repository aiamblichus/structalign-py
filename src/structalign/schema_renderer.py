from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .schema_utils import Schema, build_schema_target, resolve_ref


@dataclass(slots=True)
class SchemaRenderOptions:
    """Options for schema rendering in prompt instructions."""

    include_descriptions: bool = True
    indent: int = 2
    max_depth: int = 50
    allow_partials: bool = False


def _opts(options: SchemaRenderOptions | dict[str, Any] | None) -> SchemaRenderOptions:
    if options is None:
        return SchemaRenderOptions()
    if isinstance(options, SchemaRenderOptions):
        return options
    return SchemaRenderOptions(**options)


def render_schema(schema: Any, options: SchemaRenderOptions | dict[str, Any] | None = None) -> str:
    """Render a schema as natural-language JSON output instructions."""
    opts = _opts(options)
    target = build_schema_target(schema)
    root_schema = target.json_schema

    rendered = _render_schema_internal(root_schema, root_schema, opts, depth=0, visited=set())
    return _format_output(rendered, opts)


def _render_schema_internal(
    schema: Schema,
    root_schema: Schema,
    options: SchemaRenderOptions,
    depth: int,
    visited: set[int],
) -> str:
    if depth > options.max_depth:
        return "<recursive>"

    marker = id(schema)
    if marker in visited:
        return "<recursive>"

    visited.add(marker)
    try:
        if "$ref" in schema:
            resolved = resolve_ref(schema, root_schema)
            if resolved is schema:
                return f"<reference to: {schema['$ref']}>"
            return _render_schema_internal(resolved, root_schema, options, depth + 1, visited)

        if "const" in schema:
            value = schema["const"]
            return f'"{value}"' if isinstance(value, str) else str(value)

        if "enum" in schema and isinstance(schema["enum"], list):
            return " | ".join(f'"{v}"' if isinstance(v, str) else str(v) for v in schema["enum"])

        if "anyOf" in schema and isinstance(schema["anyOf"], list):
            return _render_union(schema["anyOf"], root_schema, options, depth, visited)

        if "oneOf" in schema and isinstance(schema["oneOf"], list):
            return _render_union(schema["oneOf"], root_schema, options, depth, visited)

        if "allOf" in schema and isinstance(schema["allOf"], list):
            return _render_intersect(schema["allOf"], root_schema, options, depth, visited)

        type_value = schema.get("type")

        if isinstance(type_value, list):
            variants = [t for t in type_value if isinstance(t, str) and t != "null"]
            if len(variants) == 1:
                type_value = variants[0]
            elif len(variants) > 1:
                rendered = [
                    _render_schema_internal({**schema, "type": variant}, root_schema, options, depth + 1, visited)
                    for variant in variants
                ]
                return " | ".join(rendered)

        if type_value == "object" or "properties" in schema:
            return _render_object(schema, root_schema, options, depth, visited)

        if type_value == "array":
            return _render_array(schema, root_schema, options, depth, visited)

        if type_value == "string":
            return _render_string(schema)

        if type_value == "number":
            return _render_number(schema, is_integer=False)

        if type_value == "integer":
            return _render_number(schema, is_integer=True)

        if type_value == "boolean":
            return "boolean"

        if type_value == "null":
            return "null"

        # Fallback for pydantic-generated refs where type is omitted
        if "$defs" in schema:
            return "<schema>"

        return "any"
    finally:
        visited.discard(marker)


def _render_object(
    schema: Schema,
    root_schema: Schema,
    options: SchemaRenderOptions,
    depth: int,
    visited: set[int],
) -> str:
    properties = schema.get("properties")
    if not isinstance(properties, dict) or not properties:
        return "{}"

    required = schema.get("required")
    required_set = set(required) if isinstance(required, list) else set()

    indent = " " * (options.indent * (depth + 1))
    close_indent = " " * (options.indent * depth)

    lines: list[str] = []
    for key, prop_schema in properties.items():
        if not isinstance(prop_schema, dict):
            continue

        rendered = _render_schema_internal(prop_schema, root_schema, options, depth + 1, visited)
        is_optional = key not in required_set or _is_optional_schema(prop_schema)

        line = f'{indent}"{key}": {rendered}'
        if is_optional:
            line += " (optional)"

        if options.include_descriptions:
            description = prop_schema.get("description")
            if isinstance(description, str) and description.strip():
                line += f"  // {description}"

        lines.append(line)

    return "{\n" + ",\n".join(lines) + f"\n{close_indent}" + "}"


def _render_array(
    schema: Schema,
    root_schema: Schema,
    options: SchemaRenderOptions,
    depth: int,
    visited: set[int],
) -> str:
    items = schema.get("items")
    if isinstance(items, dict):
        return f"{_render_schema_internal(items, root_schema, options, depth + 1, visited)}[]"
    return "any[]"


def _render_union(
    variants: list[Any],
    root_schema: Schema,
    options: SchemaRenderOptions,
    depth: int,
    visited: set[int],
) -> str:
    rendered: list[str] = []
    for variant in variants:
        if isinstance(variant, dict):
            rendered.append(_render_schema_internal(variant, root_schema, options, depth + 1, visited))

    if not rendered:
        return "any"

    if len(rendered) == 1:
        return rendered[0]

    if all("\n" not in item for item in rendered):
        return " | ".join(rendered)

    indent = " " * (options.indent * (depth + 1))
    return "one of:\n" + "\n".join(f"{indent}{idx + 1}. {item}" for idx, item in enumerate(rendered))


def _render_intersect(
    variants: list[Any],
    root_schema: Schema,
    options: SchemaRenderOptions,
    depth: int,
    visited: set[int],
) -> str:
    merged_props: dict[str, Any] = {}
    required: set[str] = set()

    for variant in variants:
        if not isinstance(variant, dict):
            continue

        resolved = resolve_ref(variant, root_schema) if "$ref" in variant else variant
        if resolved.get("type") == "object" or "properties" in resolved:
            props = resolved.get("properties")
            if isinstance(props, dict):
                merged_props.update(props)
            req = resolved.get("required")
            if isinstance(req, list):
                required.update(str(item) for item in req)

    if not merged_props:
        return "{}"

    merged_schema: Schema = {"type": "object", "properties": merged_props, "required": sorted(required)}
    return _render_object(merged_schema, root_schema, options, depth, visited)


def _render_string(schema: Schema) -> str:
    constraints: list[str] = []

    if isinstance(schema.get("minLength"), int):
        constraints.append(f"min {schema['minLength']} chars")
    if isinstance(schema.get("maxLength"), int):
        constraints.append(f"max {schema['maxLength']} chars")
    if isinstance(schema.get("pattern"), str):
        constraints.append(f"matches /{schema['pattern']}/")
    if isinstance(schema.get("format"), str):
        constraints.append(f"format: {schema['format']}")

    if constraints:
        return f"string ({', '.join(constraints)})"
    return "string"


def _render_number(schema: Schema, *, is_integer: bool) -> str:
    type_name = "integer" if is_integer else "number"
    constraints: list[str] = []

    if isinstance(schema.get("minimum"), (int, float)):
        constraints.append(f">= {schema['minimum']}")
    if isinstance(schema.get("maximum"), (int, float)):
        constraints.append(f"<= {schema['maximum']}")
    if isinstance(schema.get("exclusiveMinimum"), (int, float)):
        constraints.append(f"> {schema['exclusiveMinimum']}")
    if isinstance(schema.get("exclusiveMaximum"), (int, float)):
        constraints.append(f"< {schema['exclusiveMaximum']}")
    if isinstance(schema.get("multipleOf"), (int, float)):
        constraints.append(f"multiple of {schema['multipleOf']}")

    if constraints:
        return f"{type_name} ({', '.join(constraints)})"
    return type_name


def _is_optional_schema(schema: Schema) -> bool:
    if schema.get("default") is not None:
        return True

    type_value = schema.get("type")
    if isinstance(type_value, list) and "null" in type_value:
        return True

    for key in ("anyOf", "oneOf"):
        variants = schema.get(key)
        if isinstance(variants, list):
            for variant in variants:
                if isinstance(variant, dict):
                    variant_type = variant.get("type")
                    if variant_type == "null":
                        return True
                    if isinstance(variant_type, list) and "null" in variant_type:
                        return True

    return False


def _format_output(rendered: str, options: SchemaRenderOptions) -> str:
    lines = [
        "Respond with a JSON object in the following format:",
        "",
        "```json",
        rendered,
        "```",
    ]

    if options.allow_partials:
        lines.extend(["", "Note: If streaming, partial JSON is acceptable."])

    return "\n".join(lines)


def create_prompt_with_schema(
    base_prompt: str,
    schema: Any,
    options: SchemaRenderOptions | dict[str, Any] | None = None,
) -> str:
    """Append rendered schema instructions to a base prompt."""
    schema_instructions = render_schema(schema, options)
    return f"{base_prompt.strip()}\n\n{schema_instructions}"


def create_json_schema_prompt(base_prompt: str, schema: Any, include_examples: bool = False) -> str:
    """Append raw JSON schema to prompt (compact alternative renderer)."""
    target = build_schema_target(schema)

    import json

    json_schema = json.dumps(target.json_schema, indent=2)
    prompt = f"{base_prompt.strip()}\n\nRespond with a JSON object matching this schema:\n\n"
    prompt += "```json\n"
    prompt += json_schema
    prompt += "\n```"

    if include_examples:
        prompt += "\n\nDo not include extra keys beyond the schema unless explicitly requested."

    return prompt
