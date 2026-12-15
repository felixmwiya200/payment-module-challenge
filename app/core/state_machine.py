from enum import StrEnum


class PaymentMode(StrEnum):
    ONLINE_GATEWAY = "ONLINE_GATEWAY"
    GRANT_LEDGER = "GRANT_LEDGER"
    OFFLINE_BANK = "OFFLINE_BANK"


class TransactionStatus(StrEnum):
    FETCHED = "FETCHED"
    INITIATED = "INITIATED"
    PENDING_GATEWAY = "PENDING_GATEWAY"
    PENDING_CHECKER = "PENDING_CHECKER"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    REVERSED = "REVERSED"


class InvalidStateTransitionError(ValueError):
    """Raised when an operation attempts an illegal payment status jump."""


ALLOWED_TRANSITIONS: dict[TransactionStatus, set[TransactionStatus]] = {
    TransactionStatus.FETCHED: {TransactionStatus.INITIATED},
    TransactionStatus.INITIATED: {
        TransactionStatus.PENDING_GATEWAY,
        TransactionStatus.PENDING_CHECKER,
        TransactionStatus.SUCCESS,
        TransactionStatus.FAILED,
    },
    TransactionStatus.PENDING_GATEWAY: {
        TransactionStatus.SUCCESS,
        TransactionStatus.FAILED,
    },
    TransactionStatus.PENDING_CHECKER: {
        TransactionStatus.SUCCESS,
        TransactionStatus.FAILED,
    },
    TransactionStatus.SUCCESS: {
        TransactionStatus.REVERSED,
    },
    TransactionStatus.FAILED: set(),
    TransactionStatus.REVERSED: set(),
}


def validate_transition(
    current: TransactionStatus,
    target: TransactionStatus,
    mode: PaymentMode,
    checker_verified: bool = False,
) -> None:
    if target not in ALLOWED_TRANSITIONS[current]:
        raise InvalidStateTransitionError(
            f"Illegal transition from {current.value} to {target.value}"
        )

    if mode == PaymentMode.OFFLINE_BANK and target == TransactionStatus.SUCCESS:
        if current != TransactionStatus.PENDING_CHECKER or not checker_verified:
            raise InvalidStateTransitionError(
                "OFFLINE_BANK transactions require Maker-Checker approval before SUCCESS"
            )
