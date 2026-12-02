"""Contract serialization round-trip properties.

A valid value survives serialize→validate unchanged; an out-of-range value is
rejected rather than silently truncated, and ``dump_contract`` enforces the
outgoing size limit itself.
"""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from waxprep.contracts.errors import ContractSerializationError
from waxprep.contracts.models.result import OperationStatus, OperationSuccess
from waxprep.contracts.validation import ValidationLimits, dump_contract, validate_contract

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


def test_oversized_detail_is_rejected_by_the_model() -> None:
    # 600 > max_length=512: the model rejects, never silently truncates.
    with pytest.raises(ValidationError):
        OperationSuccess(status=OperationStatus.SUCCESS, detail="x" * 600)


def test_dump_contract_rejects_a_payload_over_the_limit() -> None:
    # The serializer itself enforces the outgoing size limit — distinct from the
    # model's field validation above.
    value = OperationSuccess(status=OperationStatus.SUCCESS, detail="y" * 400)
    with pytest.raises(ContractSerializationError):
        dump_contract(OperationSuccess, value, limits=ValidationLimits(max_payload_bytes=10))
