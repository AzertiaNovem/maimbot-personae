from base64 import b64encode
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
from threading import Thread

import json

from PIL import Image
import pytest

from personae_plugin.personae.models import Photo

from life_kit import Life, settled


def png() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (900, 600), "orange").save(buffer, "PNG")
    return buffer.getvalue()


@pytest.fixture
def life(store, clock, hand, config, persona) -> Life:
    made = Life(store, clock, hand, config)
    made.models.answers["Settlement"] = settled(["看展"])
    return made


@pytest.fixture
def endpoint():
    """OpenAI 兼容图片接口的替身：先回地址或 base64，再单独提供图片。"""
    seen = []
    state = {"mode": "b64_json", "status": 200}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append((self.path, self.headers.get("Authorization"), body))
            item = {"b64_json": b64encode(png()).decode()} if state["mode"] == "b64_json" else {
                "url": f"http://127.0.0.1:{server.server_port}/file.png"}
            self.reply(state["status"], json.dumps({"data": [item]}).encode(), "application/json")

        def do_GET(self):
            seen.append((self.path, self.headers.get("Authorization"), None))
            self.reply(200, png() if state["mode"] == "url" else b"<html>nope</html>", "image/png")

        def reply(self, status, data, kind):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args):
            return None

    server = HTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    yield server, state, seen
    server.shutdown()


async def test_photo_is_developed_only_after_its_moment(life, persona):
    await life.run_until("2026-12-28T20:20")
    assert life.store.all(Photo, persona.id)[0].status == "waiting" and not life.host.drawn
    await life.at("2026-12-28T20:31")
    photo = life.store.all(Photo, persona.id)[0]
    assert photo.status == "ready" and life.photos.thumb_data_url(photo).startswith("data:image/jpeg;base64,")
    assert "浇水的背影" in life.host.drawn[0]["prompt"] and life.host.drawn[0]["activity_description"] == "看展"


async def test_no_photos_when_turned_off(life, persona, config):
    config.photos.provider = "none"
    await life.run_until("2026-12-28T22:10")
    assert not life.store.all(Photo, persona.id)
    assert "这次不拍照" in life.models.of("Weave")[0]["system"]


@pytest.mark.parametrize("mode", ["b64_json", "url"])
async def test_own_endpoint(life, persona, config, endpoint, mode):
    server, state, seen = endpoint
    state["mode"] = mode
    config.photos.provider, config.photos.model, config.photos.api_key = "openai", "pic-1", "secret"
    config.photos.base_url = f"http://127.0.0.1:{server.server_port}/v1/"
    await life.run_until("2026-12-28T20:40")
    assert life.store.all(Photo, persona.id)[0].status == "ready"
    path, key, body = seen[0]
    assert path == "/v1/images/generations" and key == "Bearer secret" and body["model"] == "pic-1"
    assert all(auth is None for _path, auth, sent in seen if sent is None), "密钥不能带去图片所在的主机"


async def test_failure_is_recorded_and_the_story_still_gets_told(life, persona, config, endpoint):
    server, state, _seen = endpoint
    state["status"] = 500
    config.photos.provider, config.photos.model = "openai", "pic-1"
    config.photos.base_url = f"http://127.0.0.1:{server.server_port}/v1"
    config.sharing.stream_ids = ["private-1"]
    await life.run_until("2026-12-28T23:20")
    photo = life.store.all(Photo, persona.id)[0]
    assert photo.status == "failed" and "500" in photo.error
    shares = [item for item in life.host.triggers if item["reason"] == "生活里刚发生的事"]
    assert len(shares) == 1 and "send_life_photo" not in shares[0]["intent"]
