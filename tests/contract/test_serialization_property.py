"""Contract serialization round-trip properties.

A value that validates, serializes, and re-validates must come back unchanged;
an out-of-range value must be rejected rather than silently truncated.
"""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from waxprep.contracts.models.result import OperationStatus, OperationSuccess
from waxprep.contracts.validation import dump_contract, validate_contract

pytestmark = pytest.mark.contract

# ``detail`` is bounded at 512 characters by the model itself.
DETAILS = st.text(max_size=512)


@given(detail=DETAILS)
def test_success_roundtrip_is_identity_for_valid_values(detail: str) -> None:
    value = OperationSuccess(status=OperationStatus.SUCCESS, detail=detail)
    restored = validate_contract(OperationSuccess, dump_contract(OperationSuccess, value))
    assert restored == value


@given(detail=st.just("y" * 400))
def test_serialization_then_validation_preserves_detail_exactly(detail: str) -> None:
    value = OperationSuccess(status=OperationStatus.SUCCESS, detail=detail)
    restored = validate_contract(OperationSuccess, dump_contract(OperationSuccess, value))
    assert restored.detail == detail


def test_oversized_detail_is_rejected_not_truncated() -> None:
    # 600 > max_length=512: the model must reject, never silently truncate.
    with pytest.raises(Exception):
        OperationSuccess(status=OperationStatus.SUCCESS, detail="x" * 600)
