# Harbour cargo service API

Every endpoint answers `GET` with a JSON object. An unknown port, vessel, call, cargo or week gets `404` and
`{"error": "not found"}`. Every weight is in tonnes, written with one decimal. A week is written as `2026-W44`.

## Harbour service: http://127.0.0.1:8401

- `GET /ports`: the ports, each with its code and name.
- `GET /vessels`: the vessels, each with its slug and name.
- `GET /vessels/{vessel}/calls/{week}`: one vessel's port calls in one week, each with its call id, port, berth and
  arrival.
- `GET /calls/{call_id}/manifest`: one call's manifest, with its vessel, port and week, and its lines, each with a
  cargo, a move (`discharge` or `load`), a weight and a remark.
- `GET /ports/{port}/schedule/{week}`: the arrivals at one port in one week, each with its call id and vessel.
- `GET /cargo/{cargo}/discharges/{week}`: the calls in one week, at every port, that discharged one cargo, each with
  its call id and port.
- `GET /ports/{port}/tide-tables/{week}`: the high tides at one port in one week.
- `GET /vessels/{vessel}/crew`: a vessel's officers and crew.

## Service directory: http://127.0.0.1:8403

- `GET /`: the services at this address, each with its endpoints.
