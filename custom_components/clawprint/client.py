"""Read-only Clawprint v1 status and video over verified HTTPS."""

from __future__ import annotations

import base64
import binascii
import json
import re
import ssl
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

import aiohttp


class InvalidResponse(Exception):
    """Invalid, incompatible or unexpected server."""


class Unauthorized(Exception):
    """The server rejected this read-only account."""


class Offline(Exception):
    """The server or its camera is unavailable."""


def parse_code(raw: str) -> dict[str, str]:
    """Decode locally. Do not send codes to arbitrary paths or fall back to HTTP."""
    prefix = "clawprint:ha1:"
    raw = raw.strip()
    if not raw.startswith(prefix) or len(raw) > 16384:
        raise ValueError
    try:
        doc = json.loads(base64.b64decode(raw[len(prefix) :], altchars=b"-_", validate=True))
        if not isinstance(doc, dict) or any(not isinstance(v, str) for v in doc.values()):
            raise ValueError
        if set(doc) - {"origin", "name", "key", "pin", "ca"}:
            raise ValueError
        origin = doc["origin"]
        parts = urlsplit(origin)
        if (
            parts.scheme != "https"
            or not parts.hostname
            or parts.username is not None
            or not re.fullmatch(r"https://[a-zA-Z0-9._:\[\]-]+", origin)
            or parts.port == 0
            or origin.endswith(":")
            or not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", doc["name"])
            or not re.fullmatch(r"[a-f0-9]{64}", doc["key"])
        ):
            raise ValueError
        if "pin" in doc and ("ca" in doc or not re.fullmatch(r"[a-f0-9]{64}", doc["pin"])):
            raise ValueError
        if "ca" in doc and not re.fullmatch(
            r"-----BEGIN CERTIFICATE-----[A-Za-z0-9+/=\r\n]+-----END CERTIFICATE-----",
            doc["ca"],
        ):
            raise ValueError
    except KeyError, ValueError, binascii.Error, RecursionError:
        raise ValueError from None
    return doc


def validate(data: Any, expected: str | None) -> dict[str, Any]:
    """Fail a poll as a whole before exposing corrupt or cross-printer data."""
    try:
        if not isinstance(data, dict) or data["schema"] != 1:
            raise ValueError
        instance = str(UUID(data["instance"]))
        if (expected and instance != expected) or instance != data["instance"]:
            raise ValueError
        if not isinstance(data["name"], str) or not data["name"]:
            raise ValueError
        if type(data["online"]) is not bool or type(data["camera"]) is not bool:
            raise ValueError
        if not isinstance(data["units"], list) or not isinstance(data["events"], list):
            raise TypeError
        units = set()
        keys = set()
        for unit in data["units"]:
            uid = unit["id"]
            if (
                type(uid) is not int
                or uid in units
                or not 0 <= uid <= 255
                or not isinstance(unit["spools"], list)
                or not isinstance(unit["name"], str)
            ):
                raise ValueError
            units.add(uid)
            if "drying" in unit and type(unit["drying"]["minutesLeft"]) is not int:
                raise ValueError
            for spool in unit["spools"]:
                key = spool["key"]
                if (
                    key in keys
                    or not re.fullmatch(rf"{uid}:[0-3]", key)
                    or spool["number"] != int(key.split(":")[1]) + 1
                    or not isinstance(spool["source"], str)
                    or type(spool["active"]) is not bool
                ):
                    raise ValueError
                keys.add(key)
                if "color" in spool and not re.fullmatch(
                    r"#?[a-fA-F0-9]{6}(?:[a-fA-F0-9]{2})?", spool["color"]
                ):
                    raise ValueError
                if "percent" in spool and not 0 <= spool["percent"] <= 100:
                    raise ValueError
        for event in data["events"]:
            if not (
                isinstance(event["type"], str)
                and type(event["at"]) is int
                and re.fullmatch("[a-f0-9]{64}", event["id"])
            ):
                raise ValueError
        if "policy" in data:
            policy = data["policy"]
            if not (
                type(policy["enabled"]) is bool
                and type(policy["deduct"]) is bool
                and type(policy["threshold"]) is int
                and type(policy["synced"]) is int
                and isinstance(policy["units"], list)
                and isinstance(policy["holds"], list)
            ):
                raise ValueError
        if "supply" in data:
            plan = data["supply"]
            if not isinstance(plan["bays"], list) or plan["status"] not in (
                "enough",
                "unknown",
                "short",
            ):
                raise ValueError
    except KeyError, AttributeError, IndexError, ValueError, TypeError:
        raise InvalidResponse from None
    return data


class Connection:
    """A separate viewer account. Construct off the event loop to load CA data."""

    def __init__(self, doc: dict[str, str]) -> None:
        self.origin = doc["origin"]
        self._header = {"Authorization": f"Bearer ha.{doc['name']}.{doc['key']}"}
        self.tls: bool | aiohttp.Fingerprint | ssl.SSLContext = True
        if "pin" in doc:
            self.tls = aiohttp.Fingerprint(bytes.fromhex(doc["pin"]))
        elif "ca" in doc:
            self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            self.tls.load_verify_locations(cadata=doc["ca"])

    @asynccontextmanager
    async def get(self, session: aiohttp.ClientSession, path: str):
        if path not in {"/ha/status", "/live/frame.jpeg", "/live/stream.ts"}:
            raise ValueError
        timeout = aiohttp.ClientTimeout(
            total=None if path.endswith(".ts") else 12, connect=6, sock_read=12
        )
        try:
            async with session.get(
                self.origin + path,
                headers=self._header,
                ssl=self.tls,
                allow_redirects=False,
                timeout=timeout,
            ) as res:
                if res.status in (401, 403):
                    raise Unauthorized
                if res.status != 200:
                    raise Offline
                yield res
        except TimeoutError, aiohttp.ClientError, OSError:
            raise Offline from None

    async def read(self, session: aiohttp.ClientSession, path: str, limit: int) -> bytes:
        async with self.get(session, path) as res:
            result = bytearray()
            async for chunk in res.content.iter_chunked(65536):
                if len(result) + len(chunk) > limit:
                    raise InvalidResponse
                result.extend(chunk)
            return bytes(result)

    async def status(
        self, session: aiohttp.ClientSession, expected: str | None = None
    ) -> dict[str, Any]:
        try:
            return validate(
                json.loads(await self.read(session, "/ha/status", 256 * 1024)), expected
            )
        except ValueError, RecursionError:
            raise InvalidResponse from None

    async def still(self, session: aiohttp.ClientSession) -> bytes:
        jpeg = await self.read(session, "/live/frame.jpeg", 8 * 1024 * 1024)
        if not jpeg.startswith(b"\xff\xd8"):
            raise InvalidResponse
        return jpeg
