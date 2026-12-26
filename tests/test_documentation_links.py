"""Check the local links users follow from the public entry pages, without Git or network I/O."""

from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

import pytest


ROOT = Path(__file__).resolve().parents[1]
ENTRY_PAGES = (
    "README.md", "README.en.md", "fixtures/README.md", "fixtures/saves/README.md",
    *(path.relative_to(ROOT).as_posix()
      for folder in ("docs", "docs/cli", "docs/units", "docs/acceptance")
      for path in sorted((ROOT / folder).glob("*.md"))),
)
# Start at each closing label. An image nested in a badge link has two destinations.
DEST = re.compile(r'(?<!\\)\]\(\s*(?:<([^>]+)>|((?:[^\s()]|\([^()\s]*\))+))'
                  r'(?:\s+(?:"[^"]*"|\'[^\']*\'))?\s*\)')
CODE_SPAN = re.compile(r'(`+)(.+?)\1')


def lines(path):
    fence = ""
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        marker = re.match(r'^ {0,3}(`{3,}|~{3,})(.*)$', line)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
        elif marker:
            fence = marker[1]
        else:
            yield n, line


def anchors(path):
    found = set()
    for _, line in lines(path):
        found.update(re.findall(r'<a\b[^>]*\b(?:id|name)=["\']([^"\']+)["\']', line, flags=re.I))
        if title := re.match(r'^ {0,3}#{1,6}[ \t]+(.+?)(?:\s+#+)?\s*$', line):
            rendered = re.sub(r'\[([^]]+)\]\([^)]+\)', r'\1', title[1]).lower()
            slug = re.sub(r'[^\w -]', '', rendered).strip().replace(' ', '-')
            key = slug
            suffix = 0
            while key in found:
                suffix += 1
                key = f"{slug}-{suffix}"
            found.add(key)
    return found


def broken_links(root, page):
    issues = []
    for n, line in lines(page):
        for match in DEST.finditer(CODE_SPAN.sub('', line)):
            dest = match[1] or match[2]
            url = urlsplit(dest)
            if url.scheme or url.netloc:
                continue
            path = unquote(url.path)
            target = page if not path else ((root / path.lstrip('/')) if path.startswith('/') else page.parent / path)
            if not target.resolve().is_relative_to(root) or not target.exists():
                issues.append(f"{page.relative_to(root)}:{n} -> {dest}")
            elif url.fragment:
                target = target / "README.md" if target.is_dir() else target
                if target.suffix.lower() == ".md" and (not target.is_file() or unquote(url.fragment) not in anchors(target)):
                    issues.append(f"{page.relative_to(root)}:{n} -> {dest}")
    return issues


@pytest.mark.parametrize("name", ENTRY_PAGES)
def test_public_entry_page_links(name):
    issues = broken_links(ROOT, ROOT / name)
    assert not issues, "\n" + "\n".join(issues)


def test_checker_covers_clickable_image_and_heading_targets(tmp_path):
    (tmp_path / "guide").mkdir()
    (tmp_path / "guide/README.md").write_text("# A 和 B!\n## A 和 B!\n<a id='旧入口'></a>\n", encoding="utf-8")
    page = tmp_path / "README.md"
    page.write_text(
        "[![pic](missing.png)](missing.md) [heading](guide/#a-和-b-1) [anchor](guide/#%E6%97%A7%E5%85%A5%E5%8F%A3)\n"
        "[bad](guide/#nowhere) [remote](https://example.invalid/missing) `[example](ignore)`\n"
        "```text\n[unused](not-a-link)\n```\n", encoding="utf-8")
    assert broken_links(tmp_path, page) == ["README.md:1 -> missing.png", "README.md:1 -> missing.md",
                                              "README.md:2 -> guide/#nowhere"]
