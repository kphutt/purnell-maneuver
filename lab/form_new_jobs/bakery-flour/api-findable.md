# Bakery stock API

Every endpoint answers `GET` with a JSON:API document. An unknown bakery, batch, baker, ingredient or month gets `404` and `{"errors": [{"status": "404", "title": "Not Found"}]}`. Every quantity is in kilograms. A month is written as `2026-03`.

## Bakery stock: http://127.0.0.1:8401

- `GET /bakeries/{bakery}/batches`: a bakery's batches, each with its date, product and baker.
- `GET /batches/{batch_id}/usages`: the ingredients one batch used, each with its date and kilograms.
- `GET /bakeries/{bakery}/bakers`: a bakery's bakers.
- `GET /bakers/{baker_id}/usages/{month}`: the ingredients one baker used in one month, each with its date, bakery and kilograms.
- `GET /ledger/{month}/{page}`: every bakery's ingredient use in one month, by date, a few to a page. Each has its bakery, ingredient and kilograms.
- `GET /ingredients`: the ingredients the bakeries use.
- `GET /ingredients/{ingredient_id}/usages/{month}`: the use of one ingredient in one month, each with its bakery and kilograms.
- `GET /bakeries/{bakery}/ovens`: a bakery's ovens, each with its size.
- `GET /ovens/{oven_id}/service/{month}`: the service visits to one oven in one month.

## Service directory: http://127.0.0.1:8403

- `GET /`: the services at this address, each with its endpoints.
