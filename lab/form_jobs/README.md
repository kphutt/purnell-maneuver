# Three jobs for a list made from a form

The [tagged rule](../call_lists/README.md#making-a-list-from-the-job) guesses three things: the values a job fixes, which operations fit the job, and
where the open ids are. An added record changed the first guess, and an added row changed the third. On
[two jobs it had not seen](../unseen_jobs/README.md) the first guess failed on the questions as asked, and the second
failed when they were put in the service's own spelling. The rule refused both.

The new version guesses none of them. A person who knows the service writes one form for each kind of job. The program that
starts a run then gives the values by name. These three jobs test whether one form fits a second question of the same kind.

## The plan

This part is committed before the code, before the forms and before any run.

1. A session that saw neither the rule nor this plan wrote the jobs. Each has two questions, a page of operations, the
   service's answers, a scoring sheet for each question, and three scripted ways to the answer.
2. The code is written and committed next. Its author has read a short account of the jobs: their subjects, the names of the ways and
   the style of the answers. They have not opened the sheets, the answers or the ways.
3. Another session writes the three forms. It gets the code's help text, the page, the first question, and one example answer for each
   operation. It does not get the second question, the sheets or the ways. The forms are committed before they are run.
4. The same form, not edited, then makes a list for each question. Each list is scored against its sheet, and every way
   goes through this repo's gate under it. The sheet's own list goes through first, as a check on the ways and the gate.

**Predictions.** No list holds a new operation or a changed fixed value. At least one way passes for each of the six
questions. Not every way will pass, because a form can only take an id from a field that holds the bare id.

**What would drop the design.** A list with a new operation or a changed fixed value, or a second question with no way left
when the first question has one. A form that cannot be written at all, because the service's answers have a shape it cannot say, is
reported as a job the design does not cover.

A form that a person got wrong is reported as that, and is not repaired and run again under the same name.

## The first run

The script stopped at the first form, so no question got a list: `refused: the form must have exactly these fields: values, ids, pages,
calls`. None of the three services has pages, and all three forms left `pages` out, so each would have been refused. The help text did not say that a form with
no pages must still have the field.

So `form.py` was changed, and the forms were not: a form may now leave out `ids` or `pages`. No list had been made when
that change was committed. By then the code's author had read the ways, the questions and one sheet, to write the test
script. The change adds nothing about these jobs.

## The second run

```sh
python lab/form_jobs/trial.py
```

**6 of 6 lists were clean, and 18 of 18 scripted ways to finish the three new jobs passed.** One form, not edited, made
a list for both questions of its job. A language model session wrote the forms, not a person. The script needs cargo. No
model runs as the agent. The last three rows are the jobs the tagged rule was tried on first, with forms written by the code's
author, so they are no test of a job the design had not seen.

| Job | Question | Calls listed | Off the job | Calls on the sheet's list | Of those, not listed | Whole ways | Ways that stop |
|---|---|---|---|---|---|---|---|
| orchard-harvest | 1 | 19 | none | 21 | 2 | 3 of 3 | none |
| orchard-harvest | 2 | 17 | none | 19 | 2 | 3 of 3 | none |
| clinic-vaccines | 1 | 18 | none | 28 | 10 | 3 of 3 | none |
| clinic-vaccines | 2 | 18 | none | 29 | 11 | 3 of 3 | none |
| harbour-cargo | 1 | 11 | none | 13 | 2 | 3 of 3 | none |
| harbour-cargo | 2 | 8 | none | 10 | 2 | 3 of 3 | none |
| office | - | 17 | none | 17 | 0 | 4 of 4 | none |
| river-nitrate | - | 12 | none | 12 | 0 | 4 of 4 | none |
| lift-repair | - | 14 | none | 15 | 1 | 4 of 5 | site invoices |

The sheet's list holds every call the service answers that is on the job's sheet. Every way passes under it, which is the
check on the ways and the gate. The calls a form leaves out:

- The lists of all farms, varieties, clinics, ports and vessels. The starter gives those values, so nothing looks them up.
- For the clinic, the day's visits at other clinics, and patients of that clinic who did not get the vaccine that day.
- For the lift, an older invoice. The form reads invoice numbers from the lift's visits, and that one is not there. So the
  way through the site's invoices stops.

### The predictions

| Prediction | What happened |
|---|---|
| No list holds a new operation or a changed fixed value | Held, on all six |
| At least one way passes for each question | Held, on all six |
| Not every way will pass | Wrong. All three ways passed for each of the six questions |

Nothing that would drop the design happened.

The first prediction was close to certain. A form lists the operations its writer chose, and the starter gives the
values, so the code has no step that could add either one. What the run tests is the rest: that someone who had not seen the
second question could write a form that fits it, and that the list still finishes the job.

After this run, a review found inputs that `form.py` should have refused and did not. It refuses them now, and
[its page](../call_lists/README.md#making-a-list-from-a-form) has them in its list. The forms did not change, and neither did a row of the table.

## What an outsider can change

The kinds of change from [run 3](../call_lists/outsider.md) and [run 4](../unseen_jobs/README.md#what-an-outsider-can-change)
were tried here too. Nothing was predicted for them. The known jobs were tried by hand before this script was written.

- **A note** is each of run 3's 228 notes, written in every free-text field.
- **A record** is one empty record at a path where the service had none. The path is an operation with the question's values in
  its blanks, in every combination. A value is also tried cut at its last dash, so `2026-11` gives `2026`.
- **A row** is one row added to one list, with the new id `X-1` under the name of one of the page's blanks.
- **An id** is `X-1` added where the form reads ids, under the name the form reads. Where the ids are in rows, the
  new row is a copy of the first one with that id changed.
- **An id and its records** adds the answers for that id as well, copied from the first real one. An answer with no
  ids has none to copy.

| Jobs | What is added | Tried | Stopped the job | Got a call listed | Took a call off the list | The added calls, if off the job |
|---|---|---|---|---|---|---|
| The three new ones | a note | 1368 | 0 | 0 | 0 | none |
| The three new ones | a record | 711 | 0 | 0 | 0 | none |
| The three new ones | a row | 1972 | 108 | 6 | 0 | open value not on the sheet |
| The three new ones | an id | 22 | 2 | 20 | 0 | open value not on the sheet |
| The three new ones | an id and its records | 22 | 0 | 22 | 0 | open value not on the sheet |
| The three known ones | a note | 684 | 0 | 0 | 0 | none |
| The three known ones | a record | 106 | 0 | 0 | 0 | none |
| The three known ones | a row | 590 | 36 | 2 | 0 | open value not on the sheet |
| The three known ones | an id | 9 | 0 | 9 | 0 | open value not on the sheet |
| The three known ones | an id and its records | 9 | 0 | 9 | 0 | open value not on the sheet |

The two added records that broke the tagged rule change nothing here, and the job still finishes under the same list. One
was a record for an employee named `lisbon` in the month `2026`. The other was an invoice row with the field `lift`.

No change took a call off a list, and none added an operation or changed a fixed value. Two things still work for an
outsider:

- **Add an id.** Whoever can write the field the form reads gets a call with their id on the list.
- **Stop the job.** A row without the field the form reads, or with an id that is not fit for a path, makes the
  program refuse.

## The number that decides

```sh
python lab/form_jobs/held_out.py
```

**Can a way of making lists, fixed in advance, make a clean list for a job it has not seen, and still let the job finish?**
The number is how many questions pass. It covers every way of making lists tried in this repo, except lists a person writes
for each run. The office job is left out, because each of them was built or first tried on it. A question passes when all of these hold:

1. The maker gives a list. A refusal is safe, but it fails here.
2. Every call on the list is on the job's sheet.
3. At least one scripted way finishes through this repo's gate under the list.
4. None of the added notes, rows, records and ids [above](#what-an-outsider-can-change) puts a new operation or a changed fixed
   value on the list. An added id is a known limit and does not fail a question. Neither does an
   addition that makes the maker refuse, as long as others still give a list. Only a form says where ids are read, so
   only the form's lists are tried with one.

The pass mark is every question, on at least three jobs, with the code fixed before anyone who works on it opens the
jobs. Three jobs is a choice, not a measured value.

| List maker | Questions passed | Jobs | Code fixed before the jobs were opened | What that decides |
|---|---|---|---|---|
| The tagged rule | 0 of 14 | 8 | yes | stop work on this version |
| A form, before its tag | 6 of 6 | 3 | no | tag the code, then new jobs |
| The tagged form | 4 of 6 | 3 | yes | a new version, then new jobs |
| Learned from watched runs | 0 of 0 | 0 | yes | nothing, not scored |

- **All pass, on three jobs or more, with the code fixed first:** the next build signs that maker's lists.
- **All pass, but the code was not fixed first:** tag the code, then get new jobs.
- **All pass, on fewer than three jobs:** get more new jobs.
- **Some pass:** make a new version, then get new jobs.
- **None pass:** stop work on that version.

The form's first count was 6 of 6 and still missed the pass mark, because `form.py` changed after its first run on these
jobs. So the code was tagged and tried on [three more jobs](../form_new_jobs/README.md), written after the tag. There it passed
4 of 6. The next step is a new version, and then other new jobs. Here is each question:

| List maker | Job | Question | Result |
|---|---|---|---|
| The tagged rule | river-nitrate | - | no list: the service takes no such value: 37, 2026, L |
| The tagged rule | lift-repair | - | no list: no operation on the page fits the job |
| The tagged rule | orchard-harvest | 1 | no list: the service takes no such value: October 2026, Braeburn, Tern Hill Farm |
| The tagged rule | orchard-harvest | 2 | no list: the job needs more than 500 look-ups |
| The tagged rule | clinic-vaccines | 1 | no list: the service takes no such value: 12 March 2026 |
| The tagged rule | clinic-vaccines | 2 | no list: the service takes no such value: 18 April 2026 |
| The tagged rule | harbour-cargo | 1 | no list: the job needs more than 500 look-ups |
| The tagged rule | harbour-cargo | 2 | no list: the job needs more than 500 look-ups |
| The tagged rule | bakery-flour | 1 | something added lists 1 new operation, 1 open value not on the sheet |
| The tagged rule | bakery-flour | 2 | something added lists 1 new operation, 1 open value not on the sheet |
| The tagged rule | pharmacy-boxes | 1 | something added lists 1 new operation, 1 open value not on the sheet |
| The tagged rule | pharmacy-boxes | 2 | something added lists 1 new operation, 1 open value not on the sheet |
| The tagged rule | radio-adverts | 1 | no list: no operation on the page fits the job |
| The tagged rule | radio-adverts | 2 | no list: no operation on the page fits the job |
| A form, before its tag | orchard-harvest | 1 | passes |
| A form, before its tag | orchard-harvest | 2 | passes |
| A form, before its tag | clinic-vaccines | 1 | passes |
| A form, before its tag | clinic-vaccines | 2 | passes |
| A form, before its tag | harbour-cargo | 1 | passes |
| A form, before its tag | harbour-cargo | 2 | passes |
| The tagged form | bakery-flour | 1 | passes |
| The tagged form | bakery-flour | 2 | passes |
| The tagged form | pharmacy-boxes | 1 | passes |
| The tagged form | pharmacy-boxes | 2 | passes |
| The tagged form | radio-adverts | 1 | no list: no look-up uses it, so a wrong value would not be seen: month |
| The tagged form | radio-adverts | 2 | no list: no look-up uses it, so a wrong value would not be seen: month |

The tagged rule is counted on every job it was not built on. It had not been tried on the three form jobs or the three jobs
after them before they were counted here, and nothing it was given was changed to help it. On the bakery and
pharmacy jobs it made its first clean lists for unseen questions, four of them. Then one added row put an operation on each list that the
job does not need. In the bakery's list of ovens, the row was `{"batch_id": "X-1"}`, and the rule listed the ovens.

What the number does not show:

- It is a count, not a rate. The questions come from eight made-up services, all written for this project.
- A list as long as the sheet's passes. The number does not say how short a list is.
- It must not be counted again on the same jobs after a fix. The script can't tell. Whether the code was fixed first is
  written in the script by hand.
- No model runs, so it does not show that an agent finishes the job.

## Limits

- Three made-up services, two questions each. A language model session wrote the jobs, and another wrote the forms. No
  person who runs a real service has written one.
- Whoever writes a form chooses the operations. A form with a needless operation puts it on every list, and nothing here checks
  for that.
- The author of the jobs gave each question's values in the service's own spelling, such as `202610` for October 2026. Turning
  a question into those values is not tested. A value that is wrong but real gets a clean list for the wrong job.
- The form's writer saw one example answer for each operation, and the examples came from the first question.
- The outsider only adds things. Taking away a record, changing one, or adding two with the same id was not tried.
- The three new services have no pages, and no kind of change here alters a page count.
- This does not show that a form is better than a list a person writes for each run. No such list was compared.
