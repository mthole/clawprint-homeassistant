"""Use the server's single camera pipeline for both stills and live video."""

import asyncio
from secrets import compare_digest, token_urlsafe

from aiohttp import web
from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.core import callback

from .client import InvalidResponse, Offline, Unauthorized, video_path
from .entity import PrinterEntity, discover

PARALLEL_UPDATES = 1


def can_view(printer):
    """Legacy cameras were independent of telemetry. Scoped feeds require a verified identity."""
    return (
        printer.accessible
        and printer.data["camera"]
        and (printer.printer_id is None or printer.data["online"])
    )


class VideoSource:
    """Keep viewer credentials and TLS verification inside the HTTPS client.

    PyAV consumes plain MPEG-TS over an ephemeral, loopback-only socket. Its
    short-lived local capability expires when the camera entity is unloaded.
    """

    def __init__(self, c):
        self.coordinator = c
        self.bound_id = c.printer_id
        self._key = token_urlsafe(32)
        self._runner = None
        self._lock = asyncio.Lock()
        self._closing = False
        self._url = None

    @property
    def current(self):
        return (
            not self._closing
            and can_view(self.coordinator)
            and not self.coordinator.data.get("framesOnly")
            and self.bound_id == self.coordinator.printer_id
        )

    def retire(self):
        self._closing = True

    async def source(self):
        async with self._lock:
            if not self.current:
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
            return self._url if self.current else None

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
        printer = self.coordinator
        if not self.current:
            raise web.HTTPBadGateway()
        c = printer.coordinator
        pid = printer.printer_id
        response = web.StreamResponse(
            headers={"Content-Type": "video/mp2t", "Cache-Control": "no-store"}
        )
        try:
            async with c.client.get(c.session, video_path(pid, "stream.ts")) as source:
                if not self.current or source.content_type != "video/mp2t":
                    raise InvalidResponse
                await response.prepare(request)
                async for chunk in source.content.iter_chunked(65536):
                    if not self.current:
                        break
                    await response.write(chunk)
        except ConnectionError, Offline, Unauthorized, InvalidResponse:
            if not response.prepared:
                raise web.HTTPBadGateway() from None
        return response


class LiveCamera(PrinterEntity, Camera):
    @property
    def supported_features(self):
        if self.printer.data.get("framesOnly"):
            return CameraEntityFeature(0)
        return CameraEntityFeature.STREAM

    def __init__(self, coordinator):
        Camera.__init__(self)
        super().__init__(coordinator, "camera", "live", "Live camera")
        self._video = None
        self._stream_guard = asyncio.Lock()

    @property
    def available(self):
        return can_view(self.printer)

    async def async_create_stream(self):
        async with self._stream_guard:
            stream = (
                await super().async_create_stream()
                if self.available and self.supported_features
                else None
            )
            if self._video is None or not self._video.current:
                self._retire()
                return None
            return stream

    @callback
    def _retire(self):
        # Invalidate the local capability synchronously, even if a new grant follows immediately.
        if self._video is not None:
            self._video.retire()
            self.hass.async_create_task(self._video.close())
            self._video = None
        if self.stream is not None:
            self.stream.dynamic_stream_settings.preload_stream = False
            self.hass.async_create_task(self.stream.stop())
            self.stream = None

    @callback
    def _handle_coordinator_update(self):
        if self._video is not None and not self._video.current:
            self._retire()
        super()._handle_coordinator_update()

    async def async_camera_image(self, width=None, height=None):
        if not self.available:
            return None
        pid = self.printer.printer_id
        try:
            frame = await self.coordinator.client.still(self.coordinator.session, pid)
            return frame if self.available and self.printer.printer_id == pid else None
        except Offline, InvalidResponse, Unauthorized:
            return None

    async def stream_source(self):
        if not self.available or not self.supported_features:
            return None
        if self._video is None:
            self._video = VideoSource(self.printer)
        return await self._video.source()

    async def async_will_remove_from_hass(self):
        self._retire()
        await super().async_will_remove_from_hass()


async def async_setup_entry(hass, entry, async_add_entities):
    discover(entry, async_add_entities, lambda c: [LiveCamera(c)])
