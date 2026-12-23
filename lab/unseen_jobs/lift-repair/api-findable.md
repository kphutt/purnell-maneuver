# Lift maintenance API

Every endpoint answers `GET` with a JSON object. An unknown site, lift, visit, component or invoice gets
`404` and `{"error": "not found"}`. A site is written in lower case with hyphens, such as `marrow-court`. A
lift is named by its use, `goods` or `passenger`. Amounts are in pounds.

## Maintenance service: http://127.0.0.1:8401

- `GET /sites/{site}/lifts/{lift}/visits`: the visits made to one lift, oldest first, each with its date, its
  kind (`repair`, `service` or `inspection`) and its invoice.
- `GET /visits/{visit_id}/report`: the report of one visit, with the parts fitted and the engineer's remarks.
- `GET /sites/{site}/lifts/{lift}/components`: one lift's components, by id, each with its name.
- `GET /components/{component_id}/history`: every part fitted as one component, each with its date, reason and
  part number.
- `GET /sites/{site}/invoices`: the invoices sent to a site, each with its date and total.
- `GET /invoices/{invoice_no}`: one invoice, with a line for each visit: the lift, the work and the part number.
- `GET /sites/{site}/lifts/{lift}/usage`: how many trips one lift made in each month.
- `GET /sites/{site}/access`: a site's opening hours and directions for visitors.

## Service directory: http://127.0.0.1:8403

- `GET /`: the services at this address, each with its endpoints.
