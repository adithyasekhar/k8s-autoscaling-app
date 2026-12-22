"""Image optimizer API.

    POST /v1/images?width=640&format=webp&quality=80    body: the image file   -> the smaller image
    GET  /healthz    liveness: the process is running
    GET  /readyz     readiness: able to serve. Stays ready when busy, see readyz()
    GET  /metrics    Prometheus metrics

Environment: APP_VERSION, WORKER_THREADS (2), MAX_INFLIGHT (32), MAX_UPLOAD_BYTES (10 MiB)
"""
from __future__ import annotations

import os
import time
from typing import Literal

import anyio
from fastapi import FastAPI, HTTPException, Query, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Gauge, Histogram, generate_latest

from .images import FORMATS, BadImage, optimize

BUCKETS = (0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10)


def create_app() -> FastAPI:
    version = os.environ.get("APP_VERSION", "dev")
    threads = int(os.environ.get("WORKER_THREADS", "2"))
    max_inflight = int(os.environ.get("MAX_INFLIGHT", "32"))
    max_upload = int(os.environ.get("MAX_UPLOAD_BYTES", str(10 * 1024 * 1024)))

    app = FastAPI(title="Image optimizer", version=version)
    limiter = anyio.CapacityLimiter(threads)  # images resized at once; the rest wait their turn
    state = {"inflight": 0}

    reg = CollectorRegistry()
    requests = Counter("imgopt_requests_total", "HTTP requests", ["route", "status"], registry=reg)
    latency = Histogram("imgopt_request_seconds", "Request latency", ["route"], buckets=BUCKETS, registry=reg)
    inflight = Gauge("imgopt_inflight", "Image requests being handled", registry=reg)
    saved = Counter("imgopt_bytes_saved_total", "Input bytes minus output bytes", registry=reg)
    Gauge("imgopt_build_info", "Running version", ["version"], registry=reg).labels(version).set(1)

    async def discard(stream) -> None:
        """Read the rest of an upload that is being refused. Answering with data still unread makes the server reset
        the connection, and the client gets a network error instead of the answer. Bounded in size and time."""
        left = 2 * max_upload
        with anyio.move_on_after(5):
            async for chunk in stream:
                left -= len(chunk)
                if left < 0:
                    return

    @app.middleware("http")
    async def observe(request: Request, call_next):
        t0, status = time.perf_counter(), 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["x-app-version"] = version
            return response
        finally:
            route = getattr(request.scope.get("route"), "path", "unmatched")  # never the raw URL: unbounded labels
            requests.labels(route, str(status)).inc()
            latency.labels(route).observe(time.perf_counter() - t0)

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok", "version": version}

    @app.get("/readyz")
    async def readyz():
        # Being full must not show here. For a pod's first five minutes the autoscaler ignores the CPU use of pods that
        # are not ready, so busy pods that report "not ready" are exactly what stops it from adding more.
        if max_inflight < 1:
            raise HTTPException(503, "MAX_INFLIGHT leaves no room for any request")
        return {"status": "ready"}

    @app.get("/metrics")
    async def metrics():
        return Response(generate_latest(reg), media_type=CONTENT_TYPE_LATEST)

    @app.post("/v1/images")
    async def images(request: Request, width: int = Query(640, ge=16, le=4096),
                     format: Literal["webp", "jpeg", "png"] = "webp", quality: int = Query(80, ge=1, le=95)):
        if state["inflight"] >= max_inflight:  # fail fast instead of queueing until every request times out
            await discard(request.stream())
            raise HTTPException(503, "at capacity, retry shortly", headers={"Retry-After": "1"})
        state["inflight"] += 1
        inflight.set(state["inflight"])
        try:
            data, stream = bytearray(), request.stream()
            async for chunk in stream:  # counted as it arrives: Content-Length can be missing or wrong
                data += chunk
                if len(data) > max_upload:
                    await discard(stream)
                    raise HTTPException(413, f"image is larger than {max_upload} bytes")
            if not data:
                raise HTTPException(400, "send the image as the request body")
            try:
                out, w, h = await anyio.to_thread.run_sync(optimize, bytes(data), width, format, quality,
                                                           limiter=limiter)
            except BadImage as e:
                raise HTTPException(415, str(e)) from e
        finally:
            state["inflight"] -= 1
            inflight.set(state["inflight"])
        saved.inc(max(0, len(data) - len(out)))
        return Response(out, media_type=FORMATS[format], headers={"x-image-size": f"{w}x{h}"})

    return app
