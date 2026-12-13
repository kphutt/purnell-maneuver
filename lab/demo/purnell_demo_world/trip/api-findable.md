# Expense service API

Every endpoint answers `GET` with a JSON object. An unknown trip, expense or employee gets
`404` and `{"error": "not found"}`. Every amount is in euros.

## Expense service: http://127.0.0.1:8401

- `GET /trips/{trip_id}`: one trip, with its traveller, its dates and the ids of its expenses.
- `GET /trips/{trip_id}/expenses`: the trip's expenses, each with its category, the amount
  submitted and its receipt number.
- `GET /trips/{trip_id}/changes`: the expenses approved for less than the amount submitted, each
  with the amount approved.
- `GET /expenses/{expense_id}`: one expense, with the amount submitted, the amount approved and
  its receipt number.
- `GET /employees/{employee_id}`: one employee, with the ids of their trips.

## Service directory: http://127.0.0.1:8403

- `GET /`: the services at this address, each with its endpoints.
