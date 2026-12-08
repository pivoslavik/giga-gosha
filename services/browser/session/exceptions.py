from packages.external_sessions.exceptions import NoSavedSessionError, SessionError


class SessionClosedError(SessionError):
    """Raised when an operation requires an active session."""


class AuthenticationRequiredError(SessionError):
    """Raised when authentication has not been confirmed."""


class LeaseLostError(SessionError):
    """The worker no longer owns its job."""
