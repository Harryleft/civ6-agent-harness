import argparse
import hashlib
import http.client
import json
import math
import random
from pathlib import Path
from string import ascii_uppercase
from time import perf_counter
from urllib.parse import urlsplit

ARMS = {"A": None, "B": "summary", "C": "memory"}
ENDPOINT = "/v1/chat/completions"


def questions(data, selected=None):
    items = json.loads(data)
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list) or not items:
        raise ValueError("需要非空题集")
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("题目必须为对象")
        key = item.get("id")
        if type(key) not in (int, str) or not str(key).strip() or str(key) in seen:
            raise ValueError(f"缺少或重复题号 {key}")
        seen.add(str(key))
        choices = item.get("options")
        if not isinstance(choices, list) or not 2 <= len(choices) <= 26:
            raise ValueError(f"{key} 需要 2 至 26 个选项")
        fields = [item.get(k) for k in ("current", "summary", "memory", "question")]
        if not all(isinstance(x, str) and x.strip() for x in fields + choices):
            raise ValueError(f"{key} 存在空白或非文本字段")
        if len({x.strip() for x in choices}) != len(choices):
            raise ValueError(f"{key} 选项重复")
        if type(item.get("answer")) is not int or not 0 <= item["answer"] < len(
            choices
        ):
            raise ValueError(f"{key} 答案索引无效")
    if selected is not None:
        if selected not in seen:
            raise ValueError(f"未找到题号 {selected}")
        return [x for x in items if str(x["id"]) == selected]
    return items


def schedule(items, seed):
    jobs = []
    for item in items:
        order = list(range(len(item["options"])))
        random.Random(f"{seed}:{item['id']}").shuffle(order)
        for arm, field in ARMS.items():
            context = [item["current"]]
            if field:
                context.append(item[field])
            options = "\n".join(
                f"{letter}. {item['options'][i]}"
                for letter, i in zip(ascii_uppercase, order)
            )
            prompt = "\n\n".join(
                [
                    *context,
                    item["question"],
                    options,
                    "请选择唯一正确的选项。只回答一个大写字母。",
                ]
            )
            jobs.append((item, arm, order, prompt))
    random.Random(seed).shuffle(jobs)
    return jobs


def endpoint(url):
    parsed = urlsplit(url)
    if (
        parsed.scheme != "http"
        or parsed.hostname not in {"127.0.0.1", "::1", "localhost"}
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path.rstrip("/") not in ("", "/v1", ENDPOINT)
        or parsed.port == 0
    ):
        raise ValueError("仅支持本机 llama-server 的 HTTP 地址")
    return parsed.hostname, parsed.port or 80


def request(address, timeout, body):
    conn = http.client.HTTPConnection(*address, timeout=timeout)
    try:
        conn.request(
            "POST", ENDPOINT, body=body, headers={"Content-Type": "application/json"}
        )
        response = conn.getresponse()
        raw = response.read().decode("utf-8", errors="replace")
        return response.status, raw
    finally:
        conn.close()


def score(job, args, address):
    item, arm, order, prompt = job
    payload = dict(
        model=args.model,
        messages=[dict(role="user", content=prompt)],
        seed=args.seed,
        temperature=0,
        max_tokens=args.max_tokens,
        stream=False,
        cache_prompt=False,
        chat_template_kwargs={"enable_thinking": False},
    )
    if args.constrain:
        payload["grammar"] = "root ::= [" + ascii_uppercase[:len(order)] + "]"
    body = json.dumps(payload, ensure_ascii=False).encode()
    row = dict(
        id=item["id"],
        arm=arm,
        order=order,
        answer=item["answer"],
        choice=None,
        raw=None,
        valid=False,
        correct=False,
        error=None,
        prompt_tokens=None,
        completion_tokens=None,
        finish_reason=None,
        seed=args.seed,
        constrained=args.constrain,
        max_tokens=args.max_tokens,
        model=args.model,
        timeout=args.timeout,
        request_sha256=hashlib.sha256(body).hexdigest(),
    )
    start = perf_counter()
    try:
        status, text = request(address, args.timeout, body)
        row["raw"] = text
        if status != 200:
            raise ValueError(f"HTTP {status}")
        response = json.loads(text)
        row["served_model"] = response.get("model")
        usage = response.get("usage") or {}
        for key in ("prompt_tokens", "completion_tokens"):
            if type(usage.get(key)) is int and usage[key] >= 0:
                row[key] = usage[key]
        (result,) = response["choices"]
        row["finish_reason"] = result.get("finish_reason")
        answer = result["message"]["content"]
        row["raw"] = answer
        if row["finish_reason"] != "stop":
            raise ValueError("incomplete_response")
        if not isinstance(answer, str) or answer.strip() not in list(
            ascii_uppercase[: len(order)]
        ):
            raise ValueError("invalid_letter")
        row["choice"] = order[ascii_uppercase.index(answer.strip())]
        row["valid"] = True
        row["correct"] = row["choice"] == row["answer"]
    except (
        OSError,
        http.client.HTTPException,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
    ) as exc:
        row["error"] = f"{type(exc).__name__}: {exc}"
    row["elapsed_ms"] = round((perf_counter() - start) * 1000, 3)
    return row


def main(argv=None):
    parser = argparse.ArgumentParser(description="独立上下文的本地交接盲测")
    parser.add_argument("questions", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    parser.add_argument("--model", default="local")
    parser.add_argument("--seed", type=int, default=20261230)
    parser.add_argument("--max-tokens", type=int, default=16)
    parser.add_argument("--timeout", type=float, default=120)
    parser.add_argument("--id")
    parser.add_argument("--constrain", action="store_true", help="使用本机语法约束，只允许一个选项字母")
    args = parser.parse_args(argv)
    if (
        not 0 <= args.seed < 2**32 - 1
        or args.max_tokens < 1
        or not math.isfinite(args.timeout)
        or args.timeout <= 0
    ):
        parser.error("需要有效的固定种子、正数生成预算和超时")
    address = endpoint(args.url)
    data = args.questions.read_bytes()
    items = questions(data, args.id)
    digest = hashlib.sha256(data).hexdigest()
    result = {arm: dict(total=0, valid=0, correct=0) for arm in ARMS}
    with args.out.open("x", encoding="utf-8") as stream:
        for job in schedule(items, args.seed):
            row = score(job, args, address)
            row["questions_sha256"] = digest
            print(json.dumps(row, ensure_ascii=False), file=stream, flush=True)
            counts = result[row["arm"]]
            counts["total"] += 1
            counts["valid"] += row["valid"]
            counts["correct"] += row["correct"]
    print(json.dumps(result))


if __name__ == "__main__":
    main()
