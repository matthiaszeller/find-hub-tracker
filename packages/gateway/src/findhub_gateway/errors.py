"""Gateway-side problem errors."""

from findhub_contract import ProblemCode

AUTH_REQUIRED_DETAIL = "Run findhub-auth on the host, then restart the gateway"

_DEFAULT_TITLES: dict[ProblemCode, str] = {
    ProblemCode.UNAUTHORIZED: "Missing or invalid bearer token",
    ProblemCode.DEVICE_NOT_FOUND: "Unknown device",
    ProblemCode.INVALID_REQUEST: "Invalid request",
    ProblemCode.UPSTREAM_ERROR: "Google returned an error",
    ProblemCode.AUTH_REQUIRED: "Google credentials need attention",
    ProblemCode.PUSH_UNAVAILABLE: "Push listener unavailable",
    ProblemCode.LOCATE_TIMEOUT: "No location reply in time",
    ProblemCode.DECRYPT_FAILED: "Could not decrypt the reply",
    ProblemCode.INTERNAL_ERROR: "Internal error",
}


class ProblemError(Exception):
    """An error that maps to one problem code of the API."""

    def __init__(self, code: ProblemCode, detail: str | None = None, *, title: str | None = None):
        super().__init__(detail or code.value)
        self.code = code
        self.detail = detail
        self.title = title or _DEFAULT_TITLES[code]


def locate_timeout(waited_s: float, detail: str) -> ProblemError:
    """The ``locate_timeout`` problem for a locate that got no reply within ``waited_s``."""
    return ProblemError(
        ProblemCode.LOCATE_TIMEOUT, detail, title=f"No location reply within {waited_s:g} s"
    )
