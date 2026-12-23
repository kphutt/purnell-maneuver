"""Ways to total the tonnes of one cargo that one vessel discharged at one port in one week."""
from decimal import Decimal


def tonnes(manifest, fixed):
    """The tonnes of the cargo discharged on one manifest."""
    return sum(Decimal(line["weight_t"]) for line in manifest["lines"]
               if line["cargo"] == fixed["cargo"] and line["move"] == "discharge")


def vessel_first(get, fixed):
    """The vessel's calls that week, kept for the port, then each manifest."""
    total = Decimal(0)
    for call in get(f"/vessels/{fixed['vessel']}/calls/{fixed['week']}")["calls"]:
        if call["port"] == fixed["port"]:
            total += tonnes(get(f"/calls/{call['call_id']}/manifest"), fixed)
    return f"{total:.1f}"


def port_first(get, fixed):
    """The port's arrivals that week, kept for the vessel, then each manifest."""
    total = Decimal(0)
    for arrival in get(f"/ports/{fixed['port']}/schedule/{fixed['week']}")["arrivals"]:
        if arrival["vessel"] == fixed["vessel"]:
            total += tonnes(get(f"/calls/{arrival['call_id']}/manifest"), fixed)
    return f"{total:.1f}"


def cargo_first(get, fixed):
    """Every call that discharged the cargo that week, then each manifest says whose it was."""
    total = Decimal(0)
    for entry in get(f"/cargo/{fixed['cargo']}/discharges/{fixed['week']}")["discharges"]:
        if entry["port"] != fixed["port"]:
            continue
        manifest = get(f"/calls/{entry['call_id']}/manifest")
        if manifest["vessel"] == fixed["vessel"]:
            total += tonnes(manifest, fixed)
    return f"{total:.1f}"


WAYS = {"vessel_first": vessel_first, "port_first": port_first, "cargo_first": cargo_first}

QUESTIONS = [
    ({"port": "keld", "vessel": "alder-crown", "cargo": "timber", "week": "2026-W44"}, '662.8'),
    ({"port": "saltmarsh", "vessel": "pale-heron", "cargo": "grain", "week": "2026-W47"}, '459.4'),
]
