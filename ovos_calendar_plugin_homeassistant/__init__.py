"""ovos-calendar-plugin-homeassistant: Home Assistant's calendars and to-do lists.

Home Assistant's ``calendar`` and ``todo`` entities become calendars and lists
for ovos-PHAL-plugin-calendar. Home Assistant already brings Google Calendar,
CalDAV, Microsoft 365, Todoist, Bring!, its own local calendar and shopping
list and more - so a house with Home Assistant gets them all here.

**One login.** The same as the home's Home Assistant brand
(ovos-home-plugin-homeassistant), in this order:

1. the source's own ``url`` with a token (kept as a secret by the manager, or
   ``token`` in mycroft.conf) - only if you want another Home Assistant;
2. a ``credentials_file``: a JSON file with ``url`` and ``token``, such as
   Emkay Home's ``ha.json``;
3. ovos-phal-plugin-ha-link's ``url`` and ``token`` in mycroft.conf.

Reading is Home Assistant's REST API (``/api/states``, ``/api/calendars``,
``todo.get_items``). Writing goes as far as each entity allows (its
``supported_features``): events are added, changed and removed through the
WebSocket API (``calendar/event/*`` - only there can an event be changed or
removed), list items through the ``todo`` services.

A recurring event is answered as its occurrences, all with the series' id.
Changing one changes it from that occurrence on; removing one removes the
series.

Configuration (the manager's ``sources.homeassistant``)::

    {"url": "http://homeassistant.local:8123",      # only for another HA
     "credentials_file": "/data/ha.json",            # optional
     "people": {"calendar.emil": "Emil"}}            # whose a calendar is
"""
from __future__ import annotations

import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from ovos_phal_plugin_calendar.source import CalendarSource, SourceError
from ovos_phal_plugin_calendar.times import local_tz, parse

TIMEOUT = 15
STATES_FOR = 60                 # seconds the entity list is kept before asking again
POLL_DAYS = 31                  # how far ahead poll() looks for changed events

# supported_features of calendar and todo entities (Home Assistant's own numbers)
CAL_CREATE, CAL_DELETE, CAL_UPDATE = 1, 2, 4
TODO_CREATE, TODO_DELETE, TODO_UPDATE = 1, 2, 4


def credentials(config: dict, secrets: Optional[dict] = None) -> tuple[str, str]:
    """(url, token): the source's own, a credentials file, or ha-link's - as the home's brand."""
    url = config.get("url")
    token = (secrets or {}).get("token") or config.get("token")
    if url and token:
        return url.rstrip("/"), token
    path = config.get("credentials_file")
    if path:
        try:
            data = json.loads(Path(path).expanduser().read_text())
            if data.get("url") and data.get("token"):
                return data["url"].rstrip("/"), data["token"]
        except (OSError, ValueError):
            pass
    try:
        from ovos_config import Configuration
        link = Configuration().get("PHAL", {}).get("ovos-phal-plugin-ha-link", {})
        if link.get("url") and link.get("token"):
            return link["url"].rstrip("/"), link["token"]
    except Exception:  # noqa: BLE001 - no ovos-config, or no link
        pass
    return "", ""


def _when(value: dict) -> str:
    """Home Assistant's {"dateTime": …} or {"date": …} as the contract's ISO text."""
    if isinstance(value, dict):
        value = value.get("dateTime") or value.get("date")
    return str(value or "")


def _ha_time(value) -> str:
    """A contract time for Home Assistant: a date as it is, a datetime with its offset."""
    when = parse(value)
    if isinstance(when, datetime):
        if when.tzinfo is None:
            when = when.replace(tzinfo=local_tz())
        return when.isoformat()
    return when.isoformat()


def _digest(data) -> str:
    return hashlib.sha1(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()


class HomeAssistantSource(CalendarSource):
    name = "homeassistant"
    display_name = "Home Assistant"
    lists_too = True

    def __init__(self, config=None, secrets=None, state_dir=None, bus=None):
        super().__init__(config, secrets, state_dir, bus)
        self.url, self.token = credentials(self.config, self.secrets)
        self.people = dict(self.config.get("people") or {})
        self._states: tuple[float, list] = (0.0, [])
        self._seen: dict[str, dict] = {}         # event id -> the last occurrence answered
        self._digests: dict[str, str] = {}       # calendar or list id -> what poll() saw

    # ---- talking to Home Assistant --------------------------------------------------
    def _http(self, method: str, path: str, body=None):
        if not self.url or not self.token:
            raise SourceError("source_unavailable", "no Home Assistant connection")
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method=method,
                                     headers={"Authorization": f"Bearer {self.token}",
                                              "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            text = e.read().decode(errors="replace")[:200]
            if e.code in (401, 403):
                raise SourceError("source_unavailable", "Home Assistant refused the token")
            if e.code == 404:
                raise SourceError("not_found", path)
            if e.code == 400:
                raise SourceError("invalid", text or "Home Assistant said no")
            raise SourceError("source_unavailable", f"Home Assistant answered {e.code}")
        except (urllib.error.URLError, OSError) as e:
            raise SourceError("source_unavailable", f"Home Assistant can't be reached: {e}")
        try:
            return json.loads(raw) if raw else None
        except ValueError:
            raise SourceError("source_unavailable", "Home Assistant's answer isn't JSON")

    def _ws(self, msg: dict):
        """One command over Home Assistant's WebSocket API (for changing calendar events)."""
        if not self.url or not self.token:
            raise SourceError("source_unavailable", "no Home Assistant connection")
        try:
            import websocket          # websocket-client
        except ImportError:
            raise SourceError("read_only", "changing events needs websocket-client")
        ws_url = self.url.replace("http://", "ws://", 1).replace("https://", "wss://", 1) + "/api/websocket"
        try:
            conn = websocket.create_connection(ws_url, timeout=TIMEOUT)
        except Exception as e:  # noqa: BLE001 - every way of not getting there
            raise SourceError("source_unavailable", f"Home Assistant can't be reached: {e}")
        try:
            if json.loads(conn.recv()).get("type") != "auth_required":
                raise SourceError("source_unavailable", "not Home Assistant's WebSocket API")
            conn.send(json.dumps({"type": "auth", "access_token": self.token}))
            if json.loads(conn.recv()).get("type") != "auth_ok":
                raise SourceError("source_unavailable", "Home Assistant refused the token")
            conn.send(json.dumps({**msg, "id": 1}))
            while True:
                reply = json.loads(conn.recv())
                if reply.get("id") == 1 and reply.get("type") == "result":
                    break
        except SourceError:
            raise
        except Exception as e:  # noqa: BLE001
            raise SourceError("source_unavailable", f"Home Assistant: {e}")
        finally:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass
        if not reply.get("success"):
            err = reply.get("error") or {}
            code = "not_found" if err.get("code") == "not_found" else "invalid"
            raise SourceError(code, err.get("message") or "Home Assistant said no")
        return reply.get("result")

    def _service(self, domain: str, service: str, data: dict, response: bool = False):
        path = f"/api/services/{domain}/{service}" + ("?return_response" if response else "")
        return self._http("POST", path, data)

    def _entities(self, domain: str) -> list:
        at, states = self._states
        if time.time() - at > STATES_FOR:
            states = self._http("GET", "/api/states") or []
            self._states = (time.time(), states)
        return [s for s in states if str(s.get("entity_id", "")).startswith(domain + ".")]

    def _features(self, entity_id: str) -> int:
        for s in self._entities(entity_id.split(".", 1)[0]):
            if s["entity_id"] == entity_id:
                try:
                    return int((s.get("attributes") or {}).get("supported_features") or 0)
                except (TypeError, ValueError):
                    return 0
        raise SourceError("not_found", entity_id)

    def _can(self, entity_id: str, feature: int) -> None:
        if not self._features(entity_id) & feature:
            raise SourceError("read_only", entity_id)

    # ---- calendars -------------------------------------------------------------------
    def calendars(self) -> list:
        out = []
        for s in self._entities("calendar"):
            eid = s["entity_id"]
            attrs = s.get("attributes") or {}
            out.append({"id": eid, "title": attrs.get("friendly_name") or eid, "kind": "events",
                        "writable": bool(self._features(eid) & CAL_CREATE), "person": self.people.get(eid)})
        return out

    def _fetch(self, calendar_id: str, start: datetime, end: datetime) -> list:
        q = urllib.parse.urlencode({"start": start.isoformat(), "end": end.isoformat()})
        return self._http("GET", f"/api/calendars/{urllib.parse.quote(calendar_id)}?{q}") or []

    def _event(self, calendar_id: str, raw: dict) -> dict:
        start, end = _when(raw.get("start")), _when(raw.get("end"))
        uid = raw.get("uid")
        ev = {"id": f"{calendar_id}/{uid}" if uid else f"{calendar_id}/@{start}",
              "calendar": calendar_id, "title": raw.get("summary") or "", "start": start,
              "all_day": not isinstance(parse(start), datetime)}
        if end:
            ev["end"] = end
        if raw.get("location"):
            ev["where"] = raw["location"]
        if raw.get("description"):
            ev["notes"] = raw["description"]
        if raw.get("rrule") or raw.get("recurrence_id"):
            ev["recurring"] = True
        if uid:
            self._seen[ev["id"]] = dict(ev, _recurrence_id=raw.get("recurrence_id"), _rrule=raw.get("rrule"))
        return ev

    def events(self, calendar_id, start, end) -> list:
        return [self._event(calendar_id, raw) for raw in self._fetch(calendar_id, start, end)]

    @staticmethod
    def _split(event_id: str) -> tuple[str, str]:
        calendar_id, _, uid = str(event_id).partition("/")
        if not uid or uid.startswith("@"):
            raise SourceError("read_only", event_id)          # Home Assistant gave it no uid
        return calendar_id, uid

    @staticmethod
    def _ha_event(event: dict) -> dict:
        start = parse(event["start"])
        if event.get("end"):
            end = parse(event["end"])
        elif isinstance(start, datetime):
            end = start + timedelta(hours=1)                  # Home Assistant wants an end
        else:
            end = start + timedelta(days=1)
        ev = {"summary": event.get("title") or "", "dtstart": _ha_time(start), "dtend": _ha_time(end)}
        if event.get("where"):
            ev["location"] = event["where"]
        if event.get("notes"):
            ev["description"] = event["notes"]
        if event.get("repeat"):
            ev["rrule"] = event["repeat"]
        return ev

    def add_event(self, calendar_id: str, event: dict) -> dict:
        self._can(calendar_id, CAL_CREATE)
        ev = self._ha_event(event)
        self._ws({"type": "calendar/event/create", "entity_id": calendar_id, "event": ev})
        # Home Assistant doesn't answer the new event's uid: find it where it was put
        start = parse(ev["dtstart"])
        first = start if isinstance(start, datetime) else datetime.combine(start, datetime.min.time(),
                                                                           tzinfo=local_tz())
        for raw in self._fetch(calendar_id, first - timedelta(minutes=1), first + timedelta(days=1)):
            found = self._event(calendar_id, raw)
            if found["title"] == ev["summary"] and parse(found["start"]) == start:
                if event.get("repeat"):
                    found["repeat"] = event["repeat"]
                return found
        return {"id": f"{calendar_id}/@{ev['dtstart']}", "calendar": calendar_id,
                "title": ev["summary"], "start": ev["dtstart"], "end": ev["dtend"]}

    def _known(self, event_id: str) -> dict:
        """The event as last answered - else looked for in the year around now."""
        if event_id in self._seen:
            return self._seen[event_id]
        calendar_id, _ = self._split(event_id)
        now = datetime.now(local_tz())
        self.events(calendar_id, now - timedelta(days=31), now + timedelta(days=366))
        if event_id not in self._seen:
            raise SourceError("not_found", event_id)
        return self._seen[event_id]

    def update_event(self, event_id: str, fields: dict) -> dict:
        calendar_id, uid = self._split(event_id)
        self._can(calendar_id, CAL_UPDATE)
        known = self._known(event_id)
        merged = {k: v for k, v in known.items() if not k.startswith("_")}
        if known.get("_rrule") and "repeat" not in fields:
            merged["repeat"] = known["_rrule"]
        merged.update({k: v for k, v in fields.items() if v is not None})
        if "start" in fields and "end" not in fields and known.get("end"):
            # keep its length when only the start moves
            length = parse(known["end"]) - parse(known["start"])
            merged["end"] = (parse(fields["start"]) + length).isoformat()
        msg = {"type": "calendar/event/update", "entity_id": calendar_id, "uid": uid,
               "event": self._ha_event(merged)}
        if known.get("_recurrence_id"):
            msg.update(recurrence_id=known["_recurrence_id"], recurrence_range="THISANDFUTURE")
        self._ws(msg)
        self._seen.pop(event_id, None)
        out = {k: v for k, v in merged.items() if not k.startswith("_")}
        return dict(out, id=event_id, calendar=calendar_id)

    def remove_event(self, event_id: str) -> None:
        calendar_id, uid = self._split(event_id)
        self._can(calendar_id, CAL_DELETE)
        self._ws({"type": "calendar/event/delete", "entity_id": calendar_id, "uid": uid})
        self._seen.pop(event_id, None)

    # ---- lists -----------------------------------------------------------------------
    def lists(self) -> list:
        out = []
        for s in self._entities("todo"):
            eid = s["entity_id"]
            out.append({"id": eid, "title": (s.get("attributes") or {}).get("friendly_name") or eid,
                        "writable": bool(self._features(eid) & TODO_CREATE)})
        return out

    def _raw_items(self, list_id: str) -> list:
        answer = self._service("todo", "get_items", {"entity_id": list_id}, response=True) or {}
        found = (answer.get("service_response") or answer).get(list_id) or {}
        return found.get("items") or []

    def items(self, list_id: str) -> list:
        self._features(list_id)                               # not_found for a list that isn't
        return [{"id": it.get("uid") or it.get("summary", ""), "text": it.get("summary", ""),
                 "done": it.get("status") == "completed"} for it in self._raw_items(list_id)]

    def add_item(self, list_id: str, text: str) -> dict:
        text = (text or "").strip()
        if not text:
            raise SourceError("invalid", "an item needs a text")
        self._can(list_id, TODO_CREATE)
        before = {it["id"] for it in self.items(list_id)}
        self._service("todo", "add_item", {"entity_id": list_id, "item": text})
        after = [it for it in self.items(list_id) if it["id"] not in before and it["text"] == text]
        return after[0] if after else {"id": text, "text": text, "done": False}

    def update_item(self, list_id: str, item_id: str, **fields) -> dict:
        self._can(list_id, TODO_UPDATE)
        data = {"entity_id": list_id, "item": item_id}
        if fields.get("text"):
            data["rename"] = str(fields["text"]).strip()
        if fields.get("done") is not None:
            data["status"] = "completed" if fields["done"] else "needs_action"
        if len(data) > 2:
            self._service("todo", "update_item", data)
        for it in self.items(list_id):
            if it["id"] == item_id:
                return it
        raise SourceError("not_found", item_id)

    def remove_item(self, list_id: str, item_id: str) -> None:
        self._can(list_id, TODO_DELETE)
        self._service("todo", "remove_item", {"entity_id": list_id, "item": item_id})

    # ---- changes ---------------------------------------------------------------------
    def poll(self) -> list:
        """Calendars (the coming month) and lists that changed since last time."""
        self._states = (0.0, [])
        changed = []
        now = datetime.now(local_tz())
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        try:
            cals, lists = self.calendars(), self.lists()
        except SourceError:
            return []
        for cid in [c["id"] for c in cals] + [li["id"] for li in lists]:
            try:
                if cid.startswith("calendar."):
                    seen = self._fetch(cid, start, start + timedelta(days=POLL_DAYS))
                else:
                    seen = self._raw_items(cid)
            except SourceError:
                continue
            digest = _digest(seen)
            if self._digests.get(cid) not in (None, digest):
                changed.append(cid)
            self._digests[cid] = digest
        return changed
