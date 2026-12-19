"""Optional end-to-end test on a disposable Clawprint server and simulated H2C."""

import asyncio
import os
import secrets
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit, urlunsplit

import aiohttp
import av
import pytest

from custom_components.clawprint.camera import VideoSource
from custom_components.clawprint.client import Connection, Offline, Unauthorized, parse_code


def decode(url):
    with av.open(url, timeout=(12, 7)) as container:
        frame = next(container.decode(video=0))
        return frame.width, frame.height


@pytest.mark.skipif(not os.getenv("CLAWPRINT_SERVER_SOURCE"), reason="optional Docker fixture")
async def test_server(monkeypatch):
    root = Path(os.environ["CLAWPRINT_SERVER_SOURCE"])
    monkeypatch.syspath_prepend(str(root / "Tests" / "Smoke"))
    from test_stack import ENV, compose, operator

    ENV["CLAWPRINT_CAMERA_MODE"] = "always"
    ENV["CLAWPRINT_RELAY"] = "0"

    def counts():
        return [
            int(n)
            for n in compose("exec", "-T", "fixture", "cat", "/tmp/connection-counts").split()
        ]

    try:
        compose(
            "run", "--rm", "--no-deps", "-T", "server", "init", data=secrets.token_hex(4).encode()
        )
        compose("up", "-d", "--wait", "--wait-timeout", "90")
        doc = parse_code(operator("homeassistant", "test").decode())
        client = Connection(doc)
        async with aiohttp.ClientSession() as session:
            # Leave the feed unobserved for longer than the on-demand idle window.
            await asyncio.sleep(13)
            assert counts() == [1, 1, 1]
            status = await client.status(session)
            assert status["online"] and status["camera"]
            assert len(status["units"]) == 2 and "jobName" not in status
            bad = Connection(doc | {"pin": "0" * 64})
            with pytest.raises(Offline):
                await bad.status(session)
            print("PASS pinned HTTPS, wrong certificate rejection and warm idle stream")
            assert (await client.still(session)).startswith(b"\xff\xd8")
            proxy = VideoSource(
                SimpleNamespace(
                    coordinator=SimpleNamespace(client=client, session=session),
                    accessible=True,
                    printer_id=None,
                    data={"camera": True, "online": False},
                )
            )
            try:
                url = await proxy.source()
                assert await proxy.source() == url
                parts = urlsplit(url)
                assert parts.hostname == "127.0.0.1"
                async with session.get(urlunsplit(parts._replace(query=""))) as denied:
                    assert denied.status == 403
                w, h = await asyncio.to_thread(decode, url)
                assert w > 0 and h > 0
                assert counts() == [1, 1, 1]
                print(
                    "PASS one shared video source, still, loopback access checks and PyAV decode",
                    w,
                    h,
                )
                operator("viewers", "revoke", "ha-test")
                with pytest.raises(Unauthorized):
                    await client.status(session)
                async with session.get(url) as gone:
                    assert gone.status == 502
            finally:
                await proxy.close()
            assert await proxy.source() is None
            print("PASS revoke and unload")
    finally:
        compose("down", "--volumes", "--timeout", "5")


@pytest.mark.skipif(not os.getenv("CLAWPRINT_SERVER_SOURCE"), reason="optional Docker fixture")
async def test_twin(monkeypatch):
    root = Path(os.environ["CLAWPRINT_SERVER_SOURCE"])
    if not (root / "Tests/Smoke/test_multiple.py").exists():
        pytest.skip("single-printer server")
    monkeypatch.syspath_prepend(str(root / "Tests/Smoke"))
    import test_multiple as twin
    import test_stack as t

    try:
        a, b, *_ = await asyncio.to_thread(twin.boot)
        doc = parse_code(t.operator("homeassistant", "twin").decode())
        client = Connection(doc)
        async with aiohttp.ClientSession() as session:
            original = await client.installation(session)
            assert set(original["printers"]) == {"original"} and original["original"] == a
            t.operator("printers", "grant", b, "ha-twin")
            directory = await client.installation(session, original["instance"], a)
            assert set(directory["printers"]) == {"original", b}
            assert directory["printers"][b]["units"][0]["humidity"] == 39
            assert directory["printers"]["original"]["units"][0]["humidity"] == 17
            streams = []
            try:
                for pid in (a, b):
                    source = VideoSource(
                        SimpleNamespace(
                            coordinator=SimpleNamespace(client=client, session=session),
                            accessible=True,
                            printer_id=pid,
                            data={"camera": True, "online": True},
                        )
                    )
                    streams.append(source)
                urls = await asyncio.gather(*(p.source() for p in streams))
                sizes = await asyncio.gather(*(asyncio.to_thread(decode, u) for u in urls))
                assert sizes == [(640, 360), (352, 288)]
                t.operator("printers", "revoke", b, "ha-twin")
                with pytest.raises(Offline):
                    await client.still(session, b)
                assert (await client.still(session, a)).startswith(b"\xff\xd8")
                assert set((await client.installation(session))["printers"]) == {"original"}
            finally:
                await asyncio.gather(*(p.close() for p in streams))
    finally:
        t.compose("down", "--volumes", "--timeout", "5")


@pytest.mark.skipif(not os.getenv("CLAWPRINT_SERVER_SOURCE"), reason="optional Docker fixture")
async def test_mixed_models(monkeypatch):
    root = Path(os.environ["CLAWPRINT_SERVER_SOURCE"])
    if not (root / "Tests/Smoke/test_models.py").exists():
        pytest.skip("requires the mixed-model preview")
    monkeypatch.syspath_prepend(str(root / "Tests" / "Smoke"))
    import test_models as models
    import test_stack as t

    cleanup = ExitStack()
    try:
        a, b, *_ = await asyncio.to_thread(cleanup.enter_context, models.mixed())
        doc = parse_code(t.operator("homeassistant", "mixed").decode())
        t.operator("printers", "grant", b, "ha-mixed")
        client = Connection(doc)
        async with aiohttp.ClientSession() as session:
            result = await client.installation(session)
            assert result["original"] == a
            assert not result["printers"]["original"]["framesOnly"]
            printer = result["printers"][b]
            assert printer["framesOnly"] and printer["online"]
            (unit,) = printer["units"]
            assert unit["humidityLevel"] == 3 and "humidity" not in unit
            assert not unit["canDry"]
            assert (await client.still(session, b)).startswith(b"\xff\xd8")
            source = VideoSource(
                SimpleNamespace(
                    coordinator=SimpleNamespace(client=client, session=session),
                    accessible=True,
                    printer_id=b,
                    data=printer,
                )
            )
            assert not source.current
            assert await source.source() is None
    finally:
        await asyncio.to_thread(cleanup.close)
