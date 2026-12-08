class VirtualDisplayError(RuntimeError):
    """Raised when the virtual display cannot be started."""


class VncServerError(RuntimeError):
    """Raised when the VNC server is unavailable."""
