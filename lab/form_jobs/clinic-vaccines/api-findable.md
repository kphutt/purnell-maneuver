# Clinic vaccination service API

Every endpoint answers `GET` with a JSON object. An unknown clinic, patient, visit, vaccine, species or day gets
`404` and `{"error": "not found"}`. A day is written as `20260312`. A list's `meta.returned` is its length.

## Clinic service: http://127.0.0.1:8401

- `GET /clinics`: the clinics, each with its slug and name.
- `GET /clinics/{clinic}/visits/{day}`: one clinic's visits on one day, each with its arrival time, a reason and a
  link to its patient.
- `GET /patients/{patient_id}`: one patient, with its name, species, clinic and a note from the owner.
- `GET /visits/{visit_id}/procedures`: what was done at one visit, each with its code, kind and status. A vaccine
  is `given` or `declined`.
- `GET /vaccines/{vaccine}/administered/{day}`: every vaccine of one kind given on one day at every clinic, each
  with its visit, clinic and patient.
- `GET /clinics/{clinic}/patients/{species}`: the ids of a clinic's patients of one species.
- `GET /clinics/{clinic}/opening-hours/{day}`: one clinic's opening hours on one day.
- `GET /clinics/{clinic}/vets`: the vets at one clinic.

## Service directory: http://127.0.0.1:8403

- `GET /`: the services at this address, each with its endpoints.
