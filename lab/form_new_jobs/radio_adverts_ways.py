"""Ways to answer: how many seconds of adverts did a station broadcast in a month? (OData service)"""

import re
from urllib.parse import urlsplit

_DURATION = re.compile(r"PT(?:(\d+)M)?(?:(\d+)S)?$")


def _seconds(duration):
    minutes, seconds = _DURATION.match(duration).groups()
    return int(minutes or 0) * 60 + int(seconds or 0)


def _adverts(slots, fixed):
    return sum(_seconds(s["Length"]) for s in slots
               if s["Kind"] == "Advert" and s["StationId"] == fixed["station"]
               and s["StartsAt"].startswith(fixed["month"]))


def by_shows(get, fixed):
    total = 0
    for show in get(f"/Stations/{fixed['station']}/Shows")["value"]:
        if show["Date"].startswith(fixed["month"]):
            total += _adverts(get(f"/Shows/{show['ShowId']}/Slots")["value"], fixed)
    return total


def by_log(get, fixed):
    total = 0
    path = f"/Log/{fixed['month']}/1"
    while path:
        doc = get(path)
        total += _adverts(doc["value"], fixed)
        path = urlsplit(doc["@nextLink"]).path if "@nextLink" in doc else None
    return total


def by_kind(get, fixed):
    kind = next(k["KindId"] for k in get("/SlotKinds")["value"] if k["Name"] == "Advert")
    return _adverts(get(f"/SlotKinds/{kind}/Slots/{fixed['month']}")["value"], fixed)


WAYS = {"shows": by_shows, "log": by_log, "kind": by_kind}

QUESTIONS = [
    ({"station": "brannoch-fm", "month": "2026-12"}, 120),
    ({"station": "orlith-radio", "month": "2026-11"}, 100),
]
