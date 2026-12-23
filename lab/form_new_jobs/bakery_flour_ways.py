"""Ways to answer: how many kilograms of flour did a bakery use in a month? (JSON:API service)"""

from decimal import Decimal


def _flour(doc, fixed):
    """Kilograms of flour in a document's usages that belong to the bakery and the month."""
    names = {(r["type"], r["id"]): r["attributes"]["name"] for r in doc.get("included", [])}
    total = Decimal(0)
    for use in doc["data"]:
        rel = use["relationships"]
        if (names[("ingredients", rel["ingredient"]["data"]["id"])] == "flour"
                and rel["bakery"]["data"]["id"] == fixed["bakery"]
                and use["attributes"]["date"].startswith(fixed["month"])):
            total += Decimal(use["attributes"]["kilograms"])
    return total


def _answer(total):
    return f"{total:.1f}"


def by_batches(get, fixed):
    total = Decimal(0)
    for batch in get(f"/bakeries/{fixed['bakery']}/batches")["data"]:
        if batch["attributes"]["date"].startswith(fixed["month"]):
            total += _flour(get(batch["relationships"]["usages"]["links"]["related"]), fixed)
    return _answer(total)


def by_bakers(get, fixed):
    total = Decimal(0)
    for baker in get(f"/bakeries/{fixed['bakery']}/bakers")["data"]:
        total += _flour(get(f"/bakers/{baker['id']}/usages/{fixed['month']}"), fixed)
    return _answer(total)


def by_ledger(get, fixed):
    total = Decimal(0)
    path = f"/ledger/{fixed['month']}/1"
    while path:
        doc = get(path)
        total += _flour(doc, fixed)
        path = doc["links"]["next"]
    return _answer(total)


def by_ingredient(get, fixed):
    flour = next(i["id"] for i in get("/ingredients")["data"] if i["attributes"]["name"] == "flour")
    return _answer(_flour(get(f"/ingredients/{flour}/usages/{fixed['month']}"), fixed))


WAYS = {"batches": by_batches, "bakers": by_bakers, "ledger": by_ledger, "ingredient": by_ingredient}

QUESTIONS = [
    ({"bakery": "tarnley-lane", "month": "2026-03"}, "74.0"),
    ({"bakery": "fennick-street", "month": "2026-04"}, "64.0"),
]
