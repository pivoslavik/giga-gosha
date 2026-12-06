class BrowserNotStartedError(RuntimeError):
    """Raised when an operation requires a running browser."""


class UnsupportedPlatformError(ValueError):
    """Raised when browser navigation does not support a platform."""
