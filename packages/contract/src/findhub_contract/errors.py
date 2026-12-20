"""Exceptions raised by :class:`findhub_contract.client.GatewayClient`."""

from typing import Final

UNREACHABLE_CODE: Final = "unreachable"
BAD_RESPONSE_CODE: Final = "bad_response"


class GatewayError(Exception):
    """A problem reported by the gateway, or a response the client cannot use.

    There is one class for every problem; callers switch on ``code``. ``code`` is a
    ``ProblemCode`` value from the gateway API, or one of two client-side codes the gateway
    never sends: ``"bad_response"`` (a response arrived but its body does not parse) and
    ``"unreachable"`` (no response arrived; see :class:`GatewayUnreachable`).

    Attributes:
        code: Problem code, such as ``"device_not_found"``.
        status: HTTP status of the response, or ``None`` if no response arrived.
        title: Short human-readable summary; defaults to ``code``.
        detail: Optional longer explanation.
    """

    code: str
    status: int | None
    title: str
    detail: str | None

    def __init__(
        self,
        code: str,
        *,
        status: int | None = None,
        title: str | None = None,
        detail: str | None = None,
    ) -> None:
        """Create an error with a problem code and optional details.

        Args:
            code: Problem code; also used as the message if ``title`` is not given.
            status: HTTP status of the response, if there was one.
            title: Short human-readable summary. Defaults to ``code``.
            detail: Optional longer explanation.
        """
        self.code = code
        self.status = status
        self.title = title or code
        self.detail = detail
        super().__init__(f"{code}: {self.title}" + (f" ({detail})" if detail else ""))


class GatewayUnreachable(GatewayError):
    """No usable response arrived: transport error or client-side timeout.

    Raised client-side only; the gateway never sends this code.
    """

    def __init__(self, title: str = "gateway unreachable", *, detail: str | None = None) -> None:
        """Create an unreachable error.

        Args:
            title: Short human-readable summary.
            detail: Optional longer explanation, such as the transport error text.
        """
        super().__init__(UNREACHABLE_CODE, title=title, detail=detail)
