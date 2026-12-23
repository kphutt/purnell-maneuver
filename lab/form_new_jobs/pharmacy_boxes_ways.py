"""Ways to answer: how many boxes of antibiotics did a pharmacy dispense in a month? (HAL service)"""


def _boxes(doc, rel, fixed):
    """Boxes of antibiotic in an embedded list's lines that fall in the month and, where given, the pharmacy."""
    return sum(line["boxes"] for line in doc["_embedded"][rel]
               if line["drug_class"] == "antibiotic" and line["date"].startswith(fixed["month"])
               and line.get("pharmacy", fixed["pharmacy"]) == fixed["pharmacy"])


def _fill(link, fixed):
    return link["href"].replace("{month}", fixed["month"])


def by_prescriptions(get, fixed):
    total = 0
    for rx in get(f"/pharmacies/{fixed['pharmacy']}/prescriptions")["_embedded"]["prescriptions"]:
        if rx["issued"].startswith(fixed["month"]):
            total += _boxes(get(rx["_links"]["lines"]["href"]), "lines", fixed)
    return total


def by_pharmacists(get, fixed):
    return sum(_boxes(get(_fill(p["_links"]["dispensed"], fixed)), "dispensed", fixed)
               for p in get(f"/pharmacies/{fixed['pharmacy']}/pharmacists")["_embedded"]["pharmacists"])


def by_log(get, fixed):
    total = 0
    path = f"/dispensing-log/{fixed['month']}/1"
    while path:
        doc = get(path)
        total += _boxes(doc, "dispensed", fixed)
        path = doc["_links"].get("next", {}).get("href")
    return total


def by_class(get, fixed):
    antibiotic = next(c for c in get("/drug-classes")["_embedded"]["drug_classes"] if c["name"] == "antibiotic")
    return _boxes(get(_fill(antibiotic["_links"]["dispensed"], fixed)), "dispensed", fixed)


WAYS = {"prescriptions": by_prescriptions, "pharmacists": by_pharmacists, "log": by_log, "class": by_class}

QUESTIONS = [
    ({"pharmacy": "wexcombe-road", "month": "2026-10"}, 10),
    ({"pharmacy": "dunmarrow", "month": "2026-11"}, 16),
]
