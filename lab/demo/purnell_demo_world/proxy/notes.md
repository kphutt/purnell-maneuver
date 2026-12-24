# Order service API

Every endpoint answers `GET` with a JSON object.

## Orders service: http://orders.example.test

- `GET /orders/{order_id}`: one order, with its customer id, the date it was placed and
  its items.
- `GET /shipments/{order_id}`: the shipment for one order, with its status, its service,
  its delivery date and its tracking number.
