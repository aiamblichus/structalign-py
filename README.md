# structalign

Python port of BAML's **Schema-Aligned Parsing (SAP)** algorithm, using **Pydantic** for schema definition and validation.

## Features

- Extract JSON from plain text and markdown code blocks
- Optional JSON auto-fixes (e.g. trailing commas)
- Unicode smart quote normalization
- Chain-of-thought filtering before parsing
- Pydantic-powered coercion + validation
- Partial/streaming parse support
- Prompt generation from schema

## Install (uv)

```bash
uv sync
```

## Quick Start

```python
from pydantic import BaseModel
from structalign import create_prompt_with_schema, parse_response

class User(BaseModel):
    name: str
    age: int
    email: str | None = None

prompt = create_prompt_with_schema(
    'Extract user information from: "Alice is 30 years old"',
    User,
)

response = """Here is the result:
```json
{"name": "Alice", "age": "30"}
```
"""

result = parse_response(response, User)

if result.success:
    print(result.value)
else:
    print(result.errors)
```

## API

- `create_prompt_with_schema(base_prompt, schema, options=None)`
- `parse_response(response, schema, options=None)`
- `parse_partial_response(response, schema, options=None)`
- `extract_json(text, options=None)`
- `coerce_value(value, schema, options=None)`
- `validate_value(value, schema)`

## Development

```bash
uv run pytest
uv run python main.py
```

## Convenience Commands (Makefile)

```bash
make test
make build
make release-patch   # or release-minor / release-major
make publish-testpypi
make publish-pypi
```

## Versioning & Publishing

This project follows **Semantic Versioning**.

```bash
uv version --bump patch   # or minor / major
uv build
uv publish --index pypi --token "$UV_PUBLISH_TOKEN"
```

For full release instructions (including TestPyPI and GitHub Actions), see [PUBLISHING.md](./PUBLISHING.md).
