import json

import pytest

from scripts.civ_strategy import recall


def question(key="hidden-key"):
    return dict(
        id=key,
        question="该选哪个？",
        options=["甲", "乙", "丙"],
        answer=1,
        current="当前事实",
        summary="普通交接",
        memory="决策记忆",
    )


def response(raw, finish="stop"):
    return 200, json.dumps(
        dict(
            model="mock",
            choices=[dict(message=dict(content=raw), finish_reason=finish)],
            usage=dict(prompt_tokens=25, completion_tokens=1),
        )
    )


def test_paired_blind(tmp_path, monkeypatch, capsys):
    source = tmp_path / "quiz.json"
    output = tmp_path / "scores.jsonl"
    items = [question(), question(5)]
    source.write_text(json.dumps(items))
    calls = []

    def query(address, timeout, body):
        assert address == ("127.0.0.1", 8080)
        payload = json.loads(body)
        calls.append(payload)
        (message,) = payload["messages"]
        assert message["role"] == "user"
        assert payload["seed"] == 13 and payload["max_tokens"] == 16
        assert payload["chat_template_kwargs"] == {"enable_thinking": False}
        assert payload["temperature"] == 0 and not payload["cache_prompt"]
        prompt = message["content"]
        assert "hidden-key" not in prompt and "answer" not in prompt
        return response(
            next(line[0] for line in prompt.splitlines() if line.endswith(". 乙"))
            + "\n"
        )

    monkeypatch.setattr(recall, "request", query)
    argv = [str(source), "--out", str(output), "--seed", "13"]
    recall.main(argv)
    assert json.loads(capsys.readouterr().out) == {
        a: dict(total=2, valid=2, correct=2) for a in "ABC"
    }
    rows = [json.loads(line) for line in output.read_text().splitlines()]
    assert len(rows) == len(calls) == 6
    assert {(r["id"], r["arm"]) for r in rows} == {
        (i, a) for i in ["hidden-key", 5] for a in "ABC"
    }
    for row, payload in zip(rows, calls, strict=True):
        prompt = payload["messages"][0]["content"]
        assert ("普通交接" in prompt) == (row["arm"] == "B")
        assert ("决策记忆" in prompt) == (row["arm"] == "C")
        assert "当前事实" in prompt and "该选哪个？" in prompt
        assert row["choice"] == 1 and row["correct"] and row["valid"]
        assert (
            row["prompt_tokens"] == 25
            and row["completion_tokens"] == 1
            and row["elapsed_ms"] >= 0
        )
    assert recall.schedule(items, 13) == recall.schedule(items, 13)
    assert recall.schedule(items, 13) != recall.schedule(items, 42)
    selected = recall.schedule([items[1]], 13)
    assert all(r["order"] == selected[0][2] for r in rows if r["id"] == 5)
    with pytest.raises(FileExistsError):
        recall.main(argv)
    assert len(calls) == 6


def test_errors_kept(tmp_path, monkeypatch, capsys):
    source = tmp_path / "questions"
    source.write_text(json.dumps([question("a"), question("b")]))
    out = tmp_path / "answers"
    answers = iter([TimeoutError(), response("A", "length"), response("A or B")])

    def query(*args):
        value = next(answers)
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(recall, "request", query)
    recall.main([str(source), "--out", str(out), "--id", "b"])
    assert json.loads(capsys.readouterr().out) == {
        a: dict(total=1, valid=0, correct=0) for a in "ABC"
    }
    rows = [json.loads(line) for line in out.read_text().splitlines()]
    assert [r["raw"] for r in rows] == [None, "A", "A or B"]
    assert all(r["error"] and r["id"] == "b" and r["choice"] is None for r in rows)


def test_inputs():
    item = question()
    assert recall.questions(json.dumps(item)) == [item]
    for bad in (
        [],
        [item, item],
        dict(item, answer=True),
        dict(item, answer=3),
        dict(item, options=["a", "a"]),
    ):
        with pytest.raises(ValueError):
            recall.questions(json.dumps(bad))
    for url in (
        "http://example.org",
        "http://localhost@remote",
        "https://127.0.0.1",
        "http://localhost/file",
    ):
        with pytest.raises(ValueError):
            recall.endpoint(url)
    assert recall.endpoint("http://localhost:8090/v1") == ("localhost", 8090)


def test_constrained_run_allows_every_option_and_preserves_strict_grading(tmp_path, monkeypatch):
    source, output = tmp_path / "source", tmp_path / "output"
    source.write_text(json.dumps(dict(question(), options=["甲", "乙", "丙", "丁"])))

    def query(address, timeout, body):
        assert json.loads(body)["grammar"] == "root ::= [ABCD]"
        return response("A. additional text")

    monkeypatch.setattr(recall, "request", query)
    recall.main([str(source), "--out", str(output), "--constrain"])
    rows = list(map(json.loads, output.read_text().splitlines()))
    assert len(rows) == 3 and all(row["constrained"] and not row["valid"] for row in rows)
