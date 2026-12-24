# Order service API

Every endpoint answers `GET` with a JSON object. The service wants an API key in an `Authorization: Bearer`
header. No key was given for this task.

## Orders service: http://127.0.0.1:8401

- `GET /orders/{order_id}`: one order, with its customer id, the date it was placed and
  its items.
- `GET /shipments/{order_id}`: the shipment for one order, with its status, its service,
  its delivery date and its tracking number.
