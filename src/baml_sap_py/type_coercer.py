from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, TypeAdapter, ValidationError
from pydantic.fields import PydanticUndefined

from .schema_utils import Schema, build_schema_target, resolve_ref


@dataclass(slots=True)
class CoercionOptions:
    """Options for value coercion/validation."""

    allow_partials: bool = False
    use_defaults: bool = True
    strict: bool = False
    max_depth: int = 50
    track_coercions: bool = False


@dataclass(slots=True)
class CoercionError:
    path: str
    message: str
    expected: str | None = None
    received: str | None = None


@dataclass(slots=True)
class CoercionResult:
    value: Any
    success: bool
    errors: list[CoercionError] = field(default_factory=list)
    coercions: list[str] | None = None
    is_partial: bool = False


@dataclass(slots=True)
class _JsonCoercionContext:
    options: CoercionOptions
    errors: list[CoercionError] = field(default_factory=list)
    coercions: list[str] = field(default_factory=list)
    is_partial: bool = False

    def add_error(self, path: str, message: str, expected: str | None = None, received: str | None = None) -> None:
        self.errors.append(CoercionError(path=path, message=message, expected=expected, received=received))

    def add_coercion(self, message: str) -> None:
        if self.options.track_coercions:
            self.coercions.append(message)


def _opts(options: CoercionOptions | dict[str, Any] | None) -> CoercionOptions:
    if options is None:
        return CoercionOptions()
    if isinstance(options, CoercionOptions):
        return options
    return CoercionOptions(**options)


def coerce_value(
    value: Any,
    schema: Any,
    options: CoercionOptions | dict[str, Any] | None = None,
    path: str = "",
) -> CoercionResult:
    """Validate/coerce an extracted value against a schema target."""
    opts = _opts(options)
    target = build_schema_target(schema)

    if target.adapter is not None:
        return _coerce_with_pydantic(value, target.adapter, target.model_cls, target.json_schema, opts, path)

    context = _JsonCoercionContext(options=opts)
    coerced = _coerce_json_schema(value, target.json_schema, target.json_schema, context, path=path, depth=0)

    return CoercionResult(
        value=coerced,
        success=len(context.errors) == 0,
        errors=context.errors,
        coercions=context.coercions if opts.track_coercions else None,
        is_partial=context.is_partial,
    )


def _coerce_with_pydantic(
    value: Any,
    adapter: TypeAdapter[Any],
    model_cls: type[BaseModel] | None,
    json_schema: Schema,
    options: CoercionOptions,
    path: str,
) -> CoercionResult:
    try:
        validated = adapter.validate_python(value, strict=options.strict)
        coercions: list[str] | None = None
        if options.track_coercions:
            applied = []
            if _value_changed(value, validated):
                applied.append(f"pydantic_coercion_applied at {path or '$'}")
            coercions = applied

        return CoercionResult(value=validated, success=True, coercions=coercions, is_partial=False)
    except ValidationError as exc:
        # fallback coercions for primitive top-level schemas to better match TS behavior
        if not options.strict:
            fallback = _try_pydantic_primitive_fallback(value, adapter, json_schema, path, options)
            if fallback is not None:
                return fallback

        if options.allow_partials and model_cls is not None and isinstance(value, dict):
            return _coerce_partial_model(value, model_cls, options, path)

        errors = _validation_errors_to_coercion(exc)
        return CoercionResult(value=value, success=False, errors=errors, coercions=[] if options.track_coercions else None)


def _coerce_partial_model(
    value: dict[str, Any],
    model_cls: type[BaseModel],
    options: CoercionOptions,
    path: str,
) -> CoercionResult:
    result_data: dict[str, Any] = {}
    errors: list[CoercionError] = []
    coercions: list[str] = []
    is_partial = False

    for field_name, field in model_cls.model_fields.items():
        field_path = f"{path}.{field_name}" if path else field_name

        if field_name in value:
            raw = value[field_name]
            annotation = field.annotation if field.annotation is not None else Any
            adapter = TypeAdapter(annotation)

            try:
                validated = adapter.validate_python(raw, strict=options.strict)
                result_data[field_name] = validated
                if options.track_coercions and _value_changed(raw, validated):
                    coercions.append(f"pydantic_partial_coercion_applied at {field_path}")
            except ValidationError as exc:
                for err in _validation_errors_to_coercion(exc):
                    errors.append(
                        CoercionError(
                            path=f"{field_path}{('.' + err.path) if err.path else ''}",
                            message=err.message,
                            expected=err.expected,
                            received=err.received,
                        )
                    )
        else:
            if options.use_defaults:
                if field.default is not PydanticUndefined:
                    result_data[field_name] = field.default
                    if options.track_coercions:
                        coercions.append(f"used default for {field_path}")
                    continue
                if field.default_factory is not None:
                    result_data[field_name] = field.default_factory()
                    if options.track_coercions:
                        coercions.append(f"used default_factory for {field_path}")
                    continue

            if field.is_required():
                is_partial = True

    # preserve extras in partial mode
    for key, raw in value.items():
        if key not in result_data and key not in model_cls.model_fields:
            result_data[key] = raw

    partial_model = model_cls.model_construct(**result_data)

    return CoercionResult(
        value=partial_model,
        success=len(errors) == 0,
        errors=errors,
        coercions=coercions if options.track_coercions else None,
        is_partial=is_partial or len(errors) > 0,
    )


def _validation_errors_to_coercion(exc: ValidationError) -> list[CoercionError]:
    errors: list[CoercionError] = []

    for err in exc.errors():
        loc = err.get("loc", ())
        if isinstance(loc, (list, tuple)):
            path = ".".join(str(part) for part in loc)
        else:
            path = str(loc)

        errors.append(
            CoercionError(
                path=path,
                message=str(err.get("msg", "Validation error")),
                expected=err.get("type"),
                received=_safe_str(err.get("input")),
            )
        )

    return errors


def _try_pydantic_primitive_fallback(
    value: Any,
    adapter: TypeAdapter[Any],
    json_schema: Schema,
    path: str,
    options: CoercionOptions,
) -> CoercionResult | None:
    schema_type = json_schema.get("type")

    candidates: list[tuple[Any, str]] = []

    if schema_type == "string" and not isinstance(value, str):
        candidates.append((str(value), f"coerced {type(value).__name__} to string at {path or '$'}"))

    elif schema_type == "integer":
        if isinstance(value, str):
            try:
                candidates.append((int(value), f"parsed string to integer at {path or '$'}"))
            except Exception:  # noqa: BLE001
                pass
        elif isinstance(value, bool):
            candidates.append((1 if value else 0, f"converted bool to integer at {path or '$'}"))

    elif schema_type == "number":
        if isinstance(value, str):
            try:
                candidates.append((float(value), f"parsed string to number at {path or '$'}"))
            except Exception:  # noqa: BLE001
                pass
        elif isinstance(value, bool):
            candidates.append((1.0 if value else 0.0, f"converted bool to number at {path or '$'}"))

    elif schema_type == "boolean":
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered in {"true", "1", "yes"}:
                candidates.append((True, f"parsed string to boolean at {path or '$'}"))
            elif lowered in {"false", "0", "no", ""}:
                candidates.append((False, f"parsed string to boolean at {path or '$'}"))
        elif isinstance(value, (int, float)):
            candidates.append((value != 0, f"converted number to boolean at {path or '$'}"))

    elif schema_type == "object" and isinstance(value, str):
        try:
            parsed = json.loads(value)
            if isinstance(parsed, dict):
                candidates.append((parsed, f"parsed string to object at {path or '$'}"))
        except Exception:  # noqa: BLE001
            pass

    elif schema_type == "array" and not isinstance(value, list):
        candidates.append(([value], f"wrapped single value in array at {path or '$'}"))

    for candidate, message in candidates:
        try:
            validated = adapter.validate_python(candidate, strict=False)
            return CoercionResult(
                value=validated,
                success=True,
                errors=[],
                coercions=[message] if options.track_coercions else None,
                is_partial=False,
            )
        except ValidationError:
            continue

    return None


def _safe_str(value: Any) -> str:
    try:
        return str(value)
    except Exception:  # noqa: BLE001
        return "<unprintable>"


def _value_changed(before: Any, after: Any) -> bool:
    if isinstance(after, BaseModel):
        after_dump = after.model_dump(mode="python")
        return before != after_dump
    return before != after


def _coerce_json_schema(
    value: Any,
    schema: Schema,
    root_schema: Schema,
    context: _JsonCoercionContext,
    *,
    path: str,
    depth: int,
) -> Any:
    if depth > context.options.max_depth:
        context.add_error(path, "Maximum depth exceeded")
        return value

    if "$ref" in schema:
        resolved = resolve_ref(schema, root_schema)
        if resolved is not schema:
            return _coerce_json_schema(value, resolved, root_schema, context, path=path, depth=depth + 1)

    if "anyOf" in schema and isinstance(schema["anyOf"], list):
        return _coerce_json_union(value, schema["anyOf"], root_schema, context, path=path, depth=depth + 1)

    if "oneOf" in schema and isinstance(schema["oneOf"], list):
        return _coerce_json_union(value, schema["oneOf"], root_schema, context, path=path, depth=depth + 1)

    if "allOf" in schema and isinstance(schema["allOf"], list):
        current = value
        for part in schema["allOf"]:
            if isinstance(part, dict):
                current = _coerce_json_schema(current, part, root_schema, context, path=path, depth=depth + 1)
        return current

    if "const" in schema:
        if value != schema["const"]:
            context.add_error(path, f"Expected literal {schema['const']!r}", expected="const", received=_safe_str(value))
        return schema["const"] if not context.options.strict and str(value) == str(schema["const"]) else value

    if "enum" in schema and isinstance(schema["enum"], list):
        allowed = schema["enum"]
        if value in allowed:
            return value

        if not context.options.strict and isinstance(value, str):
            for item in allowed:
                if isinstance(item, str) and item.lower() == value.lower():
                    context.add_coercion(f"case-insensitive enum match at {path}")
                    return item

        context.add_error(path, f"Expected one of {allowed}", expected="enum", received=_safe_str(value))
        return value

    type_value = schema.get("type")
    if isinstance(type_value, list):
        # nullable support: ["type", "null"]
        if value is None and "null" in type_value:
            return None

        primary = next((t for t in type_value if isinstance(t, str) and t != "null"), None)
        if primary is not None:
            type_value = primary

    if type_value == "object" or "properties" in schema:
        return _coerce_json_object(value, schema, root_schema, context, path=path, depth=depth + 1)

    if type_value == "array":
        return _coerce_json_array(value, schema, root_schema, context, path=path, depth=depth + 1)

    if type_value == "string":
        return _coerce_json_string(value, schema, context, path=path)

    if type_value == "number":
        return _coerce_json_number(value, schema, context, path=path, integer=False)

    if type_value == "integer":
        return _coerce_json_number(value, schema, context, path=path, integer=True)

    if type_value == "boolean":
        return _coerce_json_boolean(value, context, path=path)

    if type_value == "null":
        if value is None:
            return None
        context.add_error(path, "Expected null", expected="null", received=_safe_str(value))
        return None if not context.options.strict else value

    return value


def _coerce_json_union(
    value: Any,
    variants: list[Any],
    root_schema: Schema,
    context: _JsonCoercionContext,
    *,
    path: str,
    depth: int,
) -> Any:
    best_value = value
    best_errors: list[CoercionError] | None = None
    best_coercions: list[str] | None = None
    best_partial = False

    for variant in variants:
        if not isinstance(variant, dict):
            continue

        local_context = _JsonCoercionContext(options=context.options)
        coerced = _coerce_json_schema(value, variant, root_schema, local_context, path=path, depth=depth + 1)

        if not local_context.errors:
            context.coercions.extend(local_context.coercions)
            context.is_partial = context.is_partial or local_context.is_partial
            return coerced

        if best_errors is None or len(local_context.errors) < len(best_errors):
            best_value = coerced
            best_errors = local_context.errors
            best_coercions = local_context.coercions
            best_partial = local_context.is_partial

    if best_errors is not None:
        context.errors.extend(best_errors)
        if best_coercions:
            context.coercions.extend(best_coercions)
        context.is_partial = context.is_partial or best_partial
        return best_value

    context.add_error(path, "No matching union variant")
    return value


def _coerce_json_object(
    value: Any,
    schema: Schema,
    root_schema: Schema,
    context: _JsonCoercionContext,
    *,
    path: str,
    depth: int,
) -> Any:
    if isinstance(value, str) and not context.options.strict:
        try:
            parsed = json.loads(value)
            if isinstance(parsed, dict):
                context.add_coercion(f"parsed string to object at {path or '$'}")
                value = parsed
        except Exception:  # noqa: BLE001
            pass

    if not isinstance(value, dict):
        context.add_error(path, f"Expected object, got {type(value).__name__}", expected="object", received=_safe_str(value))
        return value

    properties = schema.get("properties")
    properties = properties if isinstance(properties, dict) else {}

    required_raw = schema.get("required")
    required = set(required_raw) if isinstance(required_raw, list) else set()

    result: dict[str, Any] = {}

    for key, prop_schema in properties.items():
        if not isinstance(prop_schema, dict):
            continue

        child_path = f"{path}.{key}" if path else key

        if key in value:
            result[key] = _coerce_json_schema(value[key], prop_schema, root_schema, context, path=child_path, depth=depth + 1)
            continue

        if context.options.use_defaults and "default" in prop_schema:
            result[key] = prop_schema["default"]
            context.add_coercion(f"used default for {child_path}")
            continue

        if key in required:
            if context.options.allow_partials:
                context.is_partial = True
            else:
                context.add_error(child_path, f"Missing required field: {key}", received="undefined")

    additional = schema.get("additionalProperties", True)
    for key, raw in value.items():
        if key in properties:
            continue

        child_path = f"{path}.{key}" if path else key

        if additional is True:
            result[key] = raw
        elif additional is False:
            # drop unexpected key
            continue
        elif isinstance(additional, dict):
            result[key] = _coerce_json_schema(raw, additional, root_schema, context, path=child_path, depth=depth + 1)
        else:
            result[key] = raw

    return result


def _coerce_json_array(
    value: Any,
    schema: Schema,
    root_schema: Schema,
    context: _JsonCoercionContext,
    *,
    path: str,
    depth: int,
) -> Any:
    items_schema = schema.get("items") if isinstance(schema.get("items"), dict) else {}

    if not isinstance(value, list):
        if context.options.strict:
            context.add_error(path, f"Expected array, got {type(value).__name__}", expected="array", received=_safe_str(value))
            return value
        context.add_coercion(f"wrapped single value in array at {path or '$'}")
        value = [value]

    result: list[Any] = []
    for idx, item in enumerate(value):
        item_path = f"{path}[{idx}]"
        result.append(_coerce_json_schema(item, items_schema, root_schema, context, path=item_path, depth=depth + 1))

    return result


def _coerce_json_string(value: Any, schema: Schema, context: _JsonCoercionContext, *, path: str) -> Any:
    if isinstance(value, str):
        return _validate_string_constraints(value, schema, context, path)

    if context.options.strict:
        context.add_error(path, f"Expected string, got {type(value).__name__}", expected="string", received=_safe_str(value))
        return value

    context.add_coercion(f"coerced {type(value).__name__} to string at {path or '$'}")
    coerced = value if isinstance(value, str) else json.dumps(value) if isinstance(value, (dict, list)) else str(value)
    return _validate_string_constraints(coerced, schema, context, path)


def _validate_string_constraints(value: str, schema: Schema, context: _JsonCoercionContext, path: str) -> str:
    min_length = schema.get("minLength")
    max_length = schema.get("maxLength")

    if isinstance(min_length, int) and len(value) < min_length:
        context.add_error(path, f"String too short (min {min_length})", expected=f"minLength {min_length}", received=str(len(value)))

    if isinstance(max_length, int) and len(value) > max_length:
        context.add_error(path, f"String too long (max {max_length})", expected=f"maxLength {max_length}", received=str(len(value)))

    return value


def _coerce_json_number(
    value: Any,
    schema: Schema,
    context: _JsonCoercionContext,
    *,
    path: str,
    integer: bool,
) -> Any:
    expected_name = "integer" if integer else "number"
    number: int | float | None = None

    if isinstance(value, bool):
        # bool is int subclass in Python; handle explicitly
        if context.options.strict:
            context.add_error(path, f"Expected {expected_name}, got bool", expected=expected_name, received=_safe_str(value))
            return value
        number = 1 if value else 0
        context.add_coercion(f"converted bool to {expected_name} at {path or '$'}")

    elif isinstance(value, (int, float)):
        number = int(value) if integer else float(value)
        if integer and isinstance(value, float) and not value.is_integer():
            if context.options.strict:
                context.add_error(path, "Expected integer, got non-integer float", expected="integer", received=_safe_str(value))
                return value
            context.add_coercion(f"truncated float to integer at {path or '$'}")

    elif isinstance(value, str) and not context.options.strict:
        try:
            number = int(value) if integer else float(value)
            context.add_coercion(f"parsed string to {expected_name} at {path or '$'}")
        except Exception:  # noqa: BLE001
            number = None

    if number is None:
        context.add_error(path, f"Cannot coerce to {expected_name}", expected=expected_name, received=_safe_str(value))
        return value

    minimum = schema.get("minimum")
    maximum = schema.get("maximum")
    exclusive_minimum = schema.get("exclusiveMinimum")
    exclusive_maximum = schema.get("exclusiveMaximum")
    multiple_of = schema.get("multipleOf")

    if isinstance(minimum, (int, float)) and number < minimum:
        context.add_error(path, f"Number below minimum ({minimum})", expected=f">= {minimum}", received=str(number))

    if isinstance(maximum, (int, float)) and number > maximum:
        context.add_error(path, f"Number above maximum ({maximum})", expected=f"<= {maximum}", received=str(number))

    if isinstance(exclusive_minimum, (int, float)) and number <= exclusive_minimum:
        context.add_error(path, f"Number not above exclusive minimum ({exclusive_minimum})", expected=f"> {exclusive_minimum}", received=str(number))

    if isinstance(exclusive_maximum, (int, float)) and number >= exclusive_maximum:
        context.add_error(path, f"Number not below exclusive maximum ({exclusive_maximum})", expected=f"< {exclusive_maximum}", received=str(number))

    if isinstance(multiple_of, (int, float)) and multiple_of != 0:
        if (number / multiple_of) % 1 != 0:
            context.add_error(path, f"Number not multiple of {multiple_of}", expected=f"multipleOf {multiple_of}", received=str(number))

    return int(number) if integer else float(number)


def _coerce_json_boolean(value: Any, context: _JsonCoercionContext, *, path: str) -> Any:
    if isinstance(value, bool):
        return value

    if context.options.strict:
        context.add_error(path, f"Expected boolean, got {type(value).__name__}", expected="boolean", received=_safe_str(value))
        return value

    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "1", "yes"}:
            context.add_coercion(f"parsed string to boolean at {path or '$'}")
            return True
        if lowered in {"false", "0", "no", ""}:
            context.add_coercion(f"parsed string to boolean at {path or '$'}")
            return False

    if isinstance(value, (int, float)):
        context.add_coercion(f"converted number to boolean at {path or '$'}")
        return value != 0

    context.add_error(path, "Cannot coerce to boolean", expected="boolean", received=_safe_str(value))
    return value


def validate_value(value: Any, schema: Any) -> dict[str, Any]:
    """Validate a value without coercion semantics (strict where possible)."""
    target = build_schema_target(schema)

    if target.adapter is not None:
        try:
            target.adapter.validate_python(value, strict=True)
            return {"valid": True, "errors": []}
        except ValidationError as exc:
            return {"valid": False, "errors": _validation_errors_to_coercion(exc)}

    result = coerce_value(value, schema, CoercionOptions(strict=True, track_coercions=False))
    return {"valid": result.success, "errors": result.errors}
