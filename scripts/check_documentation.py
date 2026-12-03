"""Check repository-local Markdown links and documentation-index completeness.

This deliberately checks mechanical integrity only. It does not decide whether
an architectural statement is true; that remains a human review obligation.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

LINK = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
TABLE_ROW = re.compile(r"^\s*\|.*\[[^]]+\]\(([^)]+)\).*\|\s*([^|]+)\|\s*$")
VALID_ROLES = ("Authoritative", "Procedural", "Historical", "Archived", "Review", "Proposed")


def _strip_fenced_code(text: str) -> str:
    """Remove fenced code blocks so illustrative links are not treated as docs."""
    lines: list[str] = []
    fence: str | None = None
    for line in text.splitlines():
        marker = line.lstrip()
        if fence is None:
            if marker.startswith("```") or marker.startswith("~~~"):
                fence = marker[:3]
                continue
            lines.append(line)
        elif marker.startswith(fence):
            fence = None
    return "\n".join(lines)


def _destination(raw: str) -> str:
    """Return a normalized Markdown destination without title/query/fragment."""
    value = raw.strip()
    if value.startswith("<") and ">" in value:
        value = value[1 : value.index(">")]
    else:
        value = value.split(maxsplit=1)[0]
    parsed = urlsplit(value)
    return unquote(parsed.path)


def _is_external(raw: str) -> bool:
    parsed = urlsplit(raw.strip().lstrip("<").split(">", 1)[0])
    return bool(parsed.scheme or parsed.netloc)


def _resolve_link(root: Path, source: Path, raw: str) -> Path | None:
    destination = _destination(raw)
    if not destination:
        return None
    candidate = (
        root / destination.lstrip("/")
        if destination.startswith("/")
        else source.parent / destination
    )
    return candidate.resolve()


def check_internal_links(root: Path) -> list[str]:
    """Find unresolved local Markdown links across repository Markdown files."""
    failures: list[str] = []
    for source in sorted(root.rglob("*.md")):
        if any(part in {".git", ".venv", "node_modules"} for part in source.parts):
            continue
        text = _strip_fenced_code(source.read_text(encoding="utf-8"))
        for match in LINK.finditer(text):
            raw = match.group(1).strip()
            if _is_external(raw):
                continue
            destination = _destination(raw)
            if not destination:
                continue
            resolved = _resolve_link(root, source, raw)
            if resolved is None or not resolved.exists():
                line = text.count("\n", 0, match.start()) + 1
                failures.append(
                    f"{source.relative_to(root).as_posix()}:{line}: broken internal link {raw!r}"
                )
    return failures


def _indexed_documents(root: Path) -> tuple[set[str], list[str], dict[str, str]]:
    index = root / "docs/README.md"
    text = _strip_fenced_code(index.read_text(encoding="utf-8"))
    indexed: set[str] = set()
    failures: list[str] = []
    roles: dict[str, str] = {}
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.lstrip().startswith("|"):
            continue
        match = TABLE_ROW.match(line)
        if not match:
            continue
        raw, role_text = match.groups()
        if _is_external(raw):
            continue
        resolved = _resolve_link(root, index, raw)
        if resolved is None:
            continue
        try:
            relative = resolved.relative_to(root.resolve()).as_posix()
        except ValueError:
            continue
        if not relative.startswith("docs/") or not relative.endswith(".md"):
            continue
        indexed.add(relative)
        roles[relative] = next((role for role in VALID_ROLES if role in role_text), "")
        if not any(role in role_text for role in VALID_ROLES):
            failures.append(
                f"docs/README.md:{line_number}: missing recognized document role in {role_text.strip()!r}"
            )
        if relative.startswith("docs/archive/") and "Archived" not in role_text:
            failures.append(
                f"docs/README.md:{line_number}: archived document must have Archived role: {relative}"
            )
        if relative.startswith("docs/reviews/") and "Review" not in role_text:
            failures.append(
                f"docs/README.md:{line_number}: review record must have Review role: {relative}"
            )
    return indexed, failures, roles


def check_status_metadata(root: Path, roles: dict[str, str]) -> list[str]:
    """Require each indexed document's status to agree with its navigation role."""
    failures: list[str] = []
    required_terms = {
        "Authoritative": ("active", "supported", "implemented"),
        "Procedural": ("active", "supported", "implemented"),
        "Historical": ("historical",),
        "Archived": ("archived",),
        "Review": ("non-authoritative",),
        "Proposed": ("proposed", "draft"),
    }
    for relative, role in sorted(roles.items()):
        if role not in required_terms:
            continue
        path = root / relative
        if not path.exists():
            continue
        top = path.read_text(encoding="utf-8").splitlines()[:30]
        status_line = next(
            (line for line in top if re.search(r"\bStatus:\s*", line, re.IGNORECASE)),
            None,
        )
        if status_line is None:
            failures.append(f"{relative}: missing Status metadata in the document header")
            continue
        status = status_line.lower()
        if not any(term in status for term in required_terms[role]):
            failures.append(
                f"{relative}: Status does not match the index role {role}: {status_line.strip()}"
            )
    return failures


def check_documentation_index(root: Path) -> list[str]:
    """Require each docs Markdown file to be indexed with a role and status."""
    indexed, failures, roles = _indexed_documents(root)
    failures.extend(check_status_metadata(root, roles))
    expected = {
        path.relative_to(root).as_posix()
        for path in (root / "docs").rglob("*.md")
        if path != root / "docs/README.md"
    }
    for missing in sorted(expected - indexed):
        failures.append(f"docs/README.md: document is not indexed: {missing}")
    for stale in sorted(indexed - expected):
        failures.append(f"docs/README.md: indexed document does not exist: {stale}")
    return failures


def audit(root: Path) -> list[str]:
    """Return all mechanical documentation-integrity failures under ``root``."""
    return check_internal_links(root) + check_documentation_index(root)


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    failures = audit(root)
    if failures:
        print("Documentation integrity check failed:", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    docs_count = sum(1 for _ in (root / "docs").rglob("*.md"))
    print(
        f"Documentation integrity check passed ({docs_count} docs Markdown files; local links, index and status roles verified)."
    )
    print("Semantic accuracy and external URLs remain human-review responsibilities.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
