"""Exceptions the tracker reports to its operator."""


class TrackerError(Exception):
    """A problem the operator can fix; the CLI prints it and exits non-zero."""


class DatabaseMissing(TrackerError):
    """A read-only command found no database: only ``run`` creates one."""


class UnsupportedDatabaseUrl(TrackerError):
    """``DATABASE_URL`` is not a SQLite URL."""


class NotificationFailed(Exception):
    """A notifier could not deliver a notification; the cycle logs it and carries on."""
