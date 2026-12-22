"""Push notifications: each morning, a reminder of the day's daily video (see "Daily videos" in auth.py).

A student turns them on from the daily videos' screen. The browser gives a subscription (an address of its push service
and two keys), kept in the Supabase table `push_subs` with the account's email; only the server's secret key reads it.
Every few minutes the server looks whether it is PUSH_HOUR or later in Jerusalem; if so, each subscription whose account
has a daily video today (a class's student or teacher, or, for a staff account, any class's) and was not reminded today
gets one notification. A subscription the push service no longer knows (404/410) is deleted.

On an iPhone the browser sends them only from the app added to the home screen (iOS 16.4 and later).

Env:  VAPID_PRIVATE_KEY  (the server's push key; make one with  python -m app.push  and keep it as a Space secret.
                          Changing it drops every subscription: each device has to turn the reminders on again.)
      VAPID_SUBJECT      (a contact the push services may write to, "mailto:..."; default: the first developer's email)
      PUSH_HOUR          (the hour of the reminder in Jerusalem, 0-23; default 8)
      STATUS_PUSH_HOUR   (the hour of the developers' morning status in Jerusalem, 0-23; default 8; "off" turns it off)
      STREAK_PUSH_HOUR   (the hour of the evening streak reminder in Jerusalem, 0-23; default 19; "off" turns it off)

The evening streak reminder (streak_payload, remind_streaks, streak_loop): an account whose practice streak is at least
STREAK_MIN days and who has not practised yet today gets one notification that evening, so the streak is not lost.
Its tap opens "/?from=push-streak", and the page reports the open (POST /api/push/opened), so the system events show
how many were sent and how many were opened.

The developers' morning status (status_payload, status_loop) goes to the devices of DEVELOPER_EMAILS: is everything up,
how many errors the server saw yesterday, and yesterday's activity.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import urllib.parse
from datetime import date, datetime
from typing import Callable

from .auth import AuthUnavailable

log = logging.getLogger("ihki.push")
CHECK_EVERY = 300   # seconds between looks at the clock
MAX_ENDPOINT = 1000
CREATE_PUSH_SUBS = ("create table public.push_subs (endpoint text primary key, email text not null, p256dh text not null, "
                    "auth text not null, every_class boolean not null default false, last_daily date, last_streak date, "
                    "created_at timestamptz not null default now()); "
                    "alter table public.push_subs enable row level security; "
                    "revoke all on public.push_subs from anon, authenticated;")
MIGRATE_STREAK = "alter table public.push_subs add column if not exists last_streak date; notify pgrst, 'reload schema';"
STREAK_MIN = 2   # days: a shorter streak is not worth an evening notification


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def new_private_key() -> str:
    """A new VAPID private key, as VAPID_PRIVATE_KEY keeps it: the raw 32 bytes, base64url."""
    from cryptography.hazmat.primitives.asymmetric import ec
    return _b64(ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value.to_bytes(32, "big"))


def public_key(private: str) -> str:
    """The browser's applicationServerKey for this private key: the uncompressed point, base64url."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    raw = base64.urlsafe_b64decode(private + "=" * (-len(private) % 4))
    key = ec.derive_private_key(int.from_bytes(raw, "big"), ec.SECP256R1())
    return _b64(key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))


class Push:
    def __init__(self, auth, private: str = "", subject: str = "", hour: int = 8):
        self.auth, self.private, self.subject, self.hour = auth, private.strip(), subject, hour
        self.public, self.why = "", ""   # why: what keeps the reminders off, in words for the page
        if not self.private:
            self.why = "VAPID_PRIVATE_KEY is not set"
        elif not getattr(auth, "secret", ""):
            self.why = "SUPABASE_SECRET_KEY is not set"
        elif not callable(getattr(auth, "_admin", None)):
            # Small test/deployment adapters may support sign-in or key storage without
            # implementing the private PostgREST access required by push subscriptions.
            self.why = "push subscription storage is not supported"
        else:
            try:
                self.public = public_key(self.private)
            except ValueError as e:
                log.error("VAPID_PRIVATE_KEY is not a valid key: push reminders are off (%s)", e)
                self.why = "VAPID_PRIVATE_KEY is not a valid key"

    @property
    def on(self) -> bool:
        return not self.why

    # the table
    def _rows(self, query: str = "") -> list[dict]:
        try:
            return self.auth._admin("/rest/v1/push_subs?select=*" + query) or []
        except AuthUnavailable as e:
            if "answered 404" in str(e):
                raise AuthUnavailable(f"the table push_subs is missing; run in Supabase's SQL editor: {CREATE_PUSH_SUBS}") from e
            raise

    def save(self, email: str, sub: dict, every_class: bool) -> None:
        """Keeps a browser's subscription, raising ValueError when it is not one."""
        endpoint, keys = str(sub.get("endpoint") or ""), sub.get("keys") or {}
        if not endpoint.startswith("https://") or len(endpoint) > MAX_ENDPOINT or not isinstance(keys, dict):
            raise ValueError("not a push subscription")
        p256dh, auth = str(keys.get("p256dh") or ""), str(keys.get("auth") or "")
        if not (0 < len(p256dh) <= 200 and 0 < len(auth) <= 100):
            raise ValueError("not a push subscription")
        self._rows("&limit=0")   # a missing table is told in words that say how to make it
        self.auth._admin("/rest/v1/push_subs?on_conflict=endpoint", "POST",
                         {"endpoint": endpoint, "email": email.lower(), "p256dh": p256dh, "auth": auth,
                          "every_class": every_class}, prefer="resolution=merge-duplicates,return=minimal")

    def delete(self, endpoint: str, email: str | None = None) -> None:
        q = {"endpoint": f"eq.{endpoint}", **({"email": f"eq.{email.lower()}"} if email else {})}
        self.auth._admin("/rest/v1/push_subs?" + urllib.parse.urlencode(q), "DELETE", prefer="return=minimal")

    def _sent(self, endpoint: str, day: str, column: str = "last_daily") -> None:
        self.auth._admin("/rest/v1/push_subs?" + urllib.parse.urlencode({"endpoint": f"eq.{endpoint}"}), "PATCH",
                         {column: day}, prefer="return=minimal")

    # sending
    def send(self, row: dict, payload: dict) -> bool:
        """One notification; False when it did not go (a subscription that is gone is deleted)."""
        from pywebpush import WebPushException, webpush
        try:
            webpush({"endpoint": row["endpoint"], "keys": {"p256dh": row["p256dh"], "auth": row["auth"]}},
                    json.dumps(payload, ensure_ascii=False), vapid_private_key=self.private,
                    vapid_claims={"sub": self.subject}, ttl=12 * 3600, timeout=15)
            return True
        except WebPushException as e:
            status = getattr(e.response, "status_code", None)
            if status in (404, 410):
                log.info("push subscription of %s is gone: deleted", row.get("email"))
                try:
                    self.delete(row["endpoint"])
                except AuthUnavailable as e2:
                    log.warning("push subscription not deleted: %s", e2)
            else:
                log.warning("push to %s failed: %s", row.get("email"), e)
        except Exception as e:   # a network failure: tried again on the next look
            log.warning("push to %s failed: %s", row.get("email"), e)
        return False

    def every(self) -> list[dict]:
        """Every subscription (an admin's message goes to some of them)."""
        return self._rows()

    def send_many(self, rows: list[dict], message: dict) -> int:
        """One notification to each, a few at a time; how many went."""
        from concurrent.futures import ThreadPoolExecutor
        if not rows:
            return 0
        with ThreadPoolExecutor(max_workers=min(8, len(rows))) as pool:
            return sum(pool.map(lambda r: self.send(r, message), rows))

    def notify(self, emails: set[str], message: dict) -> int:
        """One notification to every device of these accounts; how many went."""
        wanted = {e.lower() for e in emails}
        return self.send_many([r for r in self.every() if r.get("email", "").lower() in wanted], message)

    def mine(self, email: str) -> list[dict]:
        return self._rows("&" + urllib.parse.urlencode({"email": f"eq.{email.lower()}"}))

    def remind(self, today_of: Callable[[str, bool], list[dict]], day: str) -> int:
        """Sends the day's reminder to each subscription not reminded on `day`; how many went.
        `today_of(email, every_class)` gives the daily videos that account has on that day."""
        sent = 0
        for row in self._rows("&" + urllib.parse.urlencode({"or": f"(last_daily.is.null,last_daily.lt.{day})"})):
            videos = today_of(row["email"], bool(row.get("every_class")))
            if not videos:
                continue
            if self.send(row, payload(videos)):
                sent += 1
                self._sent(row["endpoint"], day)
        return sent

    def remind_streaks(self, streaks_of: Callable[[set[str]], dict[str, dict]], day: str) -> int:
        """Sends the evening streak reminder (see streak_payload) to each subscription not reminded on `day`; how many went.
        `streaks_of(emails)` gives each account's practice streak ({"current", "last", ...}, see main.practice_streak);
        an account it leaves out gets nothing."""
        try:
            rows = self._rows("&" + urllib.parse.urlencode({"or": f"(last_streak.is.null,last_streak.lt.{day})"}))
        except AuthUnavailable as e:
            if "last_streak" in str(e):
                raise AuthUnavailable(f"push_subs has no column last_streak; run in Supabase's SQL editor: {MIGRATE_STREAK}") from e
            raise
        if not rows:
            return 0
        streaks = streaks_of({r["email"].lower() for r in rows})
        sent = 0
        for row in rows:
            msg = streak_payload(streaks.get(row["email"].lower()), day)
            if msg is None:   # nothing to remind of, and nothing will be later today: practised already, or no streak
                # that practising today would not itself keep. Marked as looked at, so the next rounds (every
                # CHECK_EVERY until midnight) read no one's practice again; only a send that failed is tried again
                self._sent(row["endpoint"], day, "last_streak")
            elif self.send(row, msg):
                sent += 1
                self._sent(row["endpoint"], day, "last_streak")
        return sent


MAX_TITLE, MAX_BODY = 60, 240


def message(title: str, body: str) -> dict:
    """An admin's notification; ValueError when it is empty or too long. Each has its own tag, so one does not replace another.
    Its tap opens the app with the message in the address ("from=push-msg"), and the app shows it again in a window."""
    title, body = " ".join(title.split()), body.strip()
    if not title or len(title) > MAX_TITLE or len(body) > MAX_BODY:
        raise ValueError(f"a title of 1-{MAX_TITLE} characters, and a message of up to {MAX_BODY}")
    url = "/?" + urllib.parse.urlencode({"from": "push-msg", "title": title, "body": body})
    return {"title": title, "body": body, "url": url, "tag": f"msg-{datetime.now().timestamp():.0f}"}


VIDEO_TITLE = "🎬 סרטון חדש מחכה לכם"


def video_message(title: str, body: str, ref: str, video_title: str) -> dict:
    """An admin's notification of one video (`ref`: "lib-<id>" of the library or "daily-<id>" of the daily videos): a tap
    opens the app on it. The title and the message may be left empty: a set title, and the video's name."""
    msg = message(" ".join(title.split()) or VIDEO_TITLE, body.strip() or video_title)
    return {**msg, "url": f"/?video={ref}", "tag": f"video-{ref}"}


def payload(videos: list[dict]) -> dict:
    """What the service worker shows: the day's video (or how many there are)."""
    body = videos[0]["title"] if len(videos) == 1 else f"{len(videos)} סרטונים חדשים: " + " · ".join(v["title"] for v in videos)
    return {"title": "🎬 הסרטון היומי מחכה לכם", "body": body, "url": "/?view=daily", "tag": "daily-video"}


def streak_payload(streak: dict | None, day: str) -> dict | None:
    """The evening reminder for one account's streak, or None when there is nothing to remind of: no streak of at least
    STREAK_MIN days, or the account practised already on `day`. When yesterday was missed, practising today is what lets
    the streak's free day (יום חופש) keep it, and the message says so."""
    if not streak or streak.get("current", 0) < STREAK_MIN or not streak.get("last") or streak["last"] >= day:
        return None
    missed = (date.fromisoformat(day) - date.fromisoformat(streak["last"])).days >= 2
    body = ("אתמול לא היה תרגול, אבל אם תתרגלו היום יום החופש ישמור על הרצף." if missed
            else "עוד לא תרגלתם היום. כמה דקות של תרגול ושומרים עליו.")
    return {"title": f"🔥 רצף של {streak['current']} ימים", "body": body, "url": "/?from=push-streak", "tag": "streak"}


async def streak_loop(push: Push, streaks_of: Callable[[set[str]], dict[str, dict]], now: Callable[[], datetime],
                      hour: int, logged: Callable[[int], None] = lambda n: None) -> None:
    """Looks at the clock every CHECK_EVERY seconds and sends the streak reminders from `hour` on (each device once a
    day, kept in push_subs.last_streak). `logged(n)` is told how many went, in each round that sent any."""
    while True:
        try:
            t = now()
            if t.hour >= hour:
                n = await asyncio.to_thread(push.remind_streaks, streaks_of, t.date().isoformat())
                if n:
                    log.info("streak reminders sent: %d", n)
                    logged(n)
        except AuthUnavailable as e:
            log.warning("streak reminders not sent: %s", e)
        except Exception:
            log.exception("streak reminders failed")
        await asyncio.sleep(CHECK_EVERY)


async def loop(push: Push, today_of: Callable[[str, bool], list[dict]], now: Callable[[], datetime]) -> None:
    """Looks at the clock every CHECK_EVERY seconds and sends the day's reminders from PUSH_HOUR on."""
    while True:
        try:
            t = now()
            if t.hour >= push.hour:
                n = await asyncio.to_thread(push.remind, today_of, t.date().isoformat())
                if n:
                    log.info("daily video reminders sent: %d", n)
        except AuthUnavailable as e:
            log.warning("daily video reminders not sent: %s", e)
        except Exception:
            log.exception("daily video reminders failed")
        await asyncio.sleep(CHECK_EVERY)


def funnel(rows: list[dict], people: set[str] | None, steps: tuple[str, ...], places: tuple[str, ...]) -> dict:
    """The offer to turn the reminders on, counted in people: `rows` are its events ({"actor_email", "details": {"step",
    "where"}}), `people` the emails to count (None: everyone). A person is counted once in a step, and once in a step
    of a place, however many times the offer came up."""
    by_step = {s: set() for s in steps}
    by_place = {w: {s: set() for s in steps} for w in places}
    for row in rows:
        details, who = row.get("details") or {}, str(row.get("actor_email") or "").lower()
        step, where = details.get("step"), details.get("where")
        if not who or step not in by_step or where not in by_place or (people is not None and who not in people):
            continue
        by_step[step].add(who); by_place[where][step].add(who)
    return {"steps": {s: len(v) for s, v in by_step.items()},
            "places": {w: {s: len(v) for s, v in d.items()} for w, d in by_place.items()}}


def feedback_message(row: dict, labels: dict[str, str]) -> dict:
    """The developers' notification for one feedback note (see feedback.py): its kind and rating in the title, then who
    sent it, from which screen, and the first words. Each has its own tag, so one does not replace another."""
    stars = f" {'★' * row['rating']}" if row.get("rating") else ""
    where = " · ".join(x for x in (row.get("email"), row.get("screen")) if x)
    body = "\n".join(x for x in (where, row.get("message") or "") if x)
    return {"title": f"💬 {labels.get(row.get('kind'), 'משוב')}{stars}"[:MAX_TITLE], "body": body[:MAX_BODY],
            "url": "/", "tag": f"feedback-{datetime.now().timestamp():.3f}"}


def status_payload(report: dict) -> dict:
    """The developers' morning status: one verdict line, then the numbers.
    `report`: {"components": {name: state}, "build": str, "errors": {category: n} | None,
               "activity": {"attempts", "active_students"} | None}."""
    broken = [k for k, v in (report.get("components") or {}).items() if v not in ("healthy", "not_configured")]
    errors = report.get("errors")
    total = sum(errors.values()) if errors is not None else None
    if broken:
        title = "🔴 ihki: " + ", ".join(broken) + " down"
    elif total:
        title = f"⚠️ ihki: {total} errors yesterday"
    else:
        title = "✅ ihki OK"
    lines = [f"build {report.get('build') or '?'}"]
    if errors is None:
        lines.append("errors: unknown")
    elif total:
        top = sorted(((n, k) for k, n in errors.items() if n), reverse=True)[:3]
        lines.append("errors: " + ", ".join(f"{k} {n}" for n, k in top))
    else:
        lines.append("no errors yesterday")
    act = report.get("activity")
    if act is not None:
        lines.append(f"yesterday: {act.get('active_students', 0)} students, {act.get('attempts', 0)} attempts")
    return {"title": title[:MAX_TITLE], "body": "\n".join(lines)[:MAX_BODY], "url": "/",
            "tag": "status"}


async def status_loop(push: Push, recipients: Callable[[], set[str]], report: Callable[[], dict],
                      now: Callable[[], datetime], hour: int) -> None:
    """Once a day, in the hour from `hour`:00 in Jerusalem, sends the status to the devices of `recipients()`.
    Kept in memory only, so a restart during that hour may send it a second time."""
    sent_on = None
    while True:
        try:
            t = now()
            day = t.date()
            if t.hour == hour and sent_on != day:
                emails = {e.lower() for e in recipients()}
                rows = [r for r in await asyncio.to_thread(push.every) if r.get("email", "").lower() in emails]
                msg = status_payload(await asyncio.to_thread(report))
                n = await asyncio.to_thread(push.send_many, rows, msg)
                sent_on = day
                log.info("morning status sent to %d of %d devices: %s", n, len(rows), msg["title"])
        except AuthUnavailable as e:
            log.warning("morning status not sent: %s", e)
        except Exception:
            log.exception("morning status failed")
        await asyncio.sleep(CHECK_EVERY)


def load_push(auth) -> Push | None:
    if auth is None:
        return None
    subject = os.environ.get("VAPID_SUBJECT", "").strip()
    if not subject:
        dev = sorted(getattr(auth, "developers", ()) or getattr(auth, "teachers", ()))
        subject = f"mailto:{dev[0]}" if dev else "mailto:admin@example.com"
    try:
        hour = max(0, min(23, int(os.environ.get("PUSH_HOUR", "8"))))
    except ValueError:
        hour = 8
    push = Push(auth, os.environ.get("VAPID_PRIVATE_KEY", ""), subject, hour)
    log.info("daily video reminders: %s", f"on, at {hour}:00" if push.on else f"off ({push.why})")
    return push


if __name__ == "__main__":
    key = new_private_key()
    print(f"VAPID_PRIVATE_KEY={key}\n# its public key (the page reads it from the server): {public_key(key)}")
