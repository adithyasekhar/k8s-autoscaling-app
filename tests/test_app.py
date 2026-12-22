import io
import socket
import struct
import threading
import time
import zlib

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient
from PIL import Image

from app import main
from app.main import create_app


def picture(w=1200, h=800, fmt="JPEG", mode="RGB", **save):
    out = io.BytesIO()
    Image.linear_gradient("L").resize((w, h)).convert(mode).save(out, format=fmt, **save)
    return out.getvalue()


@pytest.fixture
def client():
    return TestClient(create_app())


def opened(response):
    return Image.open(io.BytesIO(response.content))


def test_resizes_and_converts(client):
    r = client.post("/v1/images?width=300", content=picture())
    assert r.status_code == 200 and r.headers["content-type"] == "image/webp"
    assert opened(r).format == "WEBP" and opened(r).size == (300, 200) and r.headers["x-image-size"] == "300x200"


def test_never_enlarges(client):
    assert opened(client.post("/v1/images?width=4000", content=picture(100, 50))).size == (100, 50)


def test_transparency_kept_for_webp_and_flattened_for_jpeg(client):
    png = picture(fmt="PNG", mode="RGBA")
    assert opened(client.post("/v1/images?format=png", content=png)).mode == "RGBA"
    assert opened(client.post("/v1/images?format=jpeg", content=png)).mode == "RGB"


def test_applies_rotation_and_drops_gps(client):
    exif = Image.Exif()
    exif[0x0112] = 6  # "rotate 90 degrees": how phones store portrait photos
    exif.get_ifd(0x8825)[1] = "N"  # a GPS block
    r = client.post("/v1/images?format=jpeg&width=4000", content=picture(400, 200, exif=exif))
    assert opened(r).size == (200, 400) and not dict(opened(r).getexif())


@pytest.mark.parametrize("body, status", [(b"", 400), (b"hello", 415), (b"%PDF-1.7 not an image", 415)])
def test_rejects_non_images(client, body, status):
    assert client.post("/v1/images", content=body).status_code == status


def test_rejects_truncated_file(client):
    assert client.post("/v1/images", content=picture()[:2000]).status_code == 415


def test_rejects_decompression_bomb_without_decoding(client):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    bomb = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 12000, 12000, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\0" * 1000)) + chunk(b"IEND", b""))
    r = client.post("/v1/images", content=bomb)
    assert r.status_code == 415 and len(bomb) < 200


def test_upload_limit(monkeypatch):
    monkeypatch.setenv("MAX_UPLOAD_BYTES", "1000")
    assert TestClient(create_app()).post("/v1/images", content=b"x" * 1001).status_code == 413


@pytest.mark.parametrize("q", ["width=0", "width=99999", "format=gif", "quality=0"])
def test_validates_parameters(client, q):
    assert client.post(f"/v1/images?{q}", content=picture()).status_code == 422


def test_sheds_load_but_stays_ready_when_full(monkeypatch):
    """One slow image fills the pod: the next is refused at once. The pod stays ready, because the autoscaler can't see
    the load of pods that aren't."""
    monkeypatch.setenv("MAX_INFLIGHT", "1")
    started, release = threading.Event(), threading.Event()

    def slow(*a):
        started.set()
        release.wait(10)
        return b"x", 1, 1

    monkeypatch.setattr(main, "optimize", slow)
    with TestClient(create_app()) as c:
        first = {}
        t = threading.Thread(target=lambda: first.update(r=c.post("/v1/images", content=b"a")))
        t.start()
        assert started.wait(10)
        refused = c.post("/v1/images", content=b"b")
        assert refused.status_code == 503 and refused.headers["retry-after"] == "1"
        assert c.get("/readyz").status_code == 200 and c.get("/healthz").status_code == 200
        release.set()
        t.join(10)
        assert first["r"].status_code == 200 and c.get("/readyz").status_code == 200


def test_metrics_use_route_names_not_urls(client):
    client.post("/v1/images?width=300", content=picture())
    client.get("/some/random/path")
    text = client.get("/metrics").text
    assert 'imgopt_requests_total{route="/v1/images",status="200"} 1.0' in text
    assert 'route="unmatched",status="404"' in text and "random" not in text


def test_version_is_reported(monkeypatch):
    monkeypatch.setenv("APP_VERSION", "1.2.3")
    r = TestClient(create_app()).get("/healthz")
    assert r.json()["version"] == "1.2.3" == r.headers["x-app-version"]


@pytest.mark.parametrize("env, status", [({"MAX_INFLIGHT": "0"}, 503), ({"MAX_UPLOAD_BYTES": "3000000"}, 413)])
def test_refusal_reaches_the_client_over_a_real_connection(monkeypatch, env, status):
    """Answering before the upload has been read makes the server reset the connection, and the client sees a
    network error instead of the 503 or 413. Found with the k6 overload run; needs a real socket to show."""
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(), port=port, log_level="error"))
    t = threading.Thread(target=server.run)
    t.start()
    try:
        while not server.started:
            time.sleep(0.02)
        for _ in range(20):
            r = httpx.post(f"http://127.0.0.1:{port}/v1/images", content=b"x" * 5_000_000,
                           headers={"connection": "close"}, timeout=10)
            assert r.status_code == status
    finally:
        server.should_exit = True
        t.join(10)


def test_a_release_that_can_serve_nobody_never_becomes_ready(monkeypatch):
    monkeypatch.setenv("MAX_INFLIGHT", "0")
    with TestClient(create_app()) as c:
        assert c.get("/readyz").status_code == 503 and c.get("/healthz").status_code == 200
