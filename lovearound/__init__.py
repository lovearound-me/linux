"""Love Around for Linux."""
from .deps import TYPELIBS

# Set before any module imports from gi.repository. A missing gi or typelib is
# kept, not raised: app.main() logs it and says so in a dialog.
STARTUP_ERROR = None
try:
    import gi
    for namespace, version in TYPELIBS:
        gi.require_version(namespace, version)
except (ImportError, ValueError) as error:
    STARTUP_ERROR = error
