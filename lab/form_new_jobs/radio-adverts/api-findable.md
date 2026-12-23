# Radio airtime API

Every endpoint answers `GET` with an OData JSON document (version 4.01, `metadata=minimal`). An unknown station, show, slot kind or month gets `404` and `{"error": {"code": "404", "message": "Not found"}}`. Lengths are ISO 8601 durations. A month is written as `2026-12`.

## Radio airtime: http://127.0.0.1:8401

- `GET /Stations/{station}/Shows`: a station's shows, each with its date.
- `GET /Shows/{show_id}/Slots`: the slots of one show, each with its start, length and kind.
- `GET /Log/{month}/{page}`: every station's slots in one month, by date, a few to a page.
- `GET /SlotKinds`: the kinds of slot.
- `GET /SlotKinds/{kind_id}/Slots/{month}`: the slots of one kind in one month, each with its station and length.
- `GET /Stations/{station}/Transmitters`: a station's transmitters, each with its power.
- `GET /Stations/{station}/RateCard/{month}`: the price a station charges for each kind of slot in one month.
- `GET /Stations/{station}/Presenters`: a station's presenters.

## Service directory: http://127.0.0.1:8403

- `GET /`: the services at this address, each with its endpoints.
