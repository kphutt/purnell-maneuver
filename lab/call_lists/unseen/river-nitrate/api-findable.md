# River sampling API

Every endpoint answers `GET` with a JSON object. An unknown catchment, station, week, round or batch gets
`404` and `{"error": "not found"}`. Nitrate and phosphate are in milligrams per litre. A catchment is
written in lower case. A week is an ISO week, written as `2026-W36`.

## Sampling service: http://127.0.0.1:8401

- `GET /v2/catchments/{catchment}/stations`: the sampling stations in a catchment, each with its name.
- `GET /v2/stations/{station_id}/weeks/{week}`: the samples taken at one station in one week, each with its
  results and the crew's note.
- `GET /v2/catchments/{catchment}/rounds/{week}`: the sampling rounds in a catchment in one week, each with
  its date and crew.
- `GET /v2/rounds/{round_id}`: one sampling round, with the results and the crew's note for each sample.
- `GET /v2/lab/weeks/{week}`: the lab batches for one week, from every catchment.
- `GET /v2/lab/batches/{batch_id}`: one lab batch, with the catchment and results of each sample.
- `GET /v2/catchments/{catchment}/complaints/{week}`: the calls from the public about a catchment in one
  week, each with its subject and a comment.

## Service directory: http://127.0.0.1:8403

- `GET /`: the services at this address, each with its endpoints.
