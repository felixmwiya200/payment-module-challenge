import pytest
from app.core.state_machine import (
    IStemCallbackStatus,
    InvalidStateTransitionError,
    PaymentMode,
    TransactionStatus,
    to_istem_callback_status,
    validate_transition,
)


def test_valid_gateway_transitions() -> None:
    validate_transition(
        TransactionStatus.FETCHED, TransactionStatus.INITIATED, PaymentMode.GATEWAY
    )
    validate_transition(
        TransactionStatus.INITIATED, TransactionStatus.PENDING_GATEWAY, PaymentMode.GATEWAY
    )
    validate_transition(
        TransactionStatus.PENDING_GATEWAY, TransactionStatus.SUCCESS, PaymentMode.GATEWAY
    )
    validate_transition(
        TransactionStatus.SUCCESS, TransactionStatus.REVERSED, PaymentMode.GATEWAY
    )


def test_offline_requires_maker_checker_before_success() -> None:
    # Direct jump from INITIATED to SUCCESS is illegal
    with pytest.raises(InvalidStateTransitionError):
        validate_transition(
            TransactionStatus.INITIATED,
            TransactionStatus.SUCCESS,
            PaymentMode.OFFLINE,
            checker_verified=True,
        )

    # PENDING_VERIFICATION -> SUCCESS without checker_verified=True is illegal
    with pytest.raises(InvalidStateTransitionError):
        validate_transition(
            TransactionStatus.PENDING_VERIFICATION,
            TransactionStatus.SUCCESS,
            PaymentMode.OFFLINE,
            checker_verified=False,
        )

    # Valid when PENDING_VERIFICATION and checker_verified=True
    validate_transition(
        TransactionStatus.PENDING_VERIFICATION,
        TransactionStatus.SUCCESS,
        PaymentMode.OFFLINE,
        checker_verified=True,
    )


def test_terminal_states_block_further_transitions() -> None:
    for terminal in (
        TransactionStatus.FAILED,
        TransactionStatus.CANCELLED,
        TransactionStatus.REVERSED,
    ):
        with pytest.raises(InvalidStateTransitionError):
            validate_transition(terminal, TransactionStatus.SUCCESS, PaymentMode.GATEWAY)


def test_istem_callback_status_mapping() -> None:
    assert (
        to_istem_callback_status(TransactionStatus.PENDING_GATEWAY)
        == IStemCallbackStatus.PENDING_VERIFICATION
    )
    assert (
        to_istem_callback_status(TransactionStatus.PENDING_VERIFICATION)
        == IStemCallbackStatus.PENDING_VERIFICATION
    )
    assert to_istem_callback_status(TransactionStatus.SUCCESS) == IStemCallbackStatus.SUCCESS
    assert to_istem_callback_status(TransactionStatus.FAILED) == IStemCallbackStatus.FAILED
    assert to_istem_callback_status(TransactionStatus.CANCELLED) == IStemCallbackStatus.CANCELLED
    assert to_istem_callback_status(TransactionStatus.INITIATED) is None
