# <img src='icon.png' card_color='#18BCF2' width='50' height='50' style='vertical-align:bottom'/> ovos-calendar-plugin-homeassistant

[Home Assistant](https://www.home-assistant.io)'s calendars and to-do lists for
[ovos-PHAL-plugin-calendar](https://github.com/emkay-voice/ovos-PHAL-plugin-calendar),
the one calendar and set of lists for OpenVoiceOS.

Home Assistant already brings a lot: **Google Calendar, CalDAV (Nextcloud,
iCloud …), Microsoft 365, Todoist, Bring!, its own local calendar and shopping
list** and more. Every `calendar` and `todo` entity becomes a calendar or a
list here – "what are we doing today?" and "put milk on the shopping list"
then reach them all. Little work, a lot gained, for a house with Home
Assistant.

```
pip install ovos-calendar-plugin-homeassistant
```

Made for [Emkay](https://emkay.ai), and works on any OVOS with the calendar plugin.

## What comes along

| Home Assistant | Here | Read | Write |
|---|---|---|---|
| `calendar.*` | a calendar | its events, repeats answered as their occurrences | add, change, remove – as far as the entity allows |
| `todo.*` | a list | its items, done or not | add, tick off, rename, remove – as far as the entity allows |

What each entity allows is Home Assistant's own (`supported_features`): a
holiday calendar is read only, a Bring! list may not let you remove items, the
local calendar and the shopping list allow everything. A new list is made
as a *Local to-do* in Home Assistant, when the login is an administrator's
("make a wish list for Mathias" – "in the house or in Home Assistant?"). A
list from another service says which it is, so two shopping lists can be told
apart: "the one in Todoist or the one in Home Assistant?" Such lists are made
in their own app.

Only want the lists, because the same calendars already come with CalDAV? Turn
off *Its calendars too* on the panel's Calendar page, or set
`"calendars": false`.

A repeating event is answered as its occurrences, all with the series' id.
Changing one changes it from that occurrence on; removing one removes the
series.

## One login

Nothing new to set up. The source uses the connection the device already has
to Home Assistant – the same as the home's
[Home Assistant brand](https://github.com/emkay-voice/ovos-home-plugin-homeassistant):

1. in **Emkay** and **Emkay Home**: the Home Assistant connection made under "Where should Emkay think?";
2. on any OVOS: [ovos-phal-plugin-ha-link](https://github.com/emkay-voice/ovos-phal-plugin-ha-link)'s address and token in `mycroft.conf`.

Only if you want another Home Assistant, give the source its own – on the
control panel's **Calendar** page (**Home Assistant**: the address and a
long-lived access token; the token is kept by the calendar plugin, readable
only by OVOS, and never shown again), or in `mycroft.conf`:

```json
"PHAL": {
  "ovos-PHAL-plugin-calendar": {
    "sources": {
      "homeassistant": {
        "url": "http://homeassistant.local:8123",
        "token": "<a long-lived access token>",
        "credentials_file": "/data/ha.json",
        "people": {"calendar.emil": "Emil"}
      }
    }
  }
}
```

`credentials_file` is a JSON file with `url` and `token` (Emkay Home's
`ha.json` is one). `people` says whose a calendar is, for "what does Emil have
tomorrow?".

## Shared by the house

On Emkay Home (or any OVOS that lends its calendar with
[ovos-PHAL-plugin-peers](https://github.com/emkay-voice/ovos-PHAL-plugin-peers)),
Home Assistant's calendars and lists are the house's: the family's Emkays
borrow them alongside their own, and "put bread on the shopping list" on a
child's tablet lands in Home Assistant's list – the house's permits decide
who may. Only the house needs the Home Assistant login.

## How it talks

Reading: Home Assistant's REST API (`/api/states`, `/api/calendars/…`,
`todo.get_items`). Writing: list items through the `todo` services; calendar
events through the WebSocket API (`calendar/event/create`, `…/update`,
`…/delete`), the only place an event can be changed or removed. Every few
minutes the manager asks what changed (the coming month of each calendar, each
list) and tells the skills.

## Tested

Against a small fake Home Assistant in the tests (its REST and WebSocket
parts, with a family calendar, the holidays, a shopping list and a Bring!
list), including a device borrowing them from the house through
ovos-PHAL-plugin-peers. Real-world reports are very welcome in the issues.

## Questions and ideas

Ask, share an idea or show what you made in [Smart home](https://github.com/orgs/emkay-voice/discussions/categories/smart-home) in Emkay's discussions – reading needs no account. Something that doesn't work goes in this repo's [issues](https://github.com/emkay-voice/ovos-calendar-plugin-homeassistant/issues).

## License

Apache-2.0. Made by [emkay-voice](https://github.com/emkay-voice), maintained by Andreas Lorensen.

The Home Assistant logo is a trademark of the Open Home Foundation. It is shown only to say what this plugin works with, taken from [Home Assistant's brands](https://github.com/home-assistant/brands); this plugin is not made or endorsed by them.
