from __future__ import annotations

from pydantic import BaseModel

from structalign import create_prompt_with_schema, parse_response


class User(BaseModel):
    name: str
    age: int


def main() -> None:
    prompt = create_prompt_with_schema('Extract user from: "Alice is 30"', User)
    print(prompt)

    response = """```json
{"name": "Alice", "age": "30"}
```"""
    result = parse_response(response, User)

    print("\nSuccess:", result.success)
    print("Value:", result.value)


if __name__ == "__main__":
    main()
