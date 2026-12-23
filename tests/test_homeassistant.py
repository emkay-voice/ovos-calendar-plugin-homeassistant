"""Home Assistant's calendars and to-do lists, through the manager's contract on the bus."""
import json
from datetime import datetime
from zoneinfo import ZoneInfo

from conftest import FakeBus, FakePeers
from fake_ha import TOKEN

CPH = ZoneInfo("Europe/Copenhagen")


def day(y, m, d, h=0):
    return datetime(y, m, d, h, tzinfo=CPH).isoformat()


def test_calendars_and_lists_as_home_assistant_has_them(plugin, bus, ha):
    plugin(source={"url": ha.url, "token": TOKEN, "people": {"calendar.familien": None,
                                                              "calendar.helligdage": "Emil"}})
    cals = {c["title"]: c for c in bus.ask("ovos.calendar.calendars.get")["calendars"]
            if c["source"] == "homeassistant"}
    assert set(cals) == {"Familien", "Helligdage"}
    assert cals["Familien"]["id"] == "homeassistant:calendar.familien" and cals["Familien"]["writable"]
    assert not cals["Helligdage"]["writable"] and cals["Helligdage"]["person"] == "Emil"
    lists = {li["title"]: li for li in bus.ask("ovos.lists.get")["lists"]}
    assert lists["Indkøb"]["writable"] and lists["Bring"]["writable"]
    assert lists["Indkøb"]["source"] == "homeassistant"


def test_events_with_repeats_and_whole_days(plugin, bus):
    plugin()
    got = bus.ask("ovos.calendar.events.get", {"start": day(2026, 12, 5), "end": day(2026, 12, 25)})["events"]
    foot = [e for e in got if e["title"] == "Emils fodbold"]
    assert len(foot) == 3 and len({e["id"] for e in foot}) == 1          # occurrences, one series id
    assert foot[0]["id"] == "homeassistant:calendar.familien/foot" and foot[0]["recurring"]
    assert foot[0]["where"] == "Kvistgård stadion" and foot[0]["start"].startswith("2026-12-05T16:00")
    xmas = [e for e in got if e["title"] == "Juleaften"]
    assert xmas[0]["all_day"] and xmas[0]["start"] == "2026-12-24" and xmas[0]["calendar_title"] == "Helligdage"


def test_add_change_and_remove_an_event(plugin, bus, ha):
    plugin()
    ev = bus.ask("ovos.calendar.event.add", {"calendar": "familien", "title": "Tandlæge",
                                            "start": day(2026, 12, 8, 10), "where": "Helsingør"})
    assert ev["ok"], ev
    ev = ev["event"]
    assert ev["id"].startswith("homeassistant:calendar.familien/") and "@" not in ev["id"]
    made = ha.events["calendar.familien"][-1]
    assert made["summary"] == "Tandlæge" and made["location"] == "Helsingør"
    assert made["dtend"].startswith("2026-12-08T11:00")                      # an hour when no end is given

    moved = bus.ask("ovos.calendar.event.update", {"id": ev["id"], "start": day(2026, 12, 9, 13)})
    assert moved["ok"], moved
    assert made["uid"] == ha.events["calendar.familien"][-1]["uid"]
    assert ha.events["calendar.familien"][-1]["dtstart"].startswith("2026-12-09T13:00")
    assert ha.events["calendar.familien"][-1]["summary"] == "Tandlæge"     # what wasn't said stays

    assert bus.ask("ovos.calendar.event.remove", {"id": ev["id"]})["ok"]
    assert all(e["summary"] != "Tandlæge" for e in ha.events["calendar.familien"])


def test_a_whole_day_and_a_repeat(plugin, bus, ha):
    plugin()
    bus.ask("ovos.calendar.event.add", {"calendar": "familien", "title": "Juletræ", "start": "2026-12-12"})
    tree = ha.events["calendar.familien"][-1]
    assert (tree["dtstart"], tree["dtend"]) == ("2026-12-12", "2026-12-13")
    bus.ask("ovos.calendar.event.add", {"calendar": "familien", "title": "Svømning",
                                       "start": day(2026, 12, 7, 17), "end": day(2026, 12, 7, 18),
                                       "repeat": "FREQ=WEEKLY;BYDAY=MO"})
    assert ha.events["calendar.familien"][-1]["rrule"] == "FREQ=WEEKLY;BYDAY=MO"
    got = bus.ask("ovos.calendar.events.get", {"start": day(2026, 12, 7), "end": day(2026, 12, 21)})["events"]
    assert [e["title"] for e in got].count("Svømning") == 2


def test_a_repeat_is_changed_from_that_occurrence_on(plugin, bus, ha):
    plugin()
    got = bus.ask("ovos.calendar.events.get", {"start": day(2026, 12, 12), "end": day(2026, 12, 13)})["events"]
    foot = next(e for e in got if e["title"] == "Emils fodbold")
    assert bus.ask("ovos.calendar.event.update", {"id": foot["id"], "title": "Emils fodbold (inde)"})["ok"]
    sent = ha.ws_log[-1]
    assert sent["type"] == "calendar/event/update" and sent["uid"] == "foot"
    assert sent["recurrence_id"] == "20261212T160000" and sent["recurrence_range"] == "THISANDFUTURE"
    assert sent["event"]["rrule"] == "FREQ=WEEKLY"                           # still repeats
    assert ha.events["calendar.familien"][0]["summary"] == "Emils fodbold (inde)"


def test_read_only_where_home_assistant_says_so(plugin, bus):
    plugin()
    no = bus.ask("ovos.calendar.event.add", {"calendar": "helligdage", "title": "x", "start": "2026-12-31"})
    assert no["error"]["code"] == "read_only"
    xmas = [e for e in bus.ask("ovos.calendar.events.get", {"start": "2026-12-24", "end": "2026-12-25"})["events"]
            if e["title"] == "Juleaften"][0]
    assert bus.ask("ovos.calendar.event.remove", {"id": xmas["id"]})["error"]["code"] == "read_only"
    bus.ask("ovos.lists.item.add", {"list": "bring", "text": "kaffe"})
    no = bus.ask("ovos.lists.item.remove", {"list": "bring", "said": "kaffe"})    # Bring here: no remove
    assert no["error"]["code"] == "read_only"


def test_the_shopping_list(plugin, bus, ha):
    plugin()
    got = bus.ask("ovos.lists.items.get", {"list": "indkøb"})
    assert [(i["text"], i["done"]) for i in got["items"]] == [("mælk", False)]
    added = bus.ask("ovos.lists.item.add", {"list": "indkøb", "text": "æg"})
    assert added["ok"] and added["item"]["text"] == "æg" and added["item"]["id"] != "æg"
    ticked = bus.ask("ovos.lists.item.update", {"list": "indkøb", "said": "mælk", "done": True})
    assert ticked["item"]["done"] and ha.todos["todo.indkob"][0]["status"] == "completed"
    assert bus.ask("ovos.lists.item.remove", {"list": "indkøb", "said": "æg"})["ok"]
    assert [i["summary"] for i in ha.todos["todo.indkob"]] == ["mælk"]
    assert any(m.data["ids"] == ["homeassistant:todo.indkob"] for m in bus.all("ovos.lists.changed"))


def test_a_new_list_in_home_assistant(plugin, bus, ha):
    plugin()
    got = bus.ask("ovos.lists.get")
    assert {"id": "homeassistant", "title": "Home Assistant", "kind": "service"} in got["places"]
    made = bus.ask("ovos.lists.add", {"title": "Ønskeliste til Mathias", "source": "homeassistant"})
    assert made["ok"], made
    assert made["list"]["title"] == "Ønskeliste til Mathias" and made["list"]["where"] == "Home Assistant"
    assert bus.ask("ovos.lists.item.add", {"list": made["list"]["id"], "text": "Lego"})["ok"]
    assert [it["summary"] for it in ha.todos[made["list"]["id"].split(":", 1)[1]]] == ["Lego"]


def test_a_login_that_may_not_make_lists(plugin, bus, ha):
    ha.admin = False
    plugin()
    assert [pl["id"] for pl in bus.ask("ovos.lists.get")["places"]] == ["my"]
    made = bus.ask("ovos.lists.add", {"title": "Ønsker", "source": "homeassistant"})
    assert made["error"]["code"] == "read_only"


def test_whose_a_list_is(plugin, bus):
    plugin()
    where = {li["title"]: li["where"] for li in bus.ask("ovos.lists.get")["lists"]}
    assert where == {"Indkøb": "Home Assistant", "Bring": "Bring!"}


def test_only_the_lists(plugin, bus, ha):
    plugin(source={"url": ha.url, "token": TOKEN, "calendars": False})
    assert all(c["source"] != "homeassistant" for c in bus.ask("ovos.calendar.calendars.get")["calendars"])
    assert len(bus.ask("ovos.lists.get")["lists"]) == 2


def test_connected_while_it_runs_and_away_again(plugin, bus, ha, tmp_path):
    login = tmp_path / "ha.json"
    plugin(source={"credentials_file": str(login)})
    got = bus.ask("ovos.lists.get")
    assert got["lists"] == [] and got["away"] == []              # nobody connected one: no trouble
    login.write_text(json.dumps({"url": ha.url, "token": TOKEN}))
    assert len(bus.ask("ovos.lists.get")["lists"]) == 2
    login.write_text(json.dumps({"url": "http://127.0.0.1:9", "token": TOKEN}))
    assert bus.ask("ovos.lists.get")["away"] == ["Home Assistant"]
    assert bus.ask("ovos.lists.items.get", {"list": "indkøb"})["error"]["away"] == ["Home Assistant"]
    login.write_text(json.dumps({"url": ha.url, "token": TOKEN}))
    assert bus.ask("ovos.lists.get")["away"] == []


def test_no_connection_takes_nothing_else_down(plugin, bus, ha):
    plugin(source={"url": ha.url, "token": "wrong"})
    bus.ask("ovos.calendar.event.add", {"title": "Tandlæge", "start": day(2026, 12, 8, 10)})   # in "my"
    got = bus.ask("ovos.calendar.events.get", {"start": day(2026, 12, 8), "end": day(2026, 12, 9)})
    assert [e["title"] for e in got["events"]] == ["Tandlæge"]
    assert not [li for li in bus.ask("ovos.lists.get")["lists"] if li["source"] == "homeassistant"]


def test_the_same_login_as_the_home(plugin, bus, ha, tmp_path):
    creds = tmp_path / "ha.json"
    creds.write_text(json.dumps({"url": ha.url, "token": TOKEN}))
    plugin(folder=tmp_path / "data", source={"credentials_file": str(creds)})
    assert any(c["source"] == "homeassistant" for c in bus.ask("ovos.calendar.calendars.get")["calendars"])


def test_a_token_from_the_panel_is_a_secret(plugin, bus, ha, tmp_path):
    p = plugin(source={})
    p.update_source({"name": "homeassistant", "config": {"url": ha.url}, "secrets": {"token": TOKEN}})
    assert [li["title"] for li in bus.ask("ovos.lists.get")["lists"]] == ["Indkøb", "Bring"]
    sources = {s["name"]: s for s in bus.ask("ovos.calendar.sources.get")["sources"]}
    assert sources["homeassistant"]["has_secrets"] and "token" not in sources["homeassistant"]["config"]
    assert TOKEN not in json.dumps(bus.ask("ovos.calendar.sources.get"))


def test_poll_sees_what_changed_in_home_assistant(plugin, ha):
    p = plugin()
    src = p.manager.sources["homeassistant"]
    assert src.poll() == []                                                # the first look
    ha.todos["todo.bring"].append({"uid": "b1", "summary": "kaffe", "status": "needs_action"})
    assert src.poll() == ["todo.bring"]
    assert src.poll() == []


def test_the_house_lends_home_assistants_calendar_and_lists(plugin, tmp_path, ha, monkeypatch):
    """SPEC part 4: a device with its own manager borrows the house's, alongside, through peers."""
    import ovos_phal_plugin_calendar as cal
    house_bus, tab_bus = FakeBus(), FakeBus()
    plugin(folder=tmp_path / "house", on_bus=house_bus)                  # the house has Home Assistant
    monkeypatch.setattr(cal, "_phal_installed", lambda name: True)        # the tab has peers
    FakePeers(tab_bus, house_bus)
    tab = plugin(folder=tmp_path / "tab", on_bus=tab_bus, source={"enabled": False})
    assert "homeassistant" not in tab.manager.sources and "house" in tab.manager.sources

    tab_bus.ask("ovos.calendar.event.add", {"title": "Tandlæge", "start": day(2026, 12, 5, 10)})
    got = tab_bus.ask("ovos.calendar.events.get", {"start": day(2026, 12, 5), "end": day(2026, 12, 6)})["events"]
    assert [(e["title"], e["owner"]) for e in got] == [("Tandlæge", "me"), ("Emils fodbold", "house")]
    assert got[1]["id"] == "house:homeassistant:calendar.familien/foot"

    # the shopping list is Home Assistant's, through the house
    assert tab_bus.ask("ovos.lists.item.add", {"list": "indkøb", "text": "brød"})["ok"]
    assert "brød" in [i["summary"] for i in ha.todos["todo.indkob"]]
    ticked = tab_bus.ask("ovos.lists.item.update", {"list": "indkøb", "said": "brød", "done": True})
    assert ticked["ok"] and ticked["list"]["owner"] == "house"

    # into the family calendar, by its name, and moved again
    ev = tab_bus.ask("ovos.calendar.event.add", {"calendar": "familien", "title": "Juletræ",
                                                "start": "2026-12-12"})["event"]
    assert ev["owner"] == "house" and ev["id"].startswith("house:homeassistant:calendar.familien/")
    assert tab_bus.ask("ovos.calendar.event.update", {"id": ev["id"], "start": "2026-12-13"})["ok"]
    tree = [e for e in ha.events["calendar.familien"] if e["summary"] == "Juletræ"][0]
    assert tree["dtstart"] == "2026-12-13"
    assert tab_bus.ask("ovos.calendar.event.remove", {"id": ev["id"]})["ok"]
    assert not [e for e in ha.events["calendar.familien"] if e["summary"] == "Juletræ"]


def test_with_the_real_peers(plugin, tmp_path, ha, monkeypatch):
    """The same, through ovos-PHAL-plugin-peers' own exchange over a loopback link."""
    import pytest
    pytest.importorskip("ovos_phal_plugin_peers")
    from ovos_phal_plugin_peers import offers as O
    from ovos_phal_plugin_peers.exchange import Exchange
    from ovos_phal_plugin_peers.link import loopback
    import ovos_phal_plugin_calendar as cal
    house_bus, tab_bus = FakeBus(), FakeBus()
    plugin(folder=tmp_path / "house", on_bus=house_bus)
    monkeypatch.setattr(cal, "_phal_installed", lambda name: True)
    pi = Exchange(house_bus, "pi", "Huset", offers={"ovos.calendar": O.clean("ovos.calendar"),
                                                     "ovos.lists": O.clean("ovos.lists")})
    tab = Exchange(tab_bus, "tab", "Emkay", kind="browser", timeout=2,
                   has_locally=lambda ns: ns in ("ovos.calendar", "ovos.lists"))
    plugin(folder=tmp_path / "tab", on_bus=tab_bus, source={"enabled": False})
    a, b = loopback("tab", "pi")
    pi.add_link(b)
    tab.add_link(a)
    try:
        assert "ovos.calendar" in tab.alongside
        got = tab_bus.ask("ovos.calendar.events.get", {"start": day(2026, 12, 5), "end": day(2026, 12, 6)})
        assert [(e["title"], e["owner"]) for e in got["events"]] == [("Emils fodbold", "house")]
        assert tab_bus.ask("ovos.lists.item.add", {"list": "indkøb", "text": "smør"})["ok"]
        assert "smør" in [i["summary"] for i in ha.todos["todo.indkob"]]
    finally:
        pi.close()
        tab.close()
