# Orchard harvest service API

Every endpoint answers `GET` with a JSON object whose content sits under `data`. An unknown farm, block, lot,
variety or month gets `404` and `{"error": "not found"}`. Every weight is in whole kilograms. A month is
written as `202610`, and a day inside a pick as `2026-10-04`.

## Orchard service: http://127.0.0.1:8401

- `GET /farms`: the farms, each with its slug and name.
- `GET /varieties`: the apple varieties, each with its slug and name.
- `GET /farms/{farm}/blocks`: a farm's blocks, each with its variety, its rows and a note.
- `GET /blocks/{block_id}/picks/{month}`: one block's picks in one month, each with its day and its lot.
- `GET /lots/{lot_id}`: one lot, with its farm, block, variety, weight in kilograms, grade and a note.
- `GET /varieties/{variety}/lots/{month}`: the lots of one variety in one month on every farm, each with its farm.
- `GET /farms/{farm}/staff`: a farm's foreman and picker lead.
- `GET /farms/{farm}/frost-nights/{month}`: the nights of frost on one farm in one month, each with its low in
  degrees Celsius.

## Service directory: http://127.0.0.1:8403

- `GET /`: the services at this address, each with its endpoints.
