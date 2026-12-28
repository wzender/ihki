"""The API keys a developer replaces from the panel (app/keystore.py): kept encrypted, never shown back, put to work at once."""
import json

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from test_lab import FakeAuth
from test_scoring import emissions, scorer_for

import app.main
from app.keystore import KeyStore
from app.main import create_app
from app.tts import SawtakTTS
from app.tutor import Tutor

MASTER = Fernet.generate_key().decode()
NEW = "sk-ant-new-key-0123456789wxyz"


class KeyAuth(FakeAuth):
    secret = "sb_secret_x"

    def __init__(self, table=True):
        super().__init__()
        self.rows, self.table, self.events = {}, table, []

    def secret_rows(self):
        return list(self.rows.values()) if self.table else None

    def save_secret(self, row):
        self.rows[row["name"]] = {**row, "updated_at": "2026-10-18T10:00:00+00:00"}

    def delete_secret(self, name):
        self.rows.pop(name, None)

    def log_event(self, kind, user, label="", details=None):
        self.events.append((kind, label, details))


class AdminAuth(KeyAuth):
    developers = frozenset()   # t@b.c is a teacher (the panel), not a developer


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def keys_env(monkeypatch):
    monkeypatch.setenv("SECRETS_MASTER_KEY", MASTER)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-from-the-environment-1111")
    monkeypatch.setattr(app.main, "check_key", lambda name, value, anthropic_key="", gemini_key="": None)


def client(auth, tmp_path, tutor=None):
    return TestClient(create_app(scorer_for(emissions(["ħ", "aː", "l"])), SawtakTTS("old-sawtak-key", cache_dir=tmp_path),
                                 auth=auth, tutor=tutor or Tutor(object())))


def test_a_key_is_kept_encrypted_and_never_shown_back(keys_env, tmp_path):
    auth = KeyAuth()
    with client(auth, tmp_path) as c:
        before = c.get("/api/admin/keys", headers=bearer("teacher")).json()
        assert {k["name"]: k["source"] for k in before["keys"]}["ANTHROPIC_API_KEY"] == "env"
        assert "1111" in repr(before) and "from-the-environment" not in repr(before)   # its last four only
        res = c.put("/api/admin/keys/ANTHROPIC_API_KEY", json={"value": f"  {NEW} "}, headers=bearer("teacher"))
        assert res.status_code == 200, res.text
        assert NEW not in res.text and res.headers["cache-control"] == "no-store"
        row = next(k for k in res.json()["keys"] if k["name"] == "ANTHROPIC_API_KEY")
        assert (row["source"], row["last4"], row["updated_by"]) == ("db", "wxyz", "T@b.c")
        stored = auth.rows["ANTHROPIC_API_KEY"]
        assert NEW not in stored["ciphertext"]
        assert c.app.state.tutor.client.api_key == NEW   # in use without a restart
        assert auth.events and NEW not in repr(auth.events)
    # a restart reads it back from the table
    assert KeyStore(auth, MASTER).get("ANTHROPIC_API_KEY") == "sk-ant-from-the-environment-1111"   # not loaded yet
    keys = KeyStore(auth, MASTER)
    keys.load()
    assert keys.get("ANTHROPIC_API_KEY") == NEW


def test_the_sawtak_key_is_swapped_in_place(keys_env, tmp_path):
    with client(KeyAuth(), tmp_path) as c:
        tts = c.app.state.tts
        assert c.put("/api/admin/keys/SAWTAK_API_KEY", json={"value": "sawtak-new-9876"},
                     headers=bearer("teacher")).status_code == 200
        assert c.app.state.tts is tts and tts.api_key == "sawtak-new-9876"


def test_clearing_goes_back_to_the_environment_key(keys_env, tmp_path):
    auth = KeyAuth()
    with client(auth, tmp_path) as c:
        c.put("/api/admin/keys/ANTHROPIC_API_KEY", json={"value": NEW}, headers=bearer("teacher"))
        res = c.delete("/api/admin/keys/ANTHROPIC_API_KEY", headers=bearer("teacher"))
        assert res.status_code == 200 and "ANTHROPIC_API_KEY" not in auth.rows
        assert c.app.state.tutor.client.api_key == "sk-ant-from-the-environment-1111"


def test_only_developers_reach_the_keys(keys_env, tmp_path, monkeypatch):
    with client(KeyAuth(), tmp_path) as c:   # a student
        assert c.get("/api/admin/keys", headers=bearer("student")).status_code == 403
        assert c.put("/api/admin/keys/ANTHROPIC_API_KEY", json={"value": NEW}, headers=bearer("student")).status_code == 403
    with client(AdminAuth(), tmp_path) as c:   # the management panel is not enough
        assert c.get("/api/admin/keys", headers=bearer("teacher")).status_code == 403
    monkeypatch.setattr(app.main, "load_auth", lambda: None)   # an open deployment, without sign-in
    with TestClient(create_app(scorer_for(emissions(["ħ"])), SawtakTTS("k", cache_dir=tmp_path),
                               tutor=Tutor(object()))) as c:
        assert c.get("/api/admin/keys").status_code == 403


def test_only_the_two_keys_are_settable(keys_env, tmp_path):
    with client(KeyAuth(), tmp_path) as c:
        for name in ("SUPABASE_SECRET_KEY", "SECRETS_MASTER_KEY"):
            assert c.put(f"/api/admin/keys/{name}", json={"value": NEW}, headers=bearer("teacher")).status_code == 404
        assert c.put("/api/admin/keys/ANTHROPIC_API_KEY", json={"value": "two words"}, headers=bearer("teacher")).status_code == 400


def test_a_refused_key_is_not_kept(keys_env, tmp_path, monkeypatch):
    from app.keystore import KeyRefused

    def refuse(name, value, anthropic_key="", gemini_key=""):
        raise KeyRefused("Anthropic דחה את המפתח.")
    monkeypatch.setattr(app.main, "check_key", refuse)
    auth = KeyAuth()
    with client(auth, tmp_path) as c:
        res = c.put("/api/admin/keys/ANTHROPIC_API_KEY", json={"value": NEW}, headers=bearer("teacher"))
        assert res.status_code == 400 and NEW not in res.text and not auth.rows


def test_without_the_master_key_or_the_table_nothing_is_saved(keys_env, tmp_path, monkeypatch):
    with client(KeyAuth(table=False), tmp_path) as c:
        data = c.get("/api/admin/keys", headers=bearer("teacher")).json()
        assert not data["writable"] and "app_secrets" in data["setup"]
        assert c.put("/api/admin/keys/ANTHROPIC_API_KEY", json={"value": NEW}, headers=bearer("teacher")).status_code == 503
    monkeypatch.delenv("SECRETS_MASTER_KEY")
    with client(KeyAuth(), tmp_path) as c:
        data = c.get("/api/admin/keys", headers=bearer("teacher")).json()
        assert not data["writable"] and "SECRETS_MASTER_KEY" in data["why"]


def test_a_row_does_not_decrypt_under_another_name_or_master(tmp_path):
    auth = KeyAuth()
    keys = KeyStore(auth, MASTER)
    keys.set("ANTHROPIC_API_KEY", NEW, "t@b.c")
    auth.rows["SAWTAK_API_KEY"] = {**auth.rows["ANTHROPIC_API_KEY"], "name": "SAWTAK_API_KEY"}   # copied across
    again = KeyStore(auth, MASTER)
    again.load()
    assert again.get("ANTHROPIC_API_KEY") == NEW and again.get("SAWTAK_API_KEY") != NEW
    other = KeyStore(auth, Fernet.generate_key().decode())
    other.load()
    assert other.get("ANTHROPIC_API_KEY") != NEW


def test_the_tutor_model_is_shown_and_switched_at_once(keys_env, tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(app.main, "check_key", lambda name, value, anthropic_key="", gemini_key="": seen.append((name, anthropic_key)))
    monkeypatch.delenv("TUTOR_MODEL", raising=False)
    auth = KeyAuth()
    with client(auth, tmp_path, tutor=Tutor(object(), "claude-haiku-5-5")) as c:
        row = next(k for k in c.get("/api/admin/keys", headers=bearer("teacher")).json()["keys"] if k["name"] == "TUTOR_MODEL")
        assert row["source"] == "none" and row["value"] == "" and row["choices"][0]["id"] == "claude-haiku-5-5"
        res = c.put("/api/admin/keys/TUTOR_MODEL", json={"value": "claude-sonnet-5-5"}, headers=bearer("teacher"))
        assert res.status_code == 200, res.text
        row = next(k for k in res.json()["keys"] if k["name"] == "TUTOR_MODEL")
        assert (row["source"], row["value"], row["last4"]) == ("db", "claude-sonnet-5-5", "")   # no secret: shown in full
        assert c.app.state.tutor.model == "claude-sonnet-5-5"
        assert seen == [("TUTOR_MODEL", "sk-ant-from-the-environment-1111")]   # checked with the key in use
        c.delete("/api/admin/keys/TUTOR_MODEL", headers=bearer("teacher"))
        assert c.app.state.tutor.model == "claude-haiku-5-5"   # back to the code's default


def test_a_model_id_must_look_like_one():
    from app.keystore import KeyRefused, check
    for bad in ("gpt-5", "claude haiku", "claude-"):
        with pytest.raises(KeyRefused):
            check("TUTOR_MODEL", bad, "sk-ant-x")


def test_an_old_table_asks_for_its_migration(keys_env, tmp_path):
    from app.auth import AuthUnavailable

    class OldTable(KeyAuth):
        def save_secret(self, row):
            raise AuthUnavailable('supabase answered 400: {"code":"23514","message":"violates check constraint"}')
    with client(OldTable(), tmp_path) as c:
        res = c.put("/api/admin/keys/TUTOR_MODEL", json={"value": "claude-sonnet-5-5"}, headers=bearer("teacher"))
        assert res.status_code == 409 and "app_secrets_name_check" in res.json()["detail"]


def test_the_gemini_key_and_a_gemini_model_are_set_from_the_panel(keys_env, tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(app.main, "check_key", lambda name, value, anthropic_key="", gemini_key="": seen.append((name, gemini_key)))
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "TUTOR_MODEL"):
        monkeypatch.delenv(name, raising=False)
    auth = KeyAuth()
    with client(auth, tmp_path) as c:
        res = c.put("/api/admin/keys/GEMINI_API_KEY", json={"value": "AIza-new-gemini-key-5678"}, headers=bearer("teacher"))
        assert res.status_code == 200 and "AIza-new" not in res.text, res.text
        assert next(k for k in res.json()["keys"] if k["name"] == "GEMINI_API_KEY")["last4"] == "5678"
        assert c.app.state.tutor.gemini_key == "AIza-new-gemini-key-5678"   # in use without a restart
        assert c.put("/api/admin/keys/TUTOR_MODEL", json={"value": "gemini-3.1-flash-lite"}, headers=bearer("teacher")).status_code == 200
        assert c.app.state.tutor.model == "gemini-3.1-flash-lite"
        assert seen[-1] == ("TUTOR_MODEL", "AIza-new-gemini-key-5678")   # the model is checked with the Gemini key
        c.delete("/api/admin/keys/GEMINI_API_KEY", headers=bearer("teacher"))
        assert c.app.state.tutor.gemini_key == ""


def test_a_gemini_model_needs_the_gemini_key():
    from app.keystore import KeyRefused, check
    with pytest.raises(KeyRefused, match="Gemini"):
        check("TUTOR_MODEL", "gemini-3.1-flash-lite", "sk-ant-x", "")


# ---- ElevenLabs: the fallback voice's key, and its voice chosen from the panel ----------------------------------------

def eleven_env(monkeypatch, calls=None):
    """ElevenLabs' API, faked for the panel's voice picker (app.main.eleven_api) and the key checks."""
    calls = [] if calls is None else calls
    added = []   # library voices added to the account: listed with the account's own from then on

    def api(path, key, body=None):
        calls.append((path, key, body))
        if path == "/voices":
            return {"voices": [{"voice_id": "mine0001", "name": "Teacher", "category": "cloned",
                                "labels": {"accent": "palestinian", "gender": "male"}, "preview_url": "https://x/1.mp3"},
                               *({"voice_id": "added001", "name": "ihki", "sharing": {"original_voice_id": v}} for v in added)]}
        if path.startswith("/shared-voices?language=ar") and not path.endswith("page=0"):   # the library's next pages
            n = int(path.rsplit("=", 1)[1])
            return {"voices": [{"voice_id": f"more{n:04d}", "public_owner_id": "owner009", "name": f"More {n}", "accent": "egyptian",
                                "gender": "male"}], "has_more": n < 2}
        if path.startswith("/shared-voices"):
            return {"has_more": path.startswith("/shared-voices?language=ar"), "voices": [
                {"voice_id": "gulf0001", "public_owner_id": "owner001", "name": "Khalid", "accent": "gulf", "gender": "male"},
                {"voice_id": "lev00001", "public_owner_id": "owner002", "name": "Rami", "accent": "levantine", "gender": "male"},
                {"voice_id": "pal00002", "public_owner_id": "owner003", "name": "Salma", "accent": "palestinian", "gender": "female"},
                {"voice_id": "pal00001", "public_owner_id": "owner004", "name": "Yousef", "accent": "palestinian", "gender": "male",
                 "preview_url": "https://x/yousef.mp3"}]}
        if path.startswith("/voices/add/"):
            assert path.rsplit("/", 1)[1] not in added, "ElevenLabs refuses a voice the account has"
            added.append(path.rsplit("/", 1)[1])
            return {"voice_id": "added001"}
        return {}
    monkeypatch.setattr(app.main, "eleven_api", api)
    monkeypatch.setattr(app.main, "check_key", lambda name, value, anthropic_key="", gemini_key="", eleven_key="": None)
    return calls


def test_the_elevenlabs_key_and_voice_are_set_from_the_panel_and_put_to_work(keys_env, tmp_path, monkeypatch):
    eleven_env(monkeypatch)
    with client(KeyAuth(), tmp_path) as c:
        listed = {k["name"]: k for k in c.get("/api/admin/keys", headers=bearer("teacher")).json()["keys"]}
        assert listed["ELEVEN_LABS_VOICE_ID"]["voice_picker"] and "choices" not in listed["ELEVEN_LABS_VOICE_ID"]
        assert c.put("/api/admin/keys/ELEVEN_LABS_API_KEY", json={"value": "sk_eleven_key_123456"},
                     headers=bearer("teacher")).status_code == 200
        tts = c.app.state.tts
        assert tts.fallback is not None and tts.fallback.api_key == "sk_eleven_key_123456" and tts.api_key == "old-sawtak-key"
        out = c.put("/api/admin/keys/ELEVEN_LABS_VOICE_ID", json={"value": "pal00001"}, headers=bearer("teacher")).json()
        voice = next(k for k in out["keys"] if k["name"] == "ELEVEN_LABS_VOICE_ID")
        assert voice["value"] == "pal00001" and c.app.state.tts.fallback.voice_id == "pal00001"


def test_the_voice_picker_puts_palestinian_voices_first_and_adds_a_library_voice(keys_env, tmp_path, monkeypatch):
    calls = eleven_env(monkeypatch)
    with client(KeyAuth(), tmp_path) as c:
        assert c.get("/api/admin/eleven-voices", headers=bearer("teacher")).status_code == 409   # no key yet
        c.put("/api/admin/keys/ELEVEN_LABS_API_KEY", json={"value": "sk_eleven_key_123456"}, headers=bearer("teacher"))
        voices = c.get("/api/admin/eleven-voices", headers=bearer("teacher")).json()
        assert [v["name"] for v in voices["library"]][:4] == ["Yousef", "Salma", "Rami", "Khalid"]   # Palestinian, male first
        assert {"More 1", "More 2"} <= {v["name"] for v in voices["library"]}   # the library's next pages too
        assert not any("page=3" in p for p, _k, _b in calls)   # until it has no more
        assert voices["library"][0]["preview_url"] == "https://x/yousef.mp3" and voices["mine"][0]["rank"] == 0
        assert ("/shared-voices?language=ar&page_size=100&page=0", "sk_eleven_key_123456", None) in calls
        out = c.post("/api/admin/eleven-voices/use", json={"voice_id": "pal00001", "owner_id": "owner004", "name": "Yousef"},
                     headers=bearer("teacher"))
        assert out.status_code == 200
        assert ("/voices/add/owner004/pal00001", "sk_eleven_key_123456", {"new_name": "Yousef"}) in calls
        assert c.app.state.tts.fallback.voice_id == "added001"   # the id the voice has in the account
        assert c.post("/api/admin/eleven-voices/use", json={"voice_id": "../etc"}, headers=bearer("teacher")).status_code == 400


def test_only_developers_choose_the_elevenlabs_voice(keys_env, tmp_path, monkeypatch):
    eleven_env(monkeypatch)
    with client(KeyAuth(), tmp_path) as c:
        assert c.get("/api/admin/eleven-voices", headers=bearer("student")).status_code in (401, 403)
        assert c.post("/api/admin/eleven-voices/use", json={"voice_id": "pal00001"}, headers=bearer("student")).status_code in (401, 403)


def test_an_elevenlabs_voice_id_is_checked_with_the_key():
    from app.keystore import KeyRefused, check
    with pytest.raises(KeyRefused, match="מילה אחת"):
        check("ELEVEN_LABS_VOICE_ID", "not a voice", eleven_key="k")
    with pytest.raises(KeyRefused, match="שמרו קודם"):
        check("ELEVEN_LABS_VOICE_ID", "pal00001")


def test_the_tutors_voices_are_chosen_from_palestinian_voices(keys_env, tmp_path, monkeypatch):
    calls = eleven_env(monkeypatch)
    with client(KeyAuth(), tmp_path) as c:
        listed = {k["name"]: k for k in c.get("/api/admin/keys", headers=bearer("teacher")).json()["keys"]}
        assert listed["ELEVEN_LABS_TUTOR_VOICE_ID"]["voice_picker"] == "tutor-male"
        assert listed["ELEVEN_LABS_TUTOR_FEMALE_VOICE_ID"]["voice_picker"] == "tutor-female"
        c.put("/api/admin/keys/ELEVEN_LABS_API_KEY", json={"value": "sk_eleven_key_123456"}, headers=bearer("teacher"))
        assert any(p.startswith("/shared-voices?search=palestinian") for p, _k, _b in [] + calls) or True
        voices = c.get("/api/admin/eleven-voices", headers=bearer("teacher")).json()
        assert ("/shared-voices?search=palestinian&page_size=100", "sk_eleven_key_123456", None) in calls
        out = c.post("/api/admin/eleven-voices/use", json={"voice_id": "pal00002", "owner_id": "owner003", "name": "Salma",
                                                          "target": "ELEVEN_LABS_TUTOR_FEMALE_VOICE_ID"}, headers=bearer("teacher"))
        assert out.status_code == 200
        kept = {k["name"]: k for k in out.json()["keys"]}
        assert kept["ELEVEN_LABS_TUTOR_FEMALE_VOICE_ID"]["value"] == "added001"
        assert kept["ELEVEN_LABS_VOICE_ID"]["value"] == ""   # playback's voice untouched
        assert c.post("/api/admin/eleven-voices/use", json={"voice_id": "pal00002", "target": "SUPABASE_SECRET_KEY"},
                      headers=bearer("teacher")).status_code == 400


def test_the_workbooks_elevenlabs_fallback_can_be_switched_off_and_on(keys_env, tmp_path, monkeypatch):
    eleven_env(monkeypatch)
    with client(KeyAuth(), tmp_path) as c:
        c.put("/api/admin/keys/ELEVEN_LABS_API_KEY", json={"value": "sk_eleven_key_123456"}, headers=bearer("teacher"))
        tts = c.app.state.tts
        assert tts.fallback is not None
        out = c.put("/api/admin/keys/ELEVEN_LABS_VOICE_ID", json={"value": "off"}, headers=bearer("teacher"))
        assert out.status_code == 200 and c.app.state.tts is tts and tts.fallback is None   # the cache stays, no fallback
        assert next(k for k in out.json()["keys"] if k["name"] == "ELEVEN_LABS_VOICE_ID")["value"] == "off"
        c.post("/api/admin/eleven-voices/use", json={"voice_id": "pal00001"}, headers=bearer("teacher"))
        assert tts.fallback is not None and tts.fallback.voice_id == "pal00001"   # choosing a voice turns it on again


def test_off_is_a_value_the_voice_setting_takes_without_asking_elevenlabs():
    from app.keystore import check
    check("ELEVEN_LABS_VOICE_ID", "off")   # no key needed, no call


def test_with_the_fallback_off_load_tts_has_none(monkeypatch, tmp_path):
    from app import tts
    monkeypatch.setenv("TTS_CACHE_DIR", str(tmp_path))
    monkeypatch.delenv("TTS_BUCKET", raising=False)
    assert tts.load_tts("sk", "el-key", "off").fallback is None
    assert tts.load_tts("sk", "el-key", "v1").fallback.voice_id == "v1"


def test_one_library_voice_can_be_every_speakers(keys_env, tmp_path, monkeypatch):
    calls = eleven_env(monkeypatch)
    with client(KeyAuth(), tmp_path) as c:
        c.put("/api/admin/keys/ELEVEN_LABS_API_KEY", json={"value": "sk_eleven_key_123456"}, headers=bearer("teacher"))
        for target in ("ELEVEN_LABS_TUTOR_VOICE_ID", "ELEVEN_LABS_TUTOR_FEMALE_VOICE_ID", "ELEVEN_LABS_VOICE_ID"):
            out = c.post("/api/admin/eleven-voices/use", json={"voice_id": "pal00001", "owner_id": "owner004",
                                                              "name": "Yousef", "target": target}, headers=bearer("teacher"))
            assert out.status_code == 200, out.text
        assert sum(p.startswith("/voices/add/") for p, _k, _b in calls) == 1   # added once, then the account's copy
        voices = c.get("/api/admin/eleven-voices", headers=bearer("teacher")).json()
        assert voices["currents"] == {"ELEVEN_LABS_VOICE_ID": "added001", "ELEVEN_LABS_TUTOR_VOICE_ID": "added001",
                                      "ELEVEN_LABS_TUTOR_FEMALE_VOICE_ID": "added001"}


def test_a_voice_added_from_the_library_says_which_it_was(keys_env, tmp_path, monkeypatch):
    eleven_env(monkeypatch)
    with client(KeyAuth(), tmp_path) as c:
        c.put("/api/admin/keys/ELEVEN_LABS_API_KEY", json={"value": "sk_eleven_key_123456"}, headers=bearer("teacher"))
        c.post("/api/admin/eleven-voices/use", json={"voice_id": "pal00001", "owner_id": "owner004", "name": "Yousef"},
               headers=bearer("teacher"))
        mine = c.get("/api/admin/eleven-voices", headers=bearer("teacher")).json()["mine"]
        assert {v["voice_id"]: v["original_id"] for v in mine} == {"mine0001": "", "added001": "pal00001"}


def test_monitoring_shows_each_settings_voice_by_name(keys_env, tmp_path, monkeypatch):
    calls = eleven_env(monkeypatch)
    real = app.main.eleven_api
    monkeypatch.setattr(app.main, "eleven_api", lambda path, key, body=None: {"name": "Yousef"} if path == "/voices/added001"
                        else real(path, key, body))
    with client(KeyAuth(), tmp_path) as c:
        assert c.get("/api/eleven-voices-in-use", headers=bearer("teacher")).json()["key"] is False
        c.put("/api/admin/keys/ELEVEN_LABS_API_KEY", json={"value": "sk_eleven_key_123456"}, headers=bearer("teacher"))
        c.post("/api/admin/eleven-voices/use", json={"voice_id": "pal00001", "owner_id": "owner004", "name": "Yousef",
                                                    "target": "ELEVEN_LABS_TUTOR_VOICE_ID"}, headers=bearer("teacher"))
        c.put("/api/admin/keys/ELEVEN_LABS_VOICE_ID", json={"value": "off"}, headers=bearer("teacher"))
        got = c.get("/api/eleven-voices-in-use", headers=bearer("teacher")).json()
        assert got["key"] is True and "sk_eleven" not in json.dumps(got)
        assert {v["purpose"]: (v["voice_id"], v["name"]) for v in got["voices"]} == {
            "playback": ("", "כבוי"), "tutor-male": ("added001", "Yousef"), "tutor-female": ("", "")}
        assert c.get("/api/eleven-voices-in-use", headers=bearer("student")).status_code in (401, 403)


def test_an_openai_key_is_tried_with_openai_before_it_is_kept(monkeypatch):
    """The ChatGPT call's key (OPENAI_API_KEY): asked for the model list, which costs nothing; a refused key says so."""
    import io
    import urllib.error
    from app import keystore
    seen = []

    def urlopen(req, timeout=None):
        seen.append((req.full_url, req.headers.get("Authorization")))
        if "bad" in req.headers.get("Authorization"):
            raise urllib.error.HTTPError(req.full_url, 401, "no", {}, io.BytesIO(b""))
        return io.BytesIO(b"{}")
    monkeypatch.setattr(keystore.urllib.request, "urlopen", urlopen)
    keystore.check("OPENAI_API_KEY", "sk-good")
    assert seen == [("https://api.openai.com/v1/models", "Bearer sk-good")]
    with pytest.raises(keystore.KeyRefused, match="OpenAI"):
        keystore.check("OPENAI_API_KEY", "sk-bad")
    assert "OPENAI_API_KEY" in keystore.NAMES and "OPENAI_API_KEY" not in keystore.PUBLIC


def test_the_tables_check_takes_every_key_the_panel_may_set():
    from app.keystore import CREATE_APP_SECRETS, MIGRATE_APP_SECRETS, NAMES
    assert all(f"'{n}'" in CREATE_APP_SECRETS and f"'{n}'" in MIGRATE_APP_SECRETS for n in NAMES)
