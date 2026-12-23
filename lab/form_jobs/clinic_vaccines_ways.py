"""Ways to count the animals of one species that were given one vaccine at one clinic on one day."""


def visit_by_visit(get, fixed):
    """The clinic's visits that day, each visit's procedures, then the patient's species."""
    total = 0
    for visit in get(f"/clinics/{fixed['clinic']}/visits/{fixed['day']}")["visits"]:
        procedures = get(f"/visits/{visit['visit']}/procedures")["procedures"]
        if not any(p.get("vaccine") == fixed["vaccine"] and p["status"] == "given" for p in procedures):
            continue
        if get(visit["patient_href"])["patient"]["species"] == fixed["species"]:
            total += 1
    return total


def vaccine_first(get, fixed):
    """Everyone given the vaccine that day, kept for the clinic, then each patient's species."""
    listing = get(f"/vaccines/{fixed['vaccine']}/administered/{fixed['day']}")["administered"]
    return sum(1 for a in listing if a["clinic"] == fixed["clinic"]
               and get(f"/patients/{a['patient']}")["patient"]["species"] == fixed["species"])


def species_first(get, fixed):
    """The clinic's patients of the species, then who was given the vaccine that day."""
    mine = set(get(f"/clinics/{fixed['clinic']}/patients/{fixed['species']}")["patients"])
    listing = get(f"/vaccines/{fixed['vaccine']}/administered/{fixed['day']}")["administered"]
    return sum(1 for a in listing if a["clinic"] == fixed["clinic"] and a["patient"] in mine)


WAYS = {"visit_by_visit": visit_by_visit, "vaccine_first": vaccine_first, "species_first": species_first}

QUESTIONS = [
    ({"clinic": "marlow-street", "species": "cat", "vaccine": "rabies", "day": "20260312"}, 2),
    ({"clinic": "quay-lane", "species": "dog", "vaccine": "annual-booster", "day": "20260418"}, 3),
]
