"""Stage 12 — redaction and secret-safety tests.

Every assertion inspects the *final* output rather than trusting a helper.
Synthetic sentinel values only; no real credential appears in this file.
"""

import pytest

from waxprep.secrets.redaction import (
    MAX_ITEMS,
    REDACTED,
    is_sensitive_key,
    redact,
    redact_text,
)

pytestmark = pytest.mark.unit

SENTINEL = "SENTINEL-do-not-leak-9f3a1c"


class TestSensitiveKeys:
    @pytest.mark.parametrize(
        "key",
        [
            "password",
            "PASSWORD",
            "api_key",
            "x-api-key",
            "client_secret",
            "db_password",
            "Authorization",
            "refresh_token",
            "private_key",
        ],
    )
    def test_known_sensitive_keys_detected(self, key):
        assert is_sensitive_key(key) is True

    @pytest.mark.parametrize("key", ["username", "path", "port", "event", "level"])
    def test_ordinary_keys_not_flagged(self, key):
        """Over-redaction destroys diagnostics, so ordinary keys must pass."""
        assert is_sensitive_key(key) is False

    def test_separator_normalised_exact_match(self):
        """`api-key` is not a literal key but normalises onto one."""
        assert is_sensitive_key("api-key") is True
        assert is_sensitive_key("Set-Cookie") is True
        assert is_sensitive_key("set-cookie") is True

    @pytest.mark.parametrize("header", ["Set-Cookie", "set-cookie", "SET-COOKIE"])
    def test_cookie_header_values_are_redacted(self, header):
        assert redact({header: SENTINEL, "status": "ok"}) == {
            header: REDACTED,
            "status": "ok",
        }

    def test_separator_normalised_fragment_match(self):
        """A fragment match must survive hyphen/space normalisation."""
        assert is_sensitive_key("x api key") is True
        assert is_sensitive_key("my-private-key") is True

    def test_non_string_keys_are_safe(self):
        assert is_sensitive_key(123) is False
        assert is_sensitive_key(None) is False


class TestTextRedaction:
    def test_bearer_token(self):
        out = redact_text(f"Authorization: Bearer {SENTINEL}123456")
        assert SENTINEL not in out
        assert REDACTED in out

    @pytest.mark.parametrize("scheme", ["Bearer", "Basic"])
    @pytest.mark.parametrize("visible_length", range(1, 9))
    def test_truncated_auth_token_never_leaks_prefix(self, scheme, visible_length):
        credential = "SYNTHETICSECRET" * 3
        prefix = "x" * (8192 - len(scheme) - 2 - visible_length) + " "
        out = redact_text(prefix + scheme + " " + credential)
        assert credential[:visible_length] not in out
        assert out.endswith(scheme + " " + REDACTED)

    @pytest.mark.parametrize(
        "header",
        (
            f"Authorization: Token {SENTINEL}",
            f"authorization: {SENTINEL}",
            f"Authorization={SENTINEL}",
        ),
    )
    def test_non_bearer_authorization_header_values_are_scrubbed(self, header):
        assert SENTINEL not in redact_text(header)
        assert REDACTED in redact_text(header)

    def test_non_dict_mapping_values_are_scrubbed(self):
        from types import MappingProxyType

        result = redact(MappingProxyType({"password": SENTINEL, "safe": "visible"}))
        assert result == {"password": REDACTED, "safe": "visible"}

    def test_sequence_limit_does_not_consume_the_entire_input(self):
        class CountingList(list):
            consumed = 0

            def __iter__(self):
                for item in super().__iter__():
                    self.consumed += 1
                    yield item

        values = CountingList(range(MAX_ITEMS + 10))
        result = redact(values)
        assert len(result) == MAX_ITEMS
        assert values.consumed == MAX_ITEMS

    def test_url_credentials(self):
        out = redact_text("postgresql://admin:s3cretpw@db.internal:5432/wax")
        assert "s3cretpw" not in out
        assert "db.internal" in out, "host must survive so the log stays useful"

    @pytest.mark.parametrize("visible_length", [1, 5, 25, 100])
    def test_truncated_url_credentials_never_leak_before_at(self, visible_length):
        credential = "SYNTHETICSECRET" * 20
        authority = "postgresql://user:"
        prefix = "x " * ((8192 - len(authority) - visible_length) // 2)
        prefix += " " * (8192 - len(prefix) - len(authority) - visible_length)
        out = redact_text(prefix + authority + credential + "@example.invalid/db")
        assert credential[:visible_length] not in out
        assert out.endswith("postgresql://" + REDACTED)

    def test_truncated_host_port_is_conservatively_redacted(self):
        authority = "https://example.invalid:8080"
        prefix = "x " * ((8192 - len(authority)) // 2)
        prefix += " " * (8192 - len(prefix) - len(authority))
        assert redact_text(prefix + authority + "/path").endswith("https://" + REDACTED)

    def test_multiple_complete_urls_and_truncated_authority(self):
        first = "https://u:firstSynthetic@one.invalid/ok"
        second = "http://u:secondSynthetic@two.invalid/x"
        prefix = first + " " + second + " "
        tail = "postgresql://user:thirdSynthetic"
        prefix += "z " * ((8192 - len(prefix) - len(tail)) // 2)
        prefix += " " * (8192 - len(prefix) - len(tail))
        out = redact_text(prefix + tail + "More@example.invalid/db")
        for secret in ("firstSynthetic", "secondSynthetic", "thirdSynthetic"):
            assert secret not in out
        assert "one.invalid/ok" in out
        assert "two.invalid/x" in out
        assert out.endswith("postgresql://" + REDACTED)

    def test_normal_urls_and_text_remain_useful(self):
        value = "https://example.invalid:8080/path?status=ready HTTP 200"
        assert redact_text(value) == value
        assert redact_text("Basic architecture overview") == "Basic " + REDACTED + " overview"

    @pytest.mark.parametrize("visible_length", [1, 7, 17])
    def test_pem_containing_url_at_truncation_is_still_wholly_redacted(self, visible_length):
        header = "-----BEGIN PRIVATE KEY-----\n"
        tail = "postgresql://user:" + "SYNTHETICSECRET"[:visible_length]
        prefix = "x" * (8192 - len(header) - len(tail))
        out = redact_text(prefix + header + tail + "more@example.invalid/end")
        assert out == prefix + REDACTED

    def test_redaction_is_safe_on_second_pass_at_boundary(self):
        text = "x" * 8178 + " Bearer " + "SYNTHETICSECRET" * 3
        once = redact_text(text)
        twice = redact_text(once)
        assert "SYNTH" not in once
        assert "SYNTH" not in twice

    def test_key_value_assignment(self):
        out = redact_text(f"api_key={SENTINEL}")
        assert SENTINEL not in out

    def test_pem_block(self):
        pem = f"-----BEGIN RSA PRIVATE KEY-----\n{SENTINEL}\n-----END RSA PRIVATE KEY-----"
        out = redact_text(pem)
        assert SENTINEL not in out
        assert "BEGIN RSA PRIVATE KEY" not in out

    @pytest.mark.parametrize("kind", ["PRIVATE KEY", "RSA PRIVATE KEY", "EC PRIVATE KEY"])
    def test_incomplete_pem_never_leaks_body(self, kind):
        text = f"before -----BEGIN {kind}-----\n{SENTINEL}\n" + "A" * 9000
        out = redact_text(text)
        assert out == f"before {REDACTED}"
        assert SENTINEL not in out

    @pytest.mark.parametrize("prefix_length", [0, 100, 8100])
    def test_closing_marker_beyond_limit_redacts_visible_pem_body(self, prefix_length):
        text = (
            "x" * prefix_length
            + f"-----BEGIN PRIVATE KEY-----\n{SENTINEL}\n"
            + "A" * 9000
            + "\n-----END PRIVATE KEY----- safe tail"
        )
        assert redact_text(text) == "x" * prefix_length + REDACTED

    def test_complete_pem_preserves_following_safe_text(self):
        text = f"before -----BEGIN PRIVATE KEY-----\n{SENTINEL}\n-----END PRIVATE KEY----- after"
        assert redact_text(text) == f"before {REDACTED} after"

    def test_pem_missing_end_marker_fails_closed(self):
        out = redact_text(f"before -----BEGIN PRIVATE KEY-----\n{SENTINEL}\nno end")
        assert out == f"before {REDACTED}"

    def test_provider_token_shapes(self):
        for token in ("ghp_0123456789abcdefghijABCDEFGHIJ", "AKIAIOSFODNN7EXAMPLE"):
            assert token not in redact_text(f"found {token} here")

    def test_empty_and_plain_text_untouched(self):
        assert redact_text("") == ""
        assert redact_text("plain message") == "plain message"


class TestStructuralRedaction:
    def test_sensitive_key_value_replaced(self):
        out = redact({"password": SENTINEL, "user": "alice"})
        assert out == {"password": REDACTED, "user": "alice"}

    def test_nested_containers(self):
        payload = {"outer": {"inner": [{"api_key": SENTINEL}]}}
        assert SENTINEL not in repr(redact(payload))

    def test_secret_inside_string_value(self):
        out = redact({"msg": f"token={SENTINEL}"})
        assert SENTINEL not in str(out)

    def test_scalars_preserved(self):
        assert redact(5) == 5
        assert redact(True) is True
        assert redact(None) is None
        assert redact(1.5) == 1.5

    def test_bytes_are_never_emitted(self):
        """A bytes payload could be a key file; it is replaced outright."""
        assert redact(b"secret-bytes") == REDACTED

    def test_tuple_preserves_type(self):
        out = redact((1, "a"))
        assert isinstance(out, tuple)

    def test_unknown_object_repr_is_scrubbed(self):
        class Credentials:
            def __repr__(self):
                return f"Credentials(token={SENTINEL})"

        assert SENTINEL not in str(redact(Credentials()))

    def test_depth_budget_stops_recursion(self):
        deep: dict = {}
        cursor = deep
        for _ in range(20):
            cursor["next"] = {}
            cursor = cursor["next"]
        assert redact(deep) is not None

    def test_item_budget_truncates(self):
        big = {f"k{i}": i for i in range(MAX_ITEMS + 50)}
        assert len(redact(big)) <= MAX_ITEMS

    def test_unrelated_values_survive(self):
        out = redact({"event": "startup", "port": 8000, "path": "/health"})
        assert out == {"event": "startup", "port": 8000, "path": "/health"}
