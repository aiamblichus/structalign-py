from __future__ import annotations

import inspect
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, TypeAdapter

Schema = dict[str, Any]


class SchemaError(ValueError):
    """Raised when a schema cannot be normalized or resolved."""


@dataclass(slots=True)
class SchemaTarget:
    """Normalized schema target used throughout the library."""

    adapter: TypeAdapter[Any] | None
    json_schema: Schema
    model_cls: type[BaseModel] | None = None


def build_schema_target(schema: Any) -> SchemaTarget:
    """Build a normalized schema target from several supported schema inputs.

    Supported inputs:
    - pydantic BaseModel class
    - pydantic BaseModel instance
    - pydantic TypeAdapter
    - python/typing types usable by TypeAdapter (e.g. str, list[int], Union[...])
    - raw JSON Schema dict
    """
    if isinstance(schema, dict):
        return SchemaTarget(adapter=None, json_schema=schema, model_cls=None)

    if isinstance(schema, TypeAdapter):
        return SchemaTarget(adapter=schema, json_schema=schema.json_schema(), model_cls=None)

    if inspect.isclass(schema) and issubclass(schema, BaseModel):
        model_cls = schema
        adapter = TypeAdapter(model_cls)
        return SchemaTarget(adapter=adapter, json_schema=model_cls.model_json_schema(), model_cls=model_cls)

    if isinstance(schema, BaseModel):
        model_cls = type(schema)
        adapter = TypeAdapter(model_cls)
        return SchemaTarget(adapter=adapter, json_schema=model_cls.model_json_schema(), model_cls=model_cls)

    try:
        adapter = TypeAdapter(schema)
    except Exception as exc:  # noqa: BLE001
        raise SchemaError(
            "Unsupported schema type. Use a BaseModel, TypeAdapter, typing type, or JSON schema dict."
        ) from exc

    return SchemaTarget(adapter=adapter, json_schema=adapter.json_schema(), model_cls=None)


def normalize_schema(schema: Any) -> Schema:
    """Normalize schema input into a JSON-Schema-like dict."""
    return build_schema_target(schema).json_schema


def resolve_ref(schema: Schema, root_schema: Schema) -> Schema:
    """Resolve local JSON pointer references (e.g. #/$defs/Model)."""
    ref = schema.get("$ref")
    if not ref or not isinstance(ref, str):
        return schema

    if not ref.startswith("#/"):
        # External refs are intentionally not resolved in this lightweight port.
        return schema

    parts = ref[2:].split("/")
    node: Any = root_schema

    try:
        for raw_part in parts:
            part = raw_part.replace("~1", "/").replace("~0", "~")
            if isinstance(node, list):
                node = node[int(part)]
            else:
                node = node[part]
    except Exception as exc:  # noqa: BLE001
        raise SchemaError(f"Failed to resolve schema reference: {ref}") from exc

    if not isinstance(node, dict):
        raise SchemaError(f"Resolved schema reference is not an object: {ref}")

    return node


def schema_type(schema: Schema) -> str | None:
    """Return the primary schema type if present."""
    type_value = schema.get("type")

    if isinstance(type_value, str):
        return type_value

    if isinstance(type_value, list):
        for item in type_value:
            if isinstance(item, str) and item != "null":
                return item

    return None
