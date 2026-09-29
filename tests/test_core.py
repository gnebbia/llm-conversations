import json

from llm_conversations.core import (
    conversation_summaries,
    extract_code_blocks,
    filename_for_conversation,
    slugify,
)


def test_conversation_summaries_groups_and_sorts():
    data = [
        {
            "conversation_id": "older",
            "conversation_name": "Older chat",
            "prompt": "first",
            "response": "answer",
            "model": "model-a",
            "datetime_utc": "2026-01-01T10:00:00+00:00",
        },
        {
            "conversation_id": "newer",
            "conversation_name": "Newer chat",
            "prompt": "hello",
            "response": "answer 1",
            "model": "model-b",
            "datetime_utc": "2026-01-02T10:00:00+00:00",
        },
        {
            "conversation_id": "newer",
            "conversation_name": "Newer chat",
            "prompt": "follow up",
            "response": "answer 2",
            "model": "model-b",
            "datetime_utc": "2026-01-02T11:00:00+00:00",
        },
    ]

    summaries = conversation_summaries(data)

    assert [item.id for item in summaries] == ["newer", "older"]
    assert summaries[0].messages == 2
    assert summaries[0].last_response == "answer 2"
    assert summaries[0].date == "2026-01-02 11:00"


def test_parse_wrapped_logs():
    data = {"logs": [{"conversation_id": "c", "prompt": "x", "response": "y"}]}
    summaries = conversation_summaries(data)
    assert summaries[0].id == "c"


def test_extract_code_blocks():
    markdown = """
Before

```python
print('hello')
```

Middle

```bash
echo hello
```
"""
    assert extract_code_blocks(markdown) == [
        ("python", "print('hello')\n"),
        ("bash", "echo hello\n"),
    ]


def test_slugify():
    assert slugify("Hello, World!") == "hello-world"
    assert slugify("  ") == "conversation"


def test_filename_for_conversation():
    data = [
        {
            "conversation_id": "0123456789abcdef",
            "conversation_name": "Build a thing",
            "prompt": "Build a thing",
            "response": "ok",
            "model": "test",
            "datetime_utc": "2026-09-29T12:41:00+00:00",
        }
    ]
    filename = filename_for_conversation(conversation_summaries(data)[0])
    assert filename == "20260929_1241_build-a-thing_0123456789.md"
