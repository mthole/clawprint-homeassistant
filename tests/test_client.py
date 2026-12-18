"""Trust, API boundaries and snapshot validation."""

import base64
import json
from uuid import uuid4

import aiohttp
import pytest

from custom_components.clawprint.client import (
    Connection,
    InvalidResponse,
    parse_code,
    permitted,
    validate,
    validate_directory,
    video_path,
)

DOC = {"origin": "https://192.0.2.11:8443", "name": "pi", "key": "b" * 64, "pin": "a" * 64}
ID = str(uuid4())
STATUS = {
    "instance": ID,
    "name": "Test",
    "schema": 1,
    "online": False,
    "camera": True,
    "units": [],
    "events": [],
}


def code(doc=DOC):
    return "clawprint:ha1:" + base64.urlsafe_b64encode(json.dumps(doc).encode()).decode()


def test_code_and_identity():
    assert parse_code("  " + code() + "\n") == DOC
    connection = Connection(parse_code(code()))
    assert isinstance(connection.tls, aiohttp.Fingerprint)
    assert DOC["key"] not in repr(connection)
    assert validate(STATUS, ID)["instance"] == ID
    with pytest.raises(InvalidResponse):
        validate(STATUS, str(uuid4()))


@pytest.mark.parametrize(
    "value",
    [
        "http://example.com",
        "http://localhost",
        "https://user:pass@example.com",
        "https://printer.local/?x=1",
        "https://x.com/private",
        "https://bad:123456",
        "https://x.com#anchor",
        "https://x.com@host",
        "https://x.com\nattack",
    ],
)
def test_reject_non_origins(value):
    with pytest.raises(ValueError):
        parse_code(code(DOC | {"origin": value}))


@pytest.mark.parametrize(
    "bad",
    [
        "clawprint:v1:fake",
        "clawprint:ha1:@@",
        "x" * 20000,
        code(DOC | {"pin": None}),
        code(DOC | {"key": "bad"}),
        code(DOC | {"ca": "bad"}),
        code(DOC | {"name": "a.b"}),
        code([]),
        code({"name": "test"}),
    ],
)
def test_invalid_credential(bad):
    with pytest.raises(ValueError):
        parse_code(bad)


@pytest.mark.parametrize(
    "bad",
    [
        None,
        {},
        [],
        STATUS | {"schema": 2},
        STATUS | {"events": [{}]},
        STATUS | {"events": {}},
        STATUS | {"units": "invalid"},
        STATUS | {"units": [{"id": 7, "spools": [{"key": "0:0"}]}]},
        STATUS | {"online": "true"},
        STATUS | {"policy": {"synced": 1}},
        STATUS | {"supply": {"status": "enough", "bays": "invalid"}},
    ],
)
def test_malformed_data(bad):
    with pytest.raises(InvalidResponse):
        validate(bad, None)


def test_registry_identity_and_video_paths():
    a, b = str(uuid4()), str(uuid4())
    original = {"id": a, "legacy": True, "label": "Lab"}
    other = {"id": b, "legacy": False, "label": "Lab"}
    doc = {"instance": ID, "printers": [other, original]}
    assert validate_directory(doc, ID, a)[2] == a
    for items in (
        [other, other],
        [original, dict(other, legacy=True)],
        [dict(other, legacy=True)],
        [dict(original, legacy=False)],
        [dict(other, id="bad")],
        [dict(other, id=b.upper())],
    ):
        with pytest.raises(InvalidResponse):
            validate_directory(doc | {"printers": items}, ID, a)
    with pytest.raises(InvalidResponse):
        validate(STATUS | {"printerID": b}, ID, a)
    for path in (
        "/ha/printers",
        f"/ha/printers/{b}/status",
        video_path(a, "stream.ts"),
        video_path(b, "frame.jpeg"),
    ):
        assert permitted(path)
    for path in (
        f"/v2/printers/{a}/state",
        f"/ha/printers/{b}/commands",
        f"/ha/printers/{a}/status?x",
        "/live/printers/../stream.ts",
        f"/live/printers/{a}/status",
        f"/live/printers/{a}/stream.ts/",
    ):
        assert not permitted(path)


async def test_scope_mismatch_never_becomes_legacy(monkeypatch):
    a, b = str(uuid4()), str(uuid4())
    directory = {
        "instance": ID,
        "printers": [
            {"id": a, "legacy": True, "label": "H2C A"},
            {"id": b, "legacy": False, "label": "H2C B"},
        ],
    }
    client = Connection(DOC)
    requested = set()

    async def read(_session, path, limit):
        requested.add(path)
        if path == "/ha/printers":
            return json.dumps(directory)
        # Even a syntactically valid B response is rejected for A.
        return json.dumps(STATUS | {"printerID": b})

    monkeypatch.setattr(client, "read", read)
    response = await client.installation(None, ID, a)
    assert set(response["printers"]) == {b}
    assert requested == {"/ha/printers", f"/ha/printers/{a}/status", f"/ha/printers/{b}/status"}
