from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field

from baml_sap_py import (
    coerce_value,
    create_prompt_with_schema,
    extract_json,
    filter_chain_of_thought,
    has_chain_of_thought,
    parse_response,
    render_schema,
)


class UserModel(BaseModel):
    name: str
    age: int
    email: str | None = None
    isActive: bool = True


class SimpleResult(BaseModel):
    result: bool


class CountModel(BaseModel):
    count: int


class StringConstraintsModel(BaseModel):
    value: str = Field(min_length=3, max_length=10)


class ParseSimpleModel(BaseModel):
    name: str
    count: int


class BoolValueModel(BaseModel):
    value: bool


class AnswerModel(BaseModel):
    answer: str


class ItemsModel(BaseModel):
    items: list[str]


class AgeModel(BaseModel):
    age: float = Field(ge=0)


class AnimalModel(BaseModel):
    category: Literal["animal"]
    species: str
    habitat: str


class PlantModel(BaseModel):
    category: Literal["plant"]
    species: str
    climate: str


class MineralModel(BaseModel):
    category: Literal["mineral"]
    type: str
    hardness: float


Classification = AnimalModel | PlantModel | MineralModel


class Status(str, Enum):
    PENDING = "PENDING"
    DONE = "DONE"


class StatusModel(BaseModel):
    status: Status


class NestedProfile(BaseModel):
    name: str


class NestedUser(BaseModel):
    profile: NestedProfile


class NestedTop(BaseModel):
    user: NestedUser


class ArrayItem(BaseModel):
    id: int
    name: str


class ArrayTop(BaseModel):
    items: list[ArrayItem]


def test_schema_renderer_simple_object() -> None:
    rendered = render_schema(UserModel)
    assert "name" in rendered
    assert "age" in rendered
    assert "string" in rendered
    assert "integer" in rendered or "number" in rendered


def test_schema_renderer_union() -> None:
    rendered = render_schema(Literal["a", "b"])
    assert "a" in rendered or "one of" in rendered


def test_create_prompt_with_schema() -> None:
    prompt = create_prompt_with_schema("Test prompt", SimpleResult)
    assert "Test prompt" in prompt
    assert "Respond with a JSON" in prompt
    assert "boolean" in prompt


def test_extract_simple_json() -> None:
    result = extract_json('{"name": "test", "value": 123}')
    assert result.value == {"name": "test", "value": 123}


def test_extract_markdown_json() -> None:
    markdown = '```json\n{"key": "value"}\n```'
    result = extract_json(markdown)
    assert result.value == {"key": "value"}
    assert result.from_markdown is True


def test_fix_trailing_commas() -> None:
    result = extract_json('{"a": 1, "b": 2,}')
    assert result.value == {"a": 1, "b": 2}


def test_return_string_if_not_json() -> None:
    text = "This is just plain text"
    result = extract_json(text)
    assert result.value == text


def test_normalize_unicode_quotes() -> None:
    smart = "{“action”: “diagnostics”, “file”: “x.ts”}"
    result = extract_json(smart)
    assert result.value == {"action": "diagnostics", "file": "x.ts"}
    assert "normalized_unicode_quotes" in result.fixes


def test_dont_break_valid_json_with_smart_quotes_inside_string() -> None:
    json_text = '{"command":"echo {“action”: “diagnostics”}"}'
    result = extract_json(json_text)
    assert result.value == {"command": "echo {“action”: “diagnostics”}"}


def test_coerce_string_to_number() -> None:
    result = coerce_value("42", int, {"track_coercions": True})
    assert result.value == 42
    assert result.coercions is not None


def test_coerce_number_to_string() -> None:
    result = coerce_value(123, str)
    assert result.value == "123"


def test_coerce_optional_fields() -> None:
    result = coerce_value({"name": "test", "age": 33}, UserModel)
    assert result.success is True
    assert result.value.name == "test"
    assert result.value.email is None


def test_handle_union_types() -> None:
    result1 = coerce_value("hello", str | int)
    assert result1.value == "hello"

    result2 = coerce_value(42, str | int)
    assert result2.value == 42


def test_validate_string_constraints() -> None:
    result1 = coerce_value({"value": "hi"}, StringConstraintsModel)
    assert result1.success is False
    assert any("at least" in err.message.lower() or "short" in err.message.lower() for err in result1.errors)

    result2 = coerce_value({"value": "hello world!!!"}, StringConstraintsModel)
    assert result2.success is False
    assert any("at most" in err.message.lower() or "long" in err.message.lower() for err in result2.errors)


def test_parse_simple_json_response() -> None:
    result = parse_response('{"name": "test", "count": 5}', ParseSimpleModel)
    assert result.success is True
    assert result.value.name == "test"
    assert result.value.count == 5
    assert len(result.errors) == 0


def test_parse_markdown_wrapped_json() -> None:
    result = parse_response('```json\n{"value": true}\n```', BoolValueModel)
    assert result.success is True
    assert result.value.value is True
    assert result.meta["fromMarkdown"] is True


def test_filter_chain_of_thought_and_parse() -> None:
    response = """Let me think...
Step 1: Analyze
Step 2: Decide

Therefore the output JSON is:
```json
{"answer": "hello"}
```"""

    result = parse_response(response, AnswerModel)
    assert result.success is True
    assert result.value.answer == "hello"
    assert result.meta["chainOfThoughtFiltered"] is True


def test_handle_partial_responses() -> None:
    response = '{"items": ["a", "b"'
    result = parse_response(response, ItemsModel, {"allow_partials": True})
    assert result.is_partial is True


def test_report_errors_for_invalid_data() -> None:
    result = parse_response('{"age": -5}', AgeModel)
    assert result.success is False
    assert len(result.errors) > 0


def test_coerce_types_when_not_strict() -> None:
    result = parse_response('{"count": "42"}', CountModel)
    assert result.success is True
    assert result.value.count == 42


def test_parse_smart_quoted_json_in_markdown() -> None:
    response = "```json\n{“action”: “diagnostics”, “file”: “x.ts”}\n```"

    class ActionModel(BaseModel):
        action: str
        file: str

    result = parse_response(response, ActionModel)
    assert result.success is True
    assert result.value.action == "diagnostics"
    assert result.value.file == "x.ts"
    assert "normalized_unicode_quotes" in result.meta["fixes"]


def test_chain_of_thought_detection() -> None:
    reasoning = "Let me think step by step. First, I need to..."
    assert has_chain_of_thought(reasoning) is True

    simple = '{"answer": "yes"}'
    assert has_chain_of_thought(simple) is False


def test_chain_of_thought_filtering() -> None:
    text = """Let me think...

Therefore the output JSON is:
{"result": "success"}"""

    filtered = filter_chain_of_thought(text)
    assert "result" in filtered
    assert "Let me think" not in filtered


def test_complex_nested_objects() -> None:
    response = '{"user": {"profile": {"name": "Alice"}}}'
    result = parse_response(response, NestedTop)
    assert result.success is True
    assert result.value.user.profile.name == "Alice"


def test_arrays() -> None:
    response = '{"items": [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}]}'
    result = parse_response(response, ArrayTop)
    assert result.success is True
    assert len(result.value.items) == 2


def test_enums() -> None:
    result = parse_response('{"status": "PENDING"}', StatusModel)
    assert result.success is True
    assert result.value.status == Status.PENDING


def test_records_maps() -> None:
    result = parse_response('{"a": 1, "b": 2}', dict[str, int])
    assert result.success is True
    assert result.value["a"] == 1
    assert result.value["b"] == 2
