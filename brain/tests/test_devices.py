import json
import stat

import pytest
from fastapi.testclient import TestClient

from openellie.api import create_app
from openellie.audit import AuditLog
from openellie.config import ConfigError, Settings, load_settings
from openellie.devices import (
    MAX_DEVICES,
    MAX_PAIRING_FAILURES,
    PAIRING_TTL_S,
    DeviceStore,
    PairingError,
    clean_name,
)

from .test_api import TOKEN, auth


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


# ----- the store -----


def test_a_code_pairs_one_device_once(tmp_path):
    store = DeviceStore(tmp_path / "devices.json")
    code, ttl = store.start_pairing()
    assert ttl == PAIRING_TTL_S and len(code) >= 20
    device, token = store.complete_pairing(code, "Júnior's iPhone")
    assert device.name == "Júnior's iPhone" and len(token) >= 40
    assert store.verify(token).id == device.id
    with pytest.raises(PairingError):
        store.complete_pairing(code, "again")  # single use


def test_only_a_hash_of_the_token_is_stored_and_the_file_is_private(tmp_path):
    path = tmp_path / "devices.json"
    store = DeviceStore(path)
    _, token = store.complete_pairing(store.start_pairing()[0], "phone")
    raw = path.read_text()
    assert token not in raw and "token_hash" in raw
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert DeviceStore(path).verify(token) is not None  # survives a restart


def test_codes_expire(tmp_path):
    clock = Clock()
    store = DeviceStore(None, clock)
    code, _ = store.start_pairing()
    clock.t += PAIRING_TTL_S + 1
    with pytest.raises(PairingError, match="expired"):
        store.complete_pairing(code, "phone")


def test_wrong_guesses_burn_the_code(tmp_path):
    store = DeviceStore(None)
    code, _ = store.start_pairing()
    for _ in range(MAX_PAIRING_FAILURES):
        with pytest.raises(PairingError):
            store.complete_pairing("wrong", "phone")
    with pytest.raises(PairingError):
        store.complete_pairing(code, "phone")  # even the right code is gone now


def test_a_new_code_replaces_the_old_one():
    store = DeviceStore(None)
    old, _ = store.start_pairing()
    new, _ = store.start_pairing()
    with pytest.raises(PairingError):
        store.complete_pairing(old, "phone")
    store.complete_pairing(new, "phone")


def test_revoked_tokens_stop_working_and_devices_are_capped():
    store = DeviceStore(None)
    tokens = []
    for _ in range(MAX_DEVICES):
        tokens.append(store.complete_pairing(store.start_pairing()[0], "p")[1])
    with pytest.raises(PairingError, match="At most"):
        store.complete_pairing(store.start_pairing()[0], "p")
    first = store.verify(tokens[0])
    assert store.revoke(first.id) and store.verify(tokens[0]) is None
    assert store.verify("") is None and store.verify("made-up") is None


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("  My   iPhone ", "My iPhone"),
        ("<script>x</script>", "scriptxscript"),
        ("", "iPhone"),
        ("a" * 99, "a" * 40),
    ],
)
def test_device_names_are_plain_and_short(raw, clean):
    assert clean_name(raw) == clean


# ----- config -----


def test_public_url_must_be_https_and_adds_its_host(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('public_url = "https://Mac.tail1234.ts.net"\nallowed_hosts = ["ellie.local"]\n')
    assert load_settings(path).extra_hosts() == {"mac.tail1234.ts.net", "ellie.local"}
    path.write_text('public_url = "http://mac.tail1234.ts.net"\n')
    with pytest.raises(ConfigError, match="https"):
        load_settings(path)
    path.write_text('allowed_hosts = "mac.ts.net"\n')
    with pytest.raises(ConfigError, match="list of strings"):
        load_settings(path)


# ----- the API -----


def client(settings=None, store=None, audit=None):
    app = create_app(
        settings or Settings(public_url="https://mac.tail1234.ts.net"),
        TOKEN,
        None,
        devices=store if store is not None else DeviceStore(None),
        audit=audit,
    )
    return TestClient(base_url="http://127.0.0.1:8787", app=app)


def pair(c):
    code = c.post("/v1/pair/start", headers=auth()).json()["code"]
    body = c.post("/v1/pair", json={"code": code, "name": "Test phone"}).json()
    return body["token"], body["device"]


def test_pairing_over_the_api_gives_a_working_device_token():
    audit = AuditLog(None)
    c = client(audit=audit)
    start = c.post("/v1/pair/start", headers=auth()).json()
    assert start["url"] == "https://mac.tail1234.ts.net" and start["expires_in"] == PAIRING_TTL_S
    r = c.post("/v1/pair", json={"code": start["code"], "name": "Test phone"})
    assert r.status_code == 200
    token = r.json()["token"]
    assert c.get("/v1/ping", headers=auth(token)).status_code == 200
    kinds = [e["kind"] for e in audit.recent(10)]
    assert "device_paired" in kinds and "pairing_started" in kinds
    assert all(
        token not in json.dumps(e) and start["code"] not in json.dumps(e) for e in audit.recent(10)
    )


def test_a_device_cannot_manage_the_brain():
    c = client()
    token, _ = pair(c)
    h = auth(token)
    assert c.post("/v1/pair/start", headers=h).status_code == 403
    assert c.get("/v1/devices", headers=h).status_code == 403
    assert c.delete("/v1/devices/abcd", headers=h).status_code == 403
    assert c.get("/v1/audit", headers=h).status_code == 403
    assert c.get("/v1/telegram/pending", headers=h).status_code == 403
    assert c.post("/v1/telegram/allow", json={"user_id": 5}, headers=h).status_code == 403
    # but it can use the app routes
    assert c.get("/v1/approvals", headers=h).status_code == 200
    assert c.get("/v1/status", headers=h).status_code == 200


def test_a_device_can_forget_itself_and_the_mac_can_revoke_it():
    c = client()
    token, _ = pair(c)
    assert c.delete("/v1/devices/self", headers=auth(token)).json() == {"removed": True}
    assert c.get("/v1/ping", headers=auth(token)).status_code == 401
    token2, device2 = pair(c)
    assert [d["id"] for d in c.get("/v1/devices", headers=auth()).json()["devices"]] == [
        device2["id"]
    ]
    assert "token_hash" not in json.dumps(c.get("/v1/devices", headers=auth()).json())
    assert c.delete(f"/v1/devices/{device2['id']}", headers=auth()).json() == {"removed": True}
    assert c.get("/v1/ping", headers=auth(token2)).status_code == 401


def test_pairing_guesses_are_rate_limited():
    c = client()
    c.post("/v1/pair/start", headers=auth())
    codes = [c.post("/v1/pair", json={"code": f"guess{i}"}).status_code for i in range(12)]
    assert codes[:10] == [400] * 10 and codes[10:] == [429, 429]


def test_pairing_needs_the_main_token_to_start():
    c = client()
    assert c.post("/v1/pair/start").status_code == 401
    assert c.post("/v1/pair", json={"code": "x"}).status_code == 400  # no code was started


def test_the_tailscale_host_name_is_accepted_and_others_are_not():
    c = client()
    ok = c.get("/health", headers={"Host": "mac.tail1234.ts.net"})
    assert ok.status_code == 200
    assert c.get("/health", headers={"Host": "MAC.tail1234.ts.net"}).status_code == 200
    assert c.get("/health", headers={"Host": "evil.example"}).status_code == 400
    plain = client(Settings())
    assert plain.get("/health", headers={"Host": "mac.tail1234.ts.net"}).status_code == 400
