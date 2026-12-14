"""The path's stations that are neither a video nor practice (note #84), placed in a lesson as a video or a text is:

  share   a title, a text with a link, and a "שתף" button: the phone's share menu (navigator.share), or a copy
  action  a text and an "אישור" button: the press is sent to the panel's webhook (STATIONS_WEBHOOK_URL, a Make
          scenario that opens a lead) with who pressed it; each student presses once and then reads "קיבלנו, נחזור אליך"
  record  a text and a recorder: the student's voice message is kept privately and the webhook gets a private link
          to hear it; the panel lists the messages to the accounts given `stations.recordings` and the developers

A station is a row of the Supabase table `stations`; what a student did at one is a row of `station_responses`, one per
student and station (the table's unique key keeps a second press out even from two tabs at once).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import threading
import urllib.error
import urllib.request
from datetime import datetime, timezone

log = logging.getLogger("ihki.stations")

KINDS = {"share": "שיתוף", "action": "כפתור אישור", "record": "הקלטה"}
MAX_TITLE, MAX_BODY = 80, 1000
MAX_AUDIO = 5 * 1024 * 1024   # about five minutes of a phone's webm/opus or mp4/aac
AUDIO_TYPES = {"audio/webm": "webm", "audio/ogg": "ogg", "audio/mp4": "m4a", "audio/mpeg": "mp3", "audio/aac": "aac",
               "audio/wav": "wav", "audio/x-m4a": "m4a"}
BUCKET = "stations"
WEBHOOK_TIMEOUT = 10
CREATE_STATIONS = (
    "create table public.stations (id bigint generated always as identity primary key, lesson text not null, "
    "kind text not null check (kind in ('share','action','record')), title text not null, body text not null default '', "
    "pos int, ord int not null default 0, created_at timestamptz not null default now()); "
    "alter table public.stations enable row level security; "
    "create table public.station_responses (id bigint generated always as identity primary key, "
    "station bigint not null references public.stations(id) on delete cascade, user_id text not null, "
    "email text not null default '', name text not null default '', class_name text not null default '', "
    "lesson text not null default '', kind text not null default '', audio text, sent boolean not null default false, "
    "created_at timestamptz not null default now(), unique (station, user_id)); "
    "alter table public.station_responses enable row level security; notify pgrst, 'reload schema';")


def clean_station(kind: str, title: str, body: str) -> tuple[str, str, str]:
    """A station's kind, title and text as kept, or ValueError with what is wrong, in Hebrew."""
    kind, title, body = str(kind or "").strip(), " ".join(str(title or "").split()), str(body or "").strip()
    if kind not in KINDS:
        raise ValueError("סוג התחנה הוא share (שיתוף), action (כפתור אישור) או record (הקלטה)")
    if not title or len(title) > MAX_TITLE:
        raise ValueError(f"לתחנה צריך כותרת (עד {MAX_TITLE} תווים)")
    if not body or len(body) > MAX_BODY:
        raise ValueError(f"לתחנה צריך טקסט (עד {MAX_BODY} תווים)")
    return kind, title, body


def sign(secret: str, response_id: int) -> str:
    """The token of a recording's private link: whoever has the link hears that one recording, and nothing else."""
    return hmac.new(f"ihki-station-recording:{secret}".encode(), str(int(response_id)).encode(),
                    hashlib.sha256).hexdigest()[:32]


def signed(secret: str, response_id: int, token: str) -> bool:
    return bool(secret and token) and hmac.compare_digest(sign(secret, response_id), str(token))


def payload(event: str, station: dict, user: dict, class_name: str, at: datetime | None = None,
            listen_url: str = "") -> dict:
    """What the webhook gets: the event (station_action or station_recording), who, where, and when."""
    return {"event": event, "email": user.get("email") or "", "name": user.get("name") or "",
            "class": class_name, "lesson": station.get("lesson") or "", "station": station.get("id"),
            "station_kind": station.get("kind") or "", "station_title": station.get("title") or "",
            "time": (at or datetime.now(timezone.utc)).isoformat(timespec="seconds"),
            **({"listen_url": listen_url} if listen_url else {})}


def post(url: str, body: dict) -> bool:
    """Sends one event to the webhook; True when it took it. A failure is logged, never raised."""
    if not url:
        return False
    req = urllib.request.Request(url, method="POST", data=json.dumps(body, ensure_ascii=False).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": "ihki/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=WEBHOOK_TIMEOUT) as res:
            return 200 <= res.status < 300
    except (urllib.error.URLError, OSError, ValueError) as e:
        log.warning("station webhook not reached (%s): %s", body.get("event"), e)
        return False


def post_later(url: str, body: dict, done=None) -> None:
    """Sends in the background, so the student's press answers at once; `done(ok)` is called after."""
    def run():
        ok = post(url, body)
        if done:
            try:
                done(ok)
            except Exception as e:   # noting it was sent is a convenience; the event itself went or was logged
                log.warning("station response not marked sent: %s", e)
    threading.Thread(target=run, name="ihki-station-webhook", daemon=True).start()
