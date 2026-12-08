class SessionError(RuntimeError):
    """Base error for external account state."""


class NoSavedSessionError(SessionError):
    """Saved authentication is unavailable."""
