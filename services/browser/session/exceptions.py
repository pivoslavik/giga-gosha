class SessionError(RuntimeError):
    """Base error for browser sessions."""


class SessionClosedError(SessionError):
    """Raised when an operation requires an active session."""


class NoSavedSessionError(SessionError):
    """Raised when saved authentication is unavailable."""


class AuthenticationRequiredError(SessionError):
    """Raised when authentication has not been confirmed."""
