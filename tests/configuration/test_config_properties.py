"""Phase 3 — configuration validation properties (spec §7.1).

The settings model is the one place a malformed deployment can be stopped
before it starts. These properties state the *bounds contract*, not the
implementation: whatever value is supplied, the resulting setting is either
rejected or within the documented range, and normalisation is idempotent.
"""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from waxprep.config import Settings

pytestmark = pytest.mark.configuration


def build(**overrides: object) -> Settings:
    """Construct settings from an explicit, isolated environment."""
    base: dict[str, object] = {
        "environment": "development",
        "host": "0.0.0.0",
        "port": 8000,
        "log_level": "INFO",
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


@given(port=st.integers())
def test_a_port_is_accepted_only_within_the_registered_range(port: int) -> None:
    if 1 <= port <= 65535:
        assert build(port=port).port == port
    else:
        with pytest.raises(ValidationError, match="port must be between 1 and 65535"):
            build(port=port)


@given(host=st.text())
def test_a_blank_host_is_always_rejected(host: str) -> None:
    if host.strip():
        assert build(host=host).host == host.strip()
    else:
        with pytest.raises(ValidationError, match="host must be a non-empty string"):
            build(host=host)


@given(raw=st.text(max_size=20))
def test_log_level_normalisation_is_idempotent(raw: str) -> None:
    # Whatever is accepted, normalising it twice must change nothing further.
    try:
        normalised = build(log_level=raw).log_level.value
    except ValidationError:
        return
    rebuilt = build(log_level=normalised).log_level.value
    assert rebuilt == normalised


@given(ratio=st.floats(allow_nan=False))
def test_sample_ratio_is_accepted_only_within_the_unit_interval(ratio: float) -> None:
    if 0.0 <= ratio <= 1.0:
        assert build(telemetry_sample_ratio=ratio).telemetry_sample_ratio == ratio
    else:
        with pytest.raises(ValidationError, match="telemetry_sample_ratio must be between"):
            build(telemetry_sample_ratio=ratio)


@given(ratio=st.sampled_from([float("nan"), float("inf"), float("-inf")]))
def test_a_nan_or_infinite_sample_ratio_is_never_accepted(ratio: float) -> None:
    with pytest.raises(ValidationError):
        build(telemetry_sample_ratio=ratio)
