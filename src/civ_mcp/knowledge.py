import asyncio, hashlib, importlib.util, json, os, sys
from functools import lru_cache
from pathlib import Path
from typing import Literal

from civ_mcp._runtime_helpers import dumps_json, is_int, loads_strict, sha256_json

KnowledgeTopic = Literal["civics", "technologies", "districts", "congress", "economy", "resources", "combat", "diplomacy", "victory", "civilizations"]
KnowledgeLevel = Literal["summary", "brief", "rule", "evidence"]
KnowledgeSearchView = Literal["brief", "evidence"]
TOPICS, LEVELS = KnowledgeTopic.__args__, KnowledgeLevel.__args__
QUERY_TIMEOUT = 10.0
# A rebuilt manifest can legitimately describe a customized executable, even
# inside the default checkout. Only this reviewed CLI may execute in-process.
# Recheck the differential benchmark when admitting another CLI revision.
_STOCK_QUERY_SHA256 = "1d8113bfc0bf25bfb0c3407b13ca3613d93b954a1a1f67fdc48252533b9739e6"
_BUNDLED_ROOT = Path(__file__).resolve().parents[2] / "civ6_knowledge"
DEFAULT_ROOT = _BUNDLED_ROOT
APPLICABILITY = {"status": "static_snapshot", "current_session_verified": False, "action_applicability": "unverified", "active_mods_verified": False, "active_modes_verified": False}
SEARCH_PROFILE_DETAILS = frozenset({"configuration_enabled_mods", "installed_catalog_gaps", "derived_tables", "language_preference", "missing_optional_tables"})
_LEVEL_FIELDS = {
    "summary": ("topic", "names", "summary"),
    "brief": ("topic", "names", "summary", "rule", "source_refs", "relations", "encoding"),
    "rule": ("topic", "names", "summary", "rule", "source_refs", "relations"),
    "evidence": ("source_refs", "evidence", "profile", "sources"),
}


def _portable_path(checkout: Path, name: str) -> Path | None:
    path = checkout / (name + ".py")
    if path.is_file():
        return path
    spec = importlib.util.find_spec("_civ6_knowledge_" + name)
    return Path(spec.origin) if spec and spec.origin else None


@lru_cache(maxsize=3)
def _portable_module(path, code):
    # Compile the very bytes used to select the stock protocol. An external
    # knowledge directory can supply data or its isolated CLI, never host imports.
    from types import ModuleType
    module = ModuleType("_civ6_portable_" + path.stem)
    module.__file__ = str(path)
    exec(compile(code, str(path), "exec"), module.__dict__)
    return module


def read_snapshot(root: Path, *, topics=None):
    path = _portable_path(DEFAULT_ROOT, "reader")
    if path is None:
        raise ValueError("Standalone knowledge reader is unavailable")
    return _portable_module(path, path.read_bytes()).VerifiedSnapshot(root, topics=topics)


@lru_cache(maxsize=1)
def _parsed_snapshot(reader, root, manifest):
    return reader.VerifiedSnapshot(root, manifest_bytes=manifest)


def _standard_query(root, entry_id, level, search):
    # Alternative and older CLI programs retain their subprocess, errors and
    # timeout. Only the packaged implementations participate in parsed reuse.
    modules = {}
    manifest = (root / "manifest.json").read_bytes()
    expected = json.loads(manifest)
    if not isinstance(expected, dict) or not isinstance(expected.get("support_files"), dict):
        return None
    if expected["support_files"].get("query.py") != _STOCK_QUERY_SHA256:
        return None
    for name in ("reader", "brief", "query"):
        path = _portable_path(DEFAULT_ROOT, name)
        if path is None:
            return None
        local = path.read_bytes()
        installed = root / (name + ".py")
        if not installed.is_file() or installed.read_bytes() != local:
            return None
        if hashlib.sha256(local).hexdigest() != expected["support_files"].get(name + ".py"):
            return None
        modules[name] = _portable_module(path, local)
    query = modules["query"]
    if not hasattr(query, "search_cards") or not hasattr(query, "show_card"):
        return None
    source = _parsed_snapshot(modules["reader"], root, manifest)
    source.verify_files()
    return source, _snapshot_result(source, query, modules["brief"].compact, entry_id, level, search)


def _snapshot_result(source, query, compact, entry_id, level, search):
    if entry_id is None:
        result = query.search_cards(source, search["query"], search["topic"], search["limit"])
    else:
        result = query.show_card(source, entry_id, level, compact)
    # Preserve the portable CLI's JSON key order for existing consumers.
    return loads_strict(dumps_json(result, sort_keys=True))


def _error(message: str) -> str:
    return json.dumps({"status": "error", "error": message, "applicability": APPLICABILITY}, ensure_ascii=False)


def _knowledge_root(combined_err: bool = False) -> Path:
    configured = os.environ.get("CIV6_KNOWLEDGE_DIR")
    root = Path(configured).expanduser() if configured is not None else DEFAULT_ROOT
    if combined_err:
        if not root.is_absolute() or (configured is not None and not configured.strip()):
            raise ValueError("CIV6_KNOWLEDGE_DIR must be an absolute knowledge directory")
        return root
    if configured is not None and not configured.strip():
        raise ValueError("CIV6_KNOWLEDGE_DIR must name a knowledge directory")
    if not root.is_absolute():
        raise ValueError("CIV6_KNOWLEDGE_DIR must be an absolute directory")
    return root.resolve()


async def _legacy_query(root, script, arguments):
    source = await asyncio.to_thread(read_snapshot, root)
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-X", "utf8", "-B", str(script), "--root", str(root), *arguments,
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=QUERY_TIMEOUT)
    except TimeoutError:
        raise ValueError("Knowledge query timed out") from None
    finally:
        if proc.returncode is None:
            try: proc.kill()
            except ProcessLookupError: pass
            await proc.communicate()
    try: result = loads_strict(stdout.decode("utf-8"))
    except (ValueError, UnicodeError): raise ValueError("Knowledge query returned invalid UTF-8 JSON") from None
    if not isinstance(result, dict): raise ValueError("Knowledge query did not return a JSON object")
    if proc.returncode != 0 or result.get("status") == "error":
        raise ValueError(result.get("error") or f"Knowledge query failed (exit {proc.returncode})")
    return source, result


def _verify_external(source, result, entry_id, level, search):
    # Never load an external program into this process. Recompute against
    # the original snapshot using the bundled search and view definitions.
    query_path = _portable_path(_BUNDLED_ROOT, "query")
    brief_path = _portable_path(_BUNDLED_ROOT, "brief")
    if query_path is None or brief_path is None:
        raise ValueError("Bundled knowledge verifier unavailable")
    code = query_path.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(code).hexdigest() != _STOCK_QUERY_SHA256:
        raise ValueError("Bundled knowledge query differs from the reviewed version")
    query = _portable_module(query_path, code)
    brief = _portable_module(brief_path, brief_path.read_bytes())
    expected = _snapshot_result(source, query, brief.compact, entry_id, level, search)
    # Dict equality would accept false as 0 and 1.0 as 1. Compare typed
    # JSON including the ordered page, totals, provenance and all fields.
    if dumps_json(result, sort_keys=True) != dumps_json(expected, sort_keys=True):
        raise ValueError("Knowledge query differs from the standard snapshot result")
    source.verify_files()
    return expected


def _read_section(card, field, source):
    rule = {**card["rule"], "relations": card["relations"]}
    fields = sorted(rule)
    if field != "*" and field not in rule:
        raise ValueError(f"Unknown rule field {field!r}. Available: {', '.join(fields)}")
    view = {key: card[key] for key in ("id", "topic", "names", "summary")}
    view.update(view="section", status="found", fields=fields, applicability=APPLICABILITY,
                snapshot=source.source_reference, profile_sha256=sha256_json(source.profile),
                full_rule={"entry_id": card["id"], "level": "rule", "card_sha256": sha256_json(card)})
    for boundary in ("limitations", "current_facts_needed", "source_scope"):
        if boundary in rule:
            view[boundary] = rule[boundary]
    if field != "*":
        view["field"] = field
        view["value"] = rule[field]
    return view


async def _query(arguments: list[str], *, entry_id: str | None = None, level: KnowledgeLevel = "summary",
                 section: str | None = None, requested_limit: int = 5, search_view: KnowledgeSearchView = "evidence", search_arguments: dict | None = None) -> str:
    try:
        root = _knowledge_root()
        script = root / "query.py"
        if not script.is_file():
            raise ValueError("Knowledge query.py is unavailable; configure CIV6_KNOWLEDGE_DIR with a standalone knowledge directory")
        try:
            lookup = await asyncio.wait_for(
                asyncio.to_thread(_standard_query, root, entry_id, level, search_arguments),
                timeout=QUERY_TIMEOUT,
            )
        except TimeoutError:
            raise ValueError("Knowledge query timed out") from None
        external = lookup is None
        if external:
            lookup = await _legacy_query(root, script, arguments)
        source, result = lookup
        if entry_id is None:
            total, limit, rows = result.get("total"), result.get("limit"), result.get("results")
            if (not is_int(total, 0) or limit != requested_limit or type(limit) is not int or not isinstance(rows, list)
                    or len(rows) != min(total, limit) or type(result.get("truncated")) is not bool
                    or result["truncated"] != (total > limit) or result.get("status") != ("found" if total else "not_found")
                    or any(not isinstance(r, dict) or not {"id", "topic", "names", "summary"} <= r.keys() for r in rows)):
                raise ValueError("Invalid knowledge search response")
        elif result.get("id") != entry_id or any(f not in result for f in _LEVEL_FIELDS[level]):
            raise ValueError("Invalid knowledge entry response")
        source.verify_unchanged()
        if external:
            result = await asyncio.to_thread(_verify_external, source, result, entry_id, level, search_arguments)
            source.verify_unchanged()
        if section is not None:
            return json.dumps(_read_section(result, section, source), ensure_ascii=False)
        profile = source.profile
        if level == "brief":
            if result.get("profile", {}).get("sha256") != sha256_json(profile) or result["encoding"].get("truncated") is not False:
                raise ValueError("Invalid brief profile or incomplete rule view")
            profile = result["profile"]
        envelope = result | {"status": result.get("status", "found"), "profile": profile, "snapshot": source.source_reference, "applicability": APPLICABILITY}
        if entry_id is None and search_view == "brief":
            envelope = brief_search(envelope, search_arguments)
        return json.dumps(envelope, ensure_ascii=False)
    except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
        return _error(str(exc))


def brief_search(envelope: dict, arguments: dict) -> dict:
    profile = envelope["profile"]
    omitted = sorted(k for k, v in profile.items() if k in SEARCH_PROFILE_DETAILS and isinstance(v, (dict, list)))
    return envelope | {
        "profile": {k: v for k, v in profile.items() if k not in omitted},
        "profile_reference": {"sha256": sha256_json(profile), "omitted_fields": omitted,
                              "expand": {"tool": "search_knowledge", "arguments": arguments | {"view": "evidence"}}},
    }


async def search(query: str, topic: KnowledgeTopic | None = None, limit: int = 5, view: KnowledgeSearchView = "evidence") -> str:
    if not isinstance(query, str) or not query.strip(): return _error("query must be a nonempty name or ID fragment")
    if topic is not None and topic not in TOPICS: return _error("unknown knowledge topic")
    if not is_int(limit, 1, 20): return _error("limit must be an integer from 1 to 20")
    if view not in KnowledgeSearchView.__args__: return _error("unknown knowledge search view")
    args = ["search", "--limit", str(limit), *(["--topic", topic] if topic is not None else []), "--", query]
    return await _query(args, requested_limit=limit, search_view=view, search_arguments={"query": query, "topic": topic, "limit": limit})


async def get(entry_id: str, level: KnowledgeLevel = "summary", section: str | None = None) -> str:
    if not isinstance(entry_id, str) or not entry_id.strip(): return _error("entry_id must be nonempty")
    if level not in LEVELS: return _error("unknown knowledge level")
    if section is not None and (level != "rule" or not isinstance(section, str) or not section.strip()):
        return _error("section requires level=rule and a nonempty field name")
    return await _query(["show", "--level", level, "--", entry_id], entry_id=entry_id, level=level, section=section)


async def research(kind: str, query: str = "", filters: list[str] | None = None, match: str = "any", limit: int = 20, offset: int = 0) -> str:
    from civ_mcp.research_catalog import query as catalog_query
    try:
        result = await asyncio.to_thread(catalog_query, _knowledge_root(True), kind, query=query, filters=filters, match=match, limit=limit, offset=offset)
        return json.dumps(result | {"applicability": APPLICABILITY}, ensure_ascii=False)
    except (OSError, ValueError, KeyError, TypeError) as error:
        return _error(str(error))
