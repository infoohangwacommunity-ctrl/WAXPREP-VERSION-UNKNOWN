"""Branch-coverage proofs for the Universal Hardcoding Detector (Stage 08).

Each test drives a real source file through ``scan_file`` and asserts an
observable finding or its deliberate absence. The tests exist to exercise the
decision outcomes that the earlier suites left unmeasured; they assert
behaviour, not line execution.
"""

from __future__ import annotations

from pathlib import Path

from waxprep.detector import DataFileInspector, UniversalHardcodingDetector


def protected(tmp_path: Path, source: str, name: str = "module.py") -> Path:
    """Write ``source`` into a protected module and return its path."""
    module_dir = tmp_path / "waxprep" / "messaging"
    module_dir.mkdir(parents=True, exist_ok=True)
    path = module_dir / name
    path.write_text(source, encoding="utf-8")
    return path


def rule_ids(findings: list) -> list[str]:
    return [finding.rule_id for finding in findings]


def scan(tmp_path: Path, source: str) -> list:
    detector = UniversalHardcodingDetector(str(tmp_path))
    return detector.scan_file(protected(tmp_path, source))


# ── WHD-003: single-comparison if and non-comparison test ────────────────────


def test_single_comparison_if_is_not_a_decision_tree(tmp_path: Path) -> None:
    findings = scan(
        tmp_path, 'def f(text):\n    if text == "hi":\n        return 1\n    return 0\n'
    )
    assert "WHD-003" not in rule_ids(findings)


def test_if_on_non_comparison_test_is_ignored(tmp_path: Path) -> None:
    findings = scan(tmp_path, "def f(value):\n    if value:\n        return 1\n    return 0\n")
    assert "WHD-003" not in rule_ids(findings)


def test_if_chain_with_a_non_string_operator_is_ignored(tmp_path: Path) -> None:
    # The elif test is ``n < 5``: a Compare whose only operator is not one of
    # Eq/NotEq/In/NotIn, so the operator check takes its false arm.
    source = (
        "def f(text, n):\n"
        '    if text == "a":\n'
        "        return 1\n"
        "    elif n < 5:\n"
        "        return 2\n"
    )
    findings = scan(tmp_path, source)
    assert "WHD-003" not in rule_ids(findings)


def test_if_elif_chain_with_non_comparison_test_expressions(tmp_path: Path) -> None:
    # Every test is a name/constant, not a Compare: the chain counter sees zero
    # string comparisons, and the nesting walker has no If body to descend into.
    source = (
        "def f(a, b):\n"
        "    if a:\n"
        "        return 1\n"
        "    elif b:\n"
        "        return 2\n"
        "    else:\n"
        "        return 3\n"
    )
    findings = scan(tmp_path, source)
    assert "WHD-003" not in rule_ids(findings)


# ── WHD-002: membership against literal and named collections ────────────────


def test_membership_against_literal_collection(tmp_path: Path) -> None:
    findings = scan(tmp_path, 'def f(text):\n    return text in {"hi", "there"}\n')
    assert "WHD-002" in rule_ids(findings)


def test_membership_against_named_collection(tmp_path: Path) -> None:
    findings = scan(
        tmp_path,
        'WORDS = ["hi", "there"]\n\n\ndef f(text):\n    return text in WORDS\n',
    )
    assert "WHD-002" in rule_ids(findings)


def test_membership_of_non_input_is_ignored(tmp_path: Path) -> None:
    findings = scan(tmp_path, 'def f(x):\n    return x in {"a", "b"}\n')
    assert "WHD-002" not in rule_ids(findings)


# ── WHD-004: regex usages ───────────────────────────────────────────────────


def test_regex_matched_with_literal_pattern(tmp_path: Path) -> None:
    findings = scan(tmp_path, 'import re\n\ndef f(text):\n    return re.match(r"\\bhi\\b", text)\n')
    assert "WHD-004" in rule_ids(findings)


def test_regex_matched_with_named_pattern(tmp_path: Path) -> None:
    findings = scan(
        tmp_path,
        'import re\n\nPATTERN = r"\\bhi\\b"\n\n\ndef f(text):\n    return re.match(PATTERN, text)\n',
    )
    assert "WHD-004" in rule_ids(findings)


def test_regex_non_name_receiver_is_ignored(tmp_path: Path) -> None:
    # A call receiver (``s.strip().match(...)``) is not a module-level re call.
    findings = scan(tmp_path, "def f(s):\n    return s.strip().match(1)\n")
    assert "WHD-004" not in rule_ids(findings)


def test_regex_non_re_module_is_ignored(tmp_path: Path) -> None:
    findings = scan(tmp_path, "def f(x):\n    return x.match(1)\n")
    assert "WHD-004" not in rule_ids(findings)


# ── WHD-005: dictionary lookups keyed by string literals ────────────────────


def test_dictionary_lookup_with_literal_key(tmp_path: Path) -> None:
    findings = scan(tmp_path, 'def f(text):\n    return RESPONSES["hi"]\n')
    assert "WHD-005" in rule_ids(findings)


def test_dictionary_write_is_not_a_lookup(tmp_path: Path) -> None:
    findings = scan(tmp_path, 'def f():\n    RESPONSES["hi"] = "x"\n')
    assert "WHD-005" not in rule_ids(findings)


# ── WHD-006: nested conditions with and without an else branch ──────────────


def test_deep_nesting_with_else_is_reported(tmp_path: Path) -> None:
    source = (
        "def f(a, b, c):\n"
        "    if a:\n"
        "        if b:\n"
        "            if c:\n"
        "                return 1\n"
        "            else:\n"
        "                return 2\n"
        "    return 0\n"
    )
    findings = scan(tmp_path, source)
    assert "WHD-006" in rule_ids(findings)


def test_deep_nesting_without_else_is_reported(tmp_path: Path) -> None:
    source = (
        "def f(a, b, c):\n"
        "    if a:\n"
        "        if b:\n"
        "            if c:\n"
        "                return 1\n"
        "    return 0\n"
    )
    findings = scan(tmp_path, source)
    assert "WHD-006" in rule_ids(findings)


# ── WHD-007: literal return responses ──────────────────────────────────────


def test_return_of_list_and_tuple_literals_is_reported(tmp_path: Path) -> None:
    findings = scan(tmp_path, 'def get_response():\n    return ["hi", ("there", "friend")]\n')
    assert "WHD-007" in rule_ids(findings)


def test_bare_return_in_response_function_is_not_reported(tmp_path: Path) -> None:
    findings = scan(tmp_path, "def get_response():\n    return\n")
    assert "WHD-007" not in rule_ids(findings)


# ── WHD-008: hardcoded vocabularies, including nested collections ──────────


def test_fixed_string_comparison_on_attribute_is_ignored(tmp_path: Path) -> None:
    # Left side is an attribute, not student input, so no WHD-001 is raised.
    findings = scan(tmp_path, 'def f(obj):\n    return obj.field == "hidden"\n')
    assert "WHD-001" not in rule_ids(findings)


def test_nested_string_collection_is_a_vocabulary(tmp_path: Path) -> None:
    findings = scan(tmp_path, 'GREETINGS = [["hello", "hi"], ["goodbye", "bye"]]\n')
    assert "WHD-008" in rule_ids(findings)


# ── DataFileInspector: JSON vocabulary inside a list ───────────────────────


def test_membership_collector_recurses_into_a_nested_collection(tmp_path: Path) -> None:
    # The assignment collector must recurse: the only string is inside a nested
    # list, so the named-collection path is what triggers the finding.
    findings = scan(tmp_path, 'WORDS = [[7], "hi"]\n\n\ndef f(text):\n    return text in WORDS\n')
    assert "WHD-002" in rule_ids(findings)


def test_dict_find_string_arrays_recurses_into_list_values(tmp_path: Path) -> None:
    toml_file = tmp_path / "data.toml"
    toml_file.write_text(
        'title = "x"\nwords = ["hello", "goodbye", "maybe", "perhaps", "yes"]\n',
        encoding="utf-8",
    )
    inspector = DataFileInspector(str(tmp_path))
    findings = inspector.inspect_file(toml_file)
    assert "WHD-010" in rule_ids(findings)


def test_markdown_file_is_dispatched(tmp_path: Path) -> None:
    doc = tmp_path / "notes.md"
    doc.write_text("# Greetings\n\nhello there friend\n", encoding="utf-8")
    inspector = DataFileInspector(str(tmp_path))
    inspector.inspect_file(doc)  # exercises the ``.md`` dispatch branch
    assert inspector.problems == []


def test_json_list_of_vocabulary_terms(tmp_path: Path) -> None:
    data = tmp_path / "words.json"
    data.write_text('["hello", "goodbye", "maybe", "perhaps", "yes"]', encoding="utf-8")
    inspector = DataFileInspector(str(tmp_path))
    findings = inspector.inspect_file(data)
    assert "WHD-010" in rule_ids(findings)


def test_json_list_of_identifiers_is_not_vocabulary(tmp_path: Path) -> None:
    data = tmp_path / "config.json"
    data.write_text(
        '["RegisterDefaults", "AlphaFeature", "BetaFeature", "GammaFlag", "DeltaMode"]',
        encoding="utf-8",
    )
    inspector = DataFileInspector(str(tmp_path))
    findings = inspector.inspect_file(data)
    assert "WHD-010" not in rule_ids(findings)


def test_elif_test_is_a_plain_name(tmp_path: Path) -> None:
    # Three branches with only one string comparison: the chain counter must
    # still add the elif's (zero) comparisons and iterate the whole chain.
    source = (
        "def f(text, flag, other):\n"
        '    if text == "a":\n'
        "        return 1\n"
        "    elif flag:\n"
        "        return 2\n"
        "    elif other:\n"
        "        return 3\n"
    )
    findings = scan(tmp_path, source)
    assert "WHD-003" not in rule_ids(findings)


# ── Additional decision outcomes ────────────────────────────────────────────


def test_chained_comparison_is_ignored_by_fixed_string_rule(tmp_path: Path) -> None:
    findings = scan(tmp_path, 'def f(text):\n    if text == "a" == "b":\n        return 1\n')
    assert "WHD-001" not in rule_ids(findings)


def test_membership_against_nested_literal_collection(tmp_path: Path) -> None:
    # The first element is a nested collection without a string (returns False);
    # the loop then continues to a later string element and returns True.
    findings = scan(tmp_path, 'def f(text):\n    return text in [[7], "hi"]\n')
    assert "WHD-002" in rule_ids(findings)


def test_membership_against_mixed_named_collection(tmp_path: Path) -> None:
    findings = scan(
        tmp_path,
        'WORDS = ["hi", ("nested", "tuple"), 7]\n\n\ndef f(text):\n    return text in WORDS\n',
    )
    assert "WHD-002" in rule_ids(findings)


def test_regex_with_non_string_literal_argument_is_ignored(tmp_path: Path) -> None:
    findings = scan(tmp_path, "import re\n\ndef f(text):\n    return re.match(123, text)\n")
    assert "WHD-004" not in rule_ids(findings)


def test_regex_with_attribute_pattern_is_ignored(tmp_path: Path) -> None:
    findings = scan(
        tmp_path, "import re\n\ndef f(obj, text):\n    return re.match(obj.pattern, text)\n"
    )
    assert "WHD-004" not in rule_ids(findings)


def test_regex_with_unknown_name_pattern_is_ignored(tmp_path: Path) -> None:
    findings = scan(tmp_path, "import re\n\ndef f(text):\n    return re.match(UNKNOWN, text)\n")
    assert "WHD-004" not in rule_ids(findings)


def test_dictionary_lookup_with_non_string_key_is_ignored(tmp_path: Path) -> None:
    findings = scan(tmp_path, "def f():\n    return response_map[0]\n")
    assert "WHD-005" not in rule_ids(findings)


def test_vocabulary_with_non_string_member_is_still_reported(tmp_path: Path) -> None:
    findings = scan(tmp_path, 'GREETINGS = ["hello", 7, ["bye"]]\n')
    assert "WHD-008" in rule_ids(findings)


def test_unhandled_suffix_produces_no_findings(tmp_path: Path) -> None:
    data = tmp_path / "notes.txt"
    data.write_text("hello world", encoding="utf-8")
    inspector = DataFileInspector(str(tmp_path))
    assert inspector.inspect_file(data) == []
