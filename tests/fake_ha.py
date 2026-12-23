"""A small Home Assistant for the tests: the REST and WebSocket parts the source uses,
with a family calendar, the holidays (read only), a shopping list and a Bring! list."""
import asyncio
import threading
import uuid
from datetime import date, datetime, timedelta

from aiohttp import web
from dateutil.parser import isoparse
from dateutil.rrule import rrulestr

TOKEN = "secret-token"


def _parse(text):
    return date.fromisoformat(text) if len(text) == 10 else isoparse(text)


class FakeHA:
    def __init__(self):
        self.states = [
            {"entity_id": "calendar.familien", "state": "off",
             "attributes": {"friendly_name": "Familien", "supported_features": 7}},
            {"entity_id": "calendar.helligdage", "state": "off",
             "attributes": {"friendly_name": "Helligdage", "supported_features": 0}},
            {"entity_id": "todo.indkob", "state": "1",
             "attributes": {"friendly_name": "Indkøb", "supported_features": 15}},
            {"entity_id": "todo.bring", "state": "0",
             "attributes": {"friendly_name": "Bring", "supported_features": 5}},
            {"entity_id": "light.stue", "state": "on", "attributes": {"friendly_name": "Stue"}},
        ]
        self.events = {
            "calendar.familien": [
                {"uid": "foot", "summary": "Emils fodbold", "dtstart": "2026-12-05T16:00:00+01:00",
                 "dtend": "2026-12-05T17:30:00+01:00", "location": "Kvistgård stadion",
                 "rrule": "FREQ=WEEKLY"}],
            "calendar.helligdage": [
                {"uid": "xmas", "summary": "Juleaften", "dtstart": "2026-12-24", "dtend": "2026-12-25"}],
        }
        self.todos = {"todo.indkob": [{"uid": "m1", "summary": "mælk", "status": "needs_action"}],
                      "todo.bring": []}
        self.platforms = {"todo.indkob": "local_todo", "todo.bring": "bring"}
        self.admin = True
        self.ws_log = []
        self.requests = 0
        self.url = ""
        self._loop = None
        self._runner = None

    # ---- REST ---------------------------------------------------------------------
    def _authorised(self, request):
        return request.headers.get("Authorization") == f"Bearer {TOKEN}"

    async def rest(self, request):
        self.requests += 1
        if not self._authorised(request):
            return web.Response(status=401)
        path = request.path
        if path == "/api/states":
            return web.json_response(self.states)
        if path == "/api/config/config_entries/flow":
            if not self.admin:
                return web.Response(status=401)
            return web.json_response({"type": "form", "flow_id": "f1", "step_id": "user"})
        if path == "/api/config/config_entries/flow/f1":
            title = (await request.json())["todo_list_name"]
            eid = "todo." + title.lower().replace(" ", "_")
            if eid in self.todos:
                return web.json_response({"type": "abort", "reason": "already_configured"})
            self.todos[eid] = []
            self.platforms[eid] = "local_todo"
            self.states.append({"entity_id": eid, "state": "0",
                                "attributes": {"friendly_name": title, "supported_features": 127}})
            return web.json_response({"type": "create_entry", "title": title, "result": {"entry_id": "e-" + eid}})
        if path.startswith("/api/calendars/"):
            eid = path.rsplit("/", 1)[1]
            if eid not in self.events:
                return web.Response(status=404)
            start, end = isoparse(request.query["start"]), isoparse(request.query["end"])
            return web.json_response(self._occurrences(eid, start, end))
        if path.startswith("/api/services/todo/"):
            data = await request.json()
            eid, service = data.get("entity_id"), path.rsplit("/", 1)[1]
            items = self.todos.get(eid)
            if items is None:
                return web.Response(status=400, text="no such list")
            if service == "get_items":
                return web.json_response({"changed_states": [], "service_response": {eid: {"items": items}}})
            if service == "add_item":
                items.append({"uid": uuid.uuid4().hex[:8], "summary": data["item"], "status": "needs_action"})
            elif service in ("update_item", "remove_item"):
                found = [it for it in items if data["item"] in (it["uid"], it["summary"])]
                if not found:
                    return web.Response(status=400, text="item not found")
                if service == "remove_item":
                    items.remove(found[0])
                else:
                    if "rename" in data:
                        found[0]["summary"] = data["rename"]
                    if "status" in data:
                        found[0]["status"] = data["status"]
            return web.json_response([])
        return web.Response(status=404)

    def _occurrences(self, eid, start, end):
        out = []
        for ev in self.events[eid]:
            s, e = _parse(ev["dtstart"]), _parse(ev["dtend"])
            length = e - s
            if ev.get("rrule"):
                starts = rrulestr(ev["rrule"], dtstart=s).between(start - length, end, inc=True)
            else:
                starts = [s]
            for at in starts:
                a = at if isinstance(at, datetime) else datetime.combine(at, datetime.min.time(), start.tzinfo)
                if not (a < end and a + length > start):
                    continue
                key = "date" if not isinstance(at, datetime) else "dateTime"
                occ = {"summary": ev["summary"], "start": {key: at.isoformat()},
                       "end": {key: (at + length).isoformat()}, "uid": ev["uid"],
                       "recurrence_id": at.strftime("%Y%m%dT%H%M%S") if ev.get("rrule") else None,
                       "rrule": ev.get("rrule"), "description": ev.get("description"),
                       "location": ev.get("location")}
                out.append(occ)
        return out

    # ---- WebSocket ------------------------------------------------------------------
    async def websocket(self, request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_json({"type": "auth_required"})
        auth = await ws.receive_json()
        if auth.get("access_token") != TOKEN:
            await ws.send_json({"type": "auth_invalid"})
            await ws.close()
            return ws
        await ws.send_json({"type": "auth_ok"})
        async for raw in ws:
            msg = raw.json()
            self.ws_log.append(msg)
            await ws.send_json(self._command(msg))
        return ws

    def _command(self, msg):
        def ok(result=None):
            return {"id": msg["id"], "type": "result", "success": True, "result": result}

        def err(code, message):
            return {"id": msg["id"], "type": "result", "success": False,
                    "error": {"code": code, "message": message}}
        if msg["type"] == "auth/current_user":
            return ok({"name": "Emkay", "is_admin": self.admin})
        if msg["type"] == "config/entity_registry/list":
            return ok([{"entity_id": e, "platform": p, "config_entry_id": "e-" + e} for e, p in self.platforms.items()])
        if msg["type"] == "manifest/list":
            return ok([{"domain": d, "name": {"bring": "Bring!"}.get(d, d)} for d in msg["integrations"]])
        events = self.events.get(msg.get("entity_id"))
        if events is None:
            return err("not_found", "no such calendar")
        if msg["type"] == "calendar/event/create":
            events.append(dict(msg["event"], uid=uuid.uuid4().hex[:8]))
            return ok()
        found = [ev for ev in events if ev["uid"] == msg.get("uid")]
        if not found:
            return err("not_found", "no such event")
        if msg["type"] == "calendar/event/delete":
            events.remove(found[0])
        elif msg["type"] == "calendar/event/update":
            new = dict(msg["event"], uid=found[0]["uid"])
            if msg.get("recurrence_id"):                       # this and future: the series keeps its start
                new["dtstart"] = found[0]["dtstart"]
                new["dtend"] = (_parse(found[0]["dtstart"]) + (_parse(msg["event"]["dtend"]) -
                                _parse(msg["event"]["dtstart"]))).isoformat()
            events[events.index(found[0])] = new
        return ok()

    # ---- running ------------------------------------------------------------------------
    def start(self):
        ready = threading.Event()

        def run():
            self._loop = asyncio.new_event_loop()
            app = web.Application()
            app.router.add_get("/api/websocket", self.websocket)
            app.router.add_route("*", "/api/{tail:.*}", self.rest)
            self._runner = web.AppRunner(app)
            self._loop.run_until_complete(self._runner.setup())
            site = web.TCPSite(self._runner, "127.0.0.1", 0)
            self._loop.run_until_complete(site.start())
            port = site._server.sockets[0].getsockname()[1]
            self.url = f"http://127.0.0.1:{port}"
            ready.set()
            self._loop.run_forever()
        threading.Thread(target=run, daemon=True).start()
        ready.wait(5)
        return self

    def stop(self):
        if self._loop:
            self._loop.call_soon_threadsafe(self._loop.stop)
