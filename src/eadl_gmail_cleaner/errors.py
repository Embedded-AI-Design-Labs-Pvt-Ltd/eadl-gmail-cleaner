"""Application errors. Messages are safe to show to users and to log."""


class EadlError(Exception):
    """Base error for expected product failures."""


class AdminConfigurationError(EadlError):
    """EADL has not finished publisher setup. Customers cannot fix this themselves."""


class ConfirmationRequired(EadlError):
    """A destructive or upload action was requested without explicit confirmation."""


class AccountLimitError(EadlError):
    """The ten-account limit was reached."""


class NeedsReconnect(EadlError):
    """The Google grant is missing or expired and must be renewed by the user."""


class MessageGone(EadlError):
    """Gmail has no message with this id. It was already permanently deleted."""


class ArchiveNotVerified(EadlError):
    """Trash was blocked because a requested archive is not uploaded and verified."""


class AlreadyRestored(EadlError):
    """The archive object was already restored."""


class SubscriptionRequired(EadlError):
    """Cloud upload needs an active paid entitlement."""


class SecureStorageError(EadlError):
    """The operating system credential store refused the token operation."""


class ChecksumMismatch(EadlError):
    """Bytes on disk or in cloud storage do not match the SHA-256 recorded at archive time."""


class IsolationError(EadlError):
    """An operation tried to use another account's messages or archives."""


class PricingUnavailable(EadlError):
    """The administrator cost catalog is missing, so a customer price cannot be calculated."""


class PaymentDeclined(EadlError):
    """The payment provider declined or was not authorized."""
