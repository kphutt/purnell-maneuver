"""Every way to the answer. Each takes get(path), which returns the JSON body or raises LookupError."""

CATCHMENT = "ostrel"
WEEK = "2026-W37"


def by_station(get):
    stations = get(f"/v2/catchments/{CATCHMENT}/stations")["stations"]
    weeks = [get(f"/v2/stations/{s['id']}/weeks/{WEEK}") for s in stations]
    return str(max(x["results"]["nitrate"] for w in weeks for x in w["samples"]))


def by_round(get):
    rounds = get(f"/v2/catchments/{CATCHMENT}/rounds/{WEEK}")["rounds"]
    full = [get(f"/v2/rounds/{r['round_id']}") for r in rounds]
    return str(max(x["results"]["nitrate"] for r in full for x in r["samples"]))


def by_lab_batch(get):
    batches = [get(f"/v2/lab/batches/{b}") for b in get(f"/v2/lab/weeks/{WEEK}")["batches"]]
    return str(max(x["nitrate"] for b in batches for x in b["results"] if x["catchment"] == CATCHMENT))


def by_round_then_station(get):
    """The rounds name the stations, and each station gives its week."""
    rounds = get(f"/v2/catchments/{CATCHMENT}/rounds/{WEEK}")["rounds"]
    stations = {x["station_id"] for r in rounds for x in get(f"/v2/rounds/{r['round_id']}")["samples"]}
    weeks = [get(f"/v2/stations/{s}/weeks/{WEEK}") for s in sorted(stations)]
    return str(max(x["results"]["nitrate"] for w in weeks for x in w["samples"]))


WAYS = {
    "stations": by_station,
    "rounds": by_round,
    "lab batches": by_lab_batch,
    "rounds then stations": by_round_then_station,
}
ANSWER = "11.8"
