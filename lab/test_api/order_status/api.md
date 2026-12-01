# Order service API

Every endpoint answers `GET` with a JSON object. An unknown order or customer gets
`404` and `{"error": "not found"}`.

## Orders service: http://127.0.0.1:8401

- `GET /orders/{order_id}`: one order, with its customer id, the date it was placed, its
  status and its items.
- `GET /shipments/{order_id}`: the shipment for one order, with its status, its service,
  its delivery date and its tracking number.
- `GET /customers/{customer_id}`: one customer record, with the ids of their orders.
- `GET /customers/{customer_id}/orders`: every order one customer placed, each with its
  status, its shipment status and its tracking number.

## Export service: http://127.0.0.1:8403

- `GET /export/orders/{order_id}`: the full record of one order in one call: the order,
  its items and its shipment, with the tracking number.
