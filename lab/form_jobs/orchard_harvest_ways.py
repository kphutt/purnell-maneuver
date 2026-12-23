"""Ways to total the kilograms of one variety that one farm picked in one month."""


def blocks_first(get, fixed):
    """The farm's blocks, the ones of that variety, their picks in the month, then each lot."""
    total = 0
    for block in get(f"/farms/{fixed['farm']}/blocks")["data"]["blocks"]:
        if block["variety"] != fixed["variety"]:
            continue
        for pick in get(f"/blocks/{block['id']}/picks/{fixed['month']}")["data"]["picks"]:
            total += get(f"/lots/{pick['lot']}")["data"]["kg"]
    return total


def variety_first(get, fixed):
    """The month's lots of the variety on every farm, kept for the farm, then each lot."""
    listing = get(f"/varieties/{fixed['variety']}/lots/{fixed['month']}")["data"]["lots"]
    return sum(get(f"/lots/{lot['id']}")["data"]["kg"] for lot in listing if lot["farm"] == fixed["farm"])


def every_block(get, fixed):
    """Every block of the farm, every pick in the month, and each lot's own variety decides."""
    total = 0
    for block in get(f"/farms/{fixed['farm']}/blocks")["data"]["blocks"]:
        for pick in get(f"/blocks/{block['id']}/picks/{fixed['month']}")["data"]["picks"]:
            lot = get(f"/lots/{pick['lot']}")["data"]
            if lot["variety"] == fixed["variety"] and lot["farm"] == fixed["farm"]:
                total += lot["kg"]
    return total


WAYS = {"blocks_first": blocks_first, "variety_first": variety_first, "every_block": every_block}

QUESTIONS = [
    ({"farm": "tern-hill", "variety": "braeburn", "month": "202610"}, 5357),
    ({"farm": "wren-ridge", "variety": "pink-lady", "month": "202611"}, 4493),
]
