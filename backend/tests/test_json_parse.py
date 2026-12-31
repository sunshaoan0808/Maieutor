import pytest

from app.services.chapter_quiz_ai import parse_json


def test_parse_json_accepts_fenced_and_preamble():
    assert parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json('好的，结果如下：\n{"a": 2}\n完毕') == {"a": 2}
    assert parse_json('<think>内部思考</think>\n```json\n{"a": 3}\n```') == {"a": 3}


def test_parse_json_rejects_invalid_text():
    with pytest.raises(Exception):
        parse_json("这里没有 JSON")
