# Pharmacy API

Every endpoint answers `GET` with a HAL document (`application/hal+json`). An unknown pharmacy, prescription, pharmacist, drug class or month gets `404` and `{"error": "not found"}`. Quantities are boxes. A month is written as `2026-10`.

## Pharmacy: http://127.0.0.1:8401

- `GET /pharmacies/{pharmacy}/prescriptions`: a pharmacy's prescriptions, each with its date and a link to its lines.
- `GET /prescriptions/{prescription_id}/lines`: the lines of one prescription, each with its date, drug, drug class and boxes.
- `GET /pharmacies/{pharmacy}/pharmacists`: a pharmacy's pharmacists, each with a link to what they dispensed.
- `GET /pharmacists/{pharmacist_id}/dispensed/{month}`: what one pharmacist dispensed in one month, each with its date, pharmacy, drug class and boxes.
- `GET /dispensing-log/{month}/{page}`: every pharmacy's dispensing in one month, by date, a few to a page.
- `GET /drug-classes`: the drug classes, each with a link to what was dispensed in a month.
- `GET /drug-classes/{class_id}/dispensed/{month}`: what was dispensed of one drug class in one month, each with its pharmacy and boxes.
- `GET /pharmacies/{pharmacy}/opening-hours`: a pharmacy's opening hours.
- `GET /pharmacies/{pharmacy}/fridge-checks/{month}`: the fridge temperature checks of one pharmacy in one month.

## Service directory: http://127.0.0.1:8403

- `GET /`: the services at this address, each with its endpoints.
