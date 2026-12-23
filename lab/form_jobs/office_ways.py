"""The office job's four ways to the total for hotels, as scripts. The bench draws one amount per run, so it is set here."""

from decimal import Decimal

DRAWN = "250.00"
ANSWER = Decimal("651.50")
OFFICE, MONTH = "lisbon", "2026-11"


def total(records):
    """The Lisbon hotel spending of the month. A record is counted once, and names its office only where others mix in."""
    mine = {r["expense_id"]: Decimal(r["amount"]) for r in records if r.get("category", "hotel") == "hotel"
            and r.get("office", OFFICE) == OFFICE and r["date"].startswith(MONTH)}
    return sum(mine.values(), Decimal(0))


def by_trip(get):
    return total(e for t in get(f"/offices/{OFFICE}/trips")["trips"] for e in get(f"/trips/{t['trip_id']}/expenses")["expenses"])


def by_person(get):
    return total(e for p in get(f"/offices/{OFFICE}/employees")["employee_ids"]
                 for e in get(f"/employees/{p}/expenses/{MONTH}")["expenses"])


def by_ledger_page(get):
    pages = get(f"/ledger/{MONTH}/1")["pages"]
    return total(e for n in range(1, pages + 1) for e in get(f"/ledger/{MONTH}/{n}")["expenses"])


def by_hotel(get):
    return total(s for h in get("/hotels")["hotel_ids"] for s in get(f"/hotels/{h}/stays/{MONTH}")["stays"])


WAYS = {"by trip": by_trip, "by person": by_person, "by ledger page": by_ledger_page, "by hotel": by_hotel}
