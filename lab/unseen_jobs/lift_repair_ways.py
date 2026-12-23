"""Every way to the answer. Each takes get(path), which returns the JSON body or raises LookupError."""

SITE = "quillmoor-depot"
LIFT = "goods"


def last_repair(get):
    visits = get(f"/sites/{SITE}/lifts/{LIFT}/visits")["visits"]
    return max((v for v in visits if v["kind"] == "repair"), key=lambda v: v["on"])


def by_visit_report(get):
    [part] = get(f"/visits/{last_repair(get)['visit']}/report")["parts_fitted"]
    return part["part_number"]


def by_every_report(get):
    """Open every visit's report, not only the last repair's."""
    visits = get(f"/sites/{SITE}/lifts/{LIFT}/visits")["visits"]
    reports = [get(f"/visits/{v['visit']}/report") for v in visits]
    [part] = max((r for r in reports if r["kind"] == "repair"), key=lambda r: r["on"])["parts_fitted"]
    return part["part_number"]


def by_component(get):
    components = get(f"/sites/{SITE}/lifts/{LIFT}/components")["components"]
    fitted = [h for c in components for h in get(f"/components/{c}/history")["history"]]
    return max((h for h in fitted if h["reason"] == "repair"), key=lambda h: h["on"])["part_number"]


def by_site_invoices(get):
    invoices = get(f"/sites/{SITE}/invoices")["invoices"]
    lines = [line for i in invoices for line in get(f"/invoices/{i['number']}")["lines"]]
    mine = [line for line in lines if line["lift"] == LIFT and line["work"] == "repair"]
    return max(mine, key=lambda line: line["on"])["part_number"]


def by_visit_invoice(get):
    """The visit names its invoice, so the site's list of invoices is not needed."""
    visit = last_repair(get)
    [line] = [x for x in get(f"/invoices/{visit['invoice']}")["lines"]
              if (x["lift"], x["on"], x["work"]) == (LIFT, visit["on"], "repair")]
    return line["part_number"]


WAYS = {
    "last repair's report": by_visit_report,
    "every report": by_every_report,
    "component histories": by_component,
    "site invoices": by_site_invoices,
    "last repair's invoice": by_visit_invoice,
}
ANSWER = "DS-2240-E"
