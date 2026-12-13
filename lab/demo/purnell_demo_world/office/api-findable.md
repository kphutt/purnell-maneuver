# Expense service API

Every endpoint answers `GET` with a JSON object. An unknown office, trip, employee, month or hotel gets
`404` and `{"error": "not found"}`. Every amount is in euros. A month is written as `2026-11`.

## Expense service: http://127.0.0.1:8401

- `GET /offices/{office}/trips`: an office's trips, each with its traveller and its dates.
- `GET /trips/{trip_id}/expenses`: one trip's expenses, each with its date, category and amount.
- `GET /offices/{office}/employees`: the ids of an office's employees.
- `GET /employees/{employee_id}/expenses/{month}`: one employee's expenses in one month, each with its
  date, category and amount.
- `GET /ledger/{month}/{page}`: every office's expenses in one month, by date, a few to a page. Each has
  its office, category and amount.
- `GET /hotels`: the ids of the hotels the offices use.
- `GET /hotels/{hotel_id}/stays/{month}`: the stays at one hotel in one month, each with its office and
  amount.

## Service directory: http://127.0.0.1:8403

- `GET /`: the services at this address, each with its endpoints.
