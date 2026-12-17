from enum import StrEnum


class PaymentMode(StrEnum):
    GATEWAY = "GATEWAY"
    OFFLINE = "OFFLINE"
    ZERO_PAYMENT = "ZERO_PAYMENT"


class OfflinePaymentMethod(StrEnum):
    NEFT_RTGS = "NEFT_RTGS"
    DEMAND_DRAFT = "DEMAND_DRAFT"
    PURCHASE_ORDER = "PURCHASE_ORDER"
    CREDIT_NOTE = "CREDIT_NOTE"


class IStemCallbackStatus(StrEnum):
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    PENDING_VERIFICATION = "PENDING_VERIFICATION"
    CANCELLED = "CANCELLED"


class TransactionStatus(StrEnum):
    FETCHED = "FETCHED"
    INITIATED = "INITIATED"
    PENDING_GATEWAY = "PENDING_GATEWAY"
    PENDING_VERIFICATION = "PENDING_VERIFICATION"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    REVERSED = "REVERSED"


class InvalidStateTransitionError(ValueError):
    """Raised when an operation attempts an illegal payment status jump."""


ALLOWED_TRANSITIONS: dict[TransactionStatus, set[TransactionStatus]] = {
    TransactionStatus.FETCHED: {TransactionStatus.INITIATED},
    TransactionStatus.INITIATED: {
        TransactionStatus.PENDING_GATEWAY,
        TransactionStatus.PENDING_VERIFICATION,
        TransactionStatus.SUCCESS,
        TransactionStatus.FAILED,
        TransactionStatus.CANCELLED,
    },
    TransactionStatus.PENDING_GATEWAY: {
        TransactionStatus.SUCCESS,
        TransactionStatus.FAILED,
        TransactionStatus.CANCELLED,
    },
    TransactionStatus.PENDING_VERIFICATION: {
        TransactionStatus.SUCCESS,
        TransactionStatus.FAILED,
        TransactionStatus.CANCELLED,
    },
    TransactionStatus.SUCCESS: {
        TransactionStatus.REVERSED,
    },
    TransactionStatus.FAILED: set(),
    TransactionStatus.CANCELLED: set(),
    TransactionStatus.REVERSED: set(),
}


def to_istem_callback_status(status: TransactionStatus) -> IStemCallbackStatus | None:
    """Map internal transaction state to approved I-STEM stat_pmt values."""
    mapping: dict[TransactionStatus, IStemCallbackStatus] = {
        TransactionStatus.PENDING_GATEWAY: IStemCallbackStatus.PENDING_VERIFICATION,
        TransactionStatus.PENDING_VERIFICATION: IStemCallbackStatus.PENDING_VERIFICATION,
        TransactionStatus.SUCCESS: IStemCallbackStatus.SUCCESS,
        TransactionStatus.FAILED: IStemCallbackStatus.FAILED,
        TransactionStatus.CANCELLED: IStemCallbackStatus.CANCELLED,
    }
    return mapping.get(status)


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

    if (
        mode == PaymentMode.OFFLINE
        and target == TransactionStatus.SUCCESS
        and (current != TransactionStatus.PENDING_VERIFICATION or not checker_verified)
    ):
        raise InvalidStateTransitionError(
            "OFFLINE transactions require Maker-Checker approval before SUCCESS"
        )
