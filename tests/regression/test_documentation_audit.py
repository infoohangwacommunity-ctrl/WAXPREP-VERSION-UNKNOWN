"""Regression tests for mechanical documentation-integrity checks."""

from pathlib import Path

from scripts.check_documentation import audit, check_documentation_index, check_internal_links


def _repo(tmp_path: Path, *, role: str = "Authoritative") -> Path:
    root = tmp_path
    (root / "docs").mkdir()
    (root / "docs/README.md").write_text(
        "# Index\n\n| Document | Purpose | Role |\n|---|---|---|\n"
        f"| [Guide](GUIDE.md) | Guidance | {role} |\n",
        encoding="utf-8",
    )
    (root / "docs/GUIDE.md").write_text(
        "# Guide\n\n**Status:** Active — authoritative guidance.\n", encoding="utf-8"
    )
    (root / "README.md").write_text("[Guide](docs/GUIDE.md)\n", encoding="utf-8")
    return root


def test_audit_accepts_indexed_docs_and_resolved_relative_links(tmp_path: Path) -> None:
    root = _repo(tmp_path)

    assert audit(root) == []


def test_internal_link_check_rejects_missing_target_and_ignores_code_examples(
    tmp_path: Path,
) -> None:
    root = _repo(tmp_path)
    (root / "docs/GUIDE.md").write_text(
        "[broken](missing.md)\n\n```md\n[example](not-a-real-file.md)\n```\n",
        encoding="utf-8",
    )

    failures = check_internal_links(root)

    assert len(failures) == 1
    assert "missing.md" in failures[0]


def test_index_check_rejects_unlisted_document(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    (root / "docs/EXTRA.md").write_text("# Extra\n", encoding="utf-8")

    failures = check_documentation_index(root)

    assert failures == ["docs/README.md: document is not indexed: docs/EXTRA.md"]


def test_index_check_rejects_missing_role_metadata(tmp_path: Path) -> None:
    root = _repo(tmp_path, role="Active")

    failures = check_documentation_index(root)

    assert len(failures) == 1
    assert "missing recognized document role" in failures[0]


def test_index_check_rejects_missing_status_metadata(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    (root / "docs/GUIDE.md").write_text("# Guide\n", encoding="utf-8")

    failures = check_documentation_index(root)

    assert failures == ["docs/GUIDE.md: missing Status metadata in the document header"]


def test_index_check_rejects_status_that_conflicts_with_index_role(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    (root / "docs/GUIDE.md").write_text(
        "# Guide\n\n**Status:** Historical — old note.\n", encoding="utf-8"
    )

    failures = check_documentation_index(root)

    assert failures == [
        "docs/GUIDE.md: Status does not match the index role Authoritative: **Status:** Historical — old note."
    ]


def test_index_check_requires_review_records_to_be_non_authoritative_review_entries(
    tmp_path: Path,
) -> None:
    root = _repo(tmp_path)
    review = root / "docs/reviews/REVIEW.md"
    review.parent.mkdir()
    review.write_text(
        "# Review\n\n**Status:** Review record — non-authoritative.\n", encoding="utf-8"
    )
    index = root / "docs/README.md"
    with index.open("a", encoding="utf-8") as handle:
        handle.write("| [Review](reviews/REVIEW.md) | Findings | Historical |\n")

    failures = check_documentation_index(root)

    assert any("review record must have Review role" in failure for failure in failures)
