"""
Push notifications end to end: phones turn them on from the avatar menu,
and the app really encrypts and sends them, to a fake push service run by
the test (a browser in a test can't receive real ones).
"""
import io
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from PIL import Image
from playwright.sync_api import expect

from actions import log_in, wait_until_connected
from conftest import ENV, ROOT

received: list[tuple[str, dict]] = []  # (path, headers) of each notification sent


class FakePushService(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        received.append((self.path, {k.lower(): v for k, v in self.headers.items()}))
        self.send_response(201)
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def push_service():
    server = HTTPServer(("127.0.0.1", 0), FakePushService)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def fake_push_api(endpoint: str) -> str:
    """The phone's side, faked: a subscription with real keys (so the app can encrypt for it)."""
    return """
(() => {
  const b64 = (bytes) => btoa(String.fromCharCode(...bytes)).replace(/\\+/g, '-').replace(/\\//g, '_').replace(/=+$/, '');
  const keys = crypto.subtle.generateKey({name: 'ECDH', namedCurve: 'P-256'}, true, ['deriveBits'])
    .then((pair) => crypto.subtle.exportKey('raw', pair.publicKey))
    .then((raw) => ({p256dh: b64(new Uint8Array(raw)), auth: b64(crypto.getRandomValues(new Uint8Array(16)))}));
  let current = null;
  const registration = {pushManager: {
    getSubscription: async () => current,
    subscribe: async () => {
      const k = await keys;
      current = {endpoint: 'ENDPOINT', unsubscribe: async () => { current = null; return true; },
                 toJSON: () => ({endpoint: 'ENDPOINT', keys: k})};
      return current;
    },
  }};
  Object.defineProperty(navigator, 'serviceWorker', {configurable: true, value: {
    ready: Promise.resolve(registration), getRegistration: async () => registration,
    register: async () => registration,
  }});
  window.PushManager = window.PushManager || function () {};
  Notification.requestPermission = async () => 'granted';
})();
""".replace("ENDPOINT", endpoint)


def turn_on_notifications(page):
    page.locator(".q-header .q-avatar").click()
    page.get_by_text("Activar notificaciones").click()
    expect(page.get_by_text("Notificaciones activadas")).to_be_visible()


def wait_for(path: str, count: int, timeout: float = 10):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if sum(1 for p, _ in received if p == path) >= count:
            return
        time.sleep(0.2)
    raise AssertionError(f"{path} got {[p for p, _ in received]}")


def test_notifications_reach_the_right_phones(open_app, push_service, tmp_path):
    received.clear()
    rosa = open_app()
    rosa.context.add_init_script(fake_push_api(push_service + "/rosa"))
    rosa.reload()
    log_in(rosa, "Rosa")
    turn_on_notifications(rosa)
    wait_for("/rosa", 1)  # "Notificaciones activadas" test message
    headers = received[-1][1]
    assert headers["content-encoding"] == "aes128gcm"            # encrypted for that phone
    assert headers["authorization"].startswith("vapid t=")       # signed with the app's key

    marta = open_app()
    marta.context.add_init_script(fake_push_api(push_service + "/marta"))
    marta.reload()
    log_in(marta, "Marta")
    turn_on_notifications(marta)
    wait_for("/marta", 1)

    # Rosa's proof photo -> Marta's phone
    photo = tmp_path / "photo.jpg"
    buf = io.BytesIO()
    Image.new("RGB", (640, 480), (90, 140, 200)).save(buf, "JPEG")
    photo.write_bytes(buf.getvalue())
    rosa.locator(".q-uploader input[type=file]").first.set_input_files(str(photo))
    expect(rosa.get_by_text("Esperando revisión")).to_be_visible(timeout=10000)
    wait_for("/marta", 2)

    # Marta's rating -> Rosa's phone
    marta.reload()
    marta.locator(".q-rating").first.locator("i").nth(3).click()
    marta.get_by_role("button", name="Guardar evaluación").first.click()
    expect(marta.get_by_text("Evaluada")).to_be_visible()
    wait_for("/rosa", 2)


def test_logging_out_stops_this_phones_notifications(open_app, push_service):
    received.clear()
    rosa = open_app()
    rosa.context.add_init_script(fake_push_api(push_service + "/rosa-logout"))
    rosa.reload()
    log_in(rosa, "Rosa")
    turn_on_notifications(rosa)
    wait_for("/rosa-logout", 1)
    assert endpoints() == [push_service + "/rosa-logout"]

    rosa.reload()  # closes the menu
    wait_until_connected(rosa)
    # The fake phone forgets its subscription on reload; a real one keeps it
    rosa.evaluate("navigator.serviceWorker.ready.then((r) => r.pushManager.subscribe({}))")
    rosa.locator(".q-header .q-avatar").click()
    rosa.get_by_text("Cerrar sesión").click()
    rosa.wait_for_url("**/login")
    assert endpoints() == []


def endpoints() -> list[str]:
    code = ("from app.database import get_db; from app.models import PushSubscription\n"
            "with get_db(1) as db: print(*[s.endpoint for s in db.query(PushSubscription)])")
    return subprocess.run([sys.executable, "-c", code], env=ENV, check=True, cwd=ROOT,
                          capture_output=True, text=True).stdout.split()
