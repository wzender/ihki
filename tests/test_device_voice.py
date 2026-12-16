"""The page tells the server when it said a sentence in the device's own voice; Monitoring lists them."""
from tests.test_feedback import H, client  # noqa: F401  (the fixture)


def test_a_sentence_said_in_the_devices_voice_is_listed_for_monitoring(client):
    for body in ({"phrase": 1, "why": "server", "status": 503}, {"phrase": 2, "why": "network"}):
        assert client.post("/api/device-voice", json=body, headers=H("s")).json() == {"ok": True}
    assert client.post("/api/device-voice", json={"phrase": 1, "why": "bogus"}, headers=H("s")).status_code == 400
    assert client.get("/api/device-voice", headers=H("s")).status_code == 403   # students do not see it
    d = client.get("/api/device-voice", headers=H("t")).json()
    assert d["total"] == 2 and d["by_why"] == {"server": 1, "network": 1, "off": 0}
    newest, older = d["recent"]
    assert (newest["phrase"], newest["why"], newest["email"], newest["status"]) == (2, "network", "s@b.c", 0)
    assert (older["why"], older["status"]) == ("server", 503) and older["ar"]   # the sentence's Arabic, for the panel


def test_one_account_cannot_fill_the_list(client):
    for k in range(25):
        client.post("/api/device-voice", json={"phrase": k + 1, "why": "network"}, headers=H("s"))
    assert client.get("/api/device-voice", headers=H("t")).json()["total"] == 20
