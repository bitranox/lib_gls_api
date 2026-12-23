"""The table of operations, the retry policy and the call budget."""

from __future__ import annotations

import pytest

from lib_gls_api.adapters.call_budget import CallBudget, active_budget, call_budget
from lib_gls_api.application.operations import OPERATIONS, HttpMethod, HttpRequest, OperationRequest, RawResponse
from lib_gls_api.application.retry import RetryPolicy

pytestmark = pytest.mark.os_agnostic

WRITES = {"create_shipment", "cancel_parcel", "end_of_day", "update_parcel_weight", "reprint_parcel", "order_pickup"}


class _Clock:
    def __init__(self) -> None:
        self.time = 0.0

    def monotonic(self) -> float:
        return self.time

    def sleep(self, seconds: float) -> None:
        self.time += seconds


def test_exactly_the_six_writes_may_not_be_repeated() -> None:
    assert len(OPERATIONS) == len({spec.name for spec in OPERATIONS}) == len({(spec.method, spec.path) for spec in OPERATIONS}) == 15
    assert {spec.name for spec in OPERATIONS if not spec.repeatable} == WRITES


def test_requests_and_answers_keep_personal_data_out_of_their_repr() -> None:
    secret = b"Erika"
    shown = [
        repr(OperationRequest(OPERATIONS[0], body=secret)),
        repr(HttpRequest(HttpMethod.POST, url="https://gls.example.com", headers=(("authorization", "Erika"),), body=secret)),
        repr(RawResponse(status=400, headers={"message": "Erika"}, body=secret)),
    ]
    assert not [text for text in shown if "Erika" in text]


@pytest.mark.parametrize(("retry", "low", "high"), [(1, 0.5, 1.0), (2, 1.0, 2.0), (3, 2.0, 4.0), (6, 15.0, 30.0), (20, 15.0, 30.0)])
def test_a_wait_is_half_the_step_plus_a_share_of_the_other_half(retry: int, low: float, high: float) -> None:
    waits = [RetryPolicy(max_retries=4, backoff_base=1, backoff_cap=30, jitter=lambda share=share: share).wait(retry) for share in (0.0, 1.0)]
    assert waits == [low, high]


@pytest.mark.parametrize(("retries", "base", "cap"), [(-1, 1.0, 2.0), (1, 0.0, 2.0), (1, 3.0, 2.0)])
def test_an_impossible_retry_policy_is_refused(retries: int, base: float, cap: float) -> None:
    with pytest.raises(ValueError, match="must be"):
        RetryPolicy(max_retries=retries, backoff_base=base, backoff_cap=cap)


def test_a_budget_counts_down_and_is_active_only_inside_its_block() -> None:
    clock = _Clock()
    assert active_budget() is None
    with call_budget(clock, seconds=10.0) as budget:
        assert active_budget() is budget
        clock.sleep(4.0)
        assert budget.remaining() == 6.0
        assert (budget.allows_wait(5.9), budget.allows_wait(6.0)) == (True, False)
    assert active_budget() is None


def test_a_budget_is_a_plain_value() -> None:
    clock = _Clock()
    assert CallBudget.starting(clock, seconds=5.0) == CallBudget(clock=clock, seconds=5.0, ends_at=5.0)
