"""Trust, API boundaries and snapshot validation."""

import base64
import json
from uuid import uuid4

import aiohttp
import pytest

from custom_components.clawprint.client import Connection, InvalidResponse, parse_code, validate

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
