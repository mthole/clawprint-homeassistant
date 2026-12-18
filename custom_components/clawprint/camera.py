"""Use the server's single camera pipeline for both stills and live video."""

import asyncio
from secrets import compare_digest, token_urlsafe

from aiohttp import web
from homeassistant.components.camera import Camera, CameraEntityFeature

from .client import InvalidResponse, Offline, Unauthorized
from .entity import PrinterEntity

PARALLEL_UPDATES = 1


class VideoSource:
    """Keep viewer credentials and TLS verification inside the HTTPS client.

    PyAV consumes plain MPEG-TS over an ephemeral, loopback-only socket. Its
    short-lived local capability expires when the camera entity is unloaded.
    """

    def __init__(self, c):
        self.coordinator = c
        self._key = token_urlsafe(32)
        self._runner = None
        self._lock = asyncio.Lock()
        self._closing = False
        self._url = None

    async def source(self):
        async with self._lock:
            if self._closing:
                return None
            if self._runner is None:
                app = web.Application()
                app.router.add_get("/feed.ts", self._stream, allow_head=False)
                runner = web.AppRunner(
                    app, access_log=None, shutdown_timeout=1, handler_cancellation=True
                )
                await runner.setup()
                try:
                    site = web.TCPSite(runner, "127.0.0.1", 0)
                    await site.start()
                    port = runner.addresses[0][1]
                    self._url = f"http://127.0.0.1:{port}/feed.ts?auth={self._key}"
                    self._runner = runner
                finally:
                    if self._runner is None:
                        await runner.cleanup()
            return self._url

    async def close(self):
        async with self._lock:
            self._closing = True
            if self._runner:
                await self._runner.cleanup()
                self._runner = None
                self._url = None

    async def _stream(self, request):
        if (
            self._closing
            or request.remote != "127.0.0.1"
            or not compare_digest(request.query.get("auth", "").encode(), self._key.encode())
        ):
            raise web.HTTPForbidden()
        c = self.coordinator
        response = web.StreamResponse(
            headers={"Content-Type": "video/mp2t", "Cache-Control": "no-store"}
        )
        try:
            async with c.client.get(c.session, "/live/stream.ts") as source:
                if source.content_type != "video/mp2t":
                    raise InvalidResponse
                await response.prepare(request)
                async for chunk in source.content.iter_chunked(65536):
                    if self._closing:
                        break
                    await response.write(chunk)
        except ConnectionError, Offline, Unauthorized, InvalidResponse:
            if not response.prepared:
                raise web.HTTPBadGateway() from None
        return response


class LiveCamera(PrinterEntity, Camera):
    _attr_supported_features = CameraEntityFeature.STREAM

    def __init__(self, coordinator):
        Camera.__init__(self)
        super().__init__(coordinator, "camera", "live", "Live camera")
        self._video = VideoSource(coordinator)

    @property
    def available(self):
        return self.coordinator.last_update_success and self.coordinator.data["camera"]

    async def async_camera_image(self, width=None, height=None):
        try:
            return await self.coordinator.client.still(self.coordinator.session)
        except Offline, InvalidResponse, Unauthorized:
            return None

    async def stream_source(self):
        return await self._video.source() if self.available else None

    async def async_will_remove_from_hass(self):
        await self._video.close()
        await super().async_will_remove_from_hass()


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([LiveCamera(entry.runtime_data)])
