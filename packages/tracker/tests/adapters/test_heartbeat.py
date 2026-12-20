import httpx

from findhub_tracker.adapters.heartbeat import Heartbeat


async def test_ping_ok_and_fail_urls() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        hb = Heartbeat("https://hc.example/abc/", client)
        await hb.ping(ok=True)
        await hb.ping(ok=False)
    assert seen == ["https://hc.example/abc", "https://hc.example/abc/fail"]


async def test_transport_error_is_swallowed(caplog: object) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await Heartbeat("https://hc.example/secret", client).ping(ok=False)


async def test_http_error_status_is_swallowed() -> None:
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(500))
    ) as client:
        await Heartbeat("https://hc.example/abc", client).ping(ok=True)
