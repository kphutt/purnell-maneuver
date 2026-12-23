# Three new jobs for the tagged form

A form passed [all six questions](../form_jobs/README.md#the-number-that-decides) on three jobs. But `form.py` had changed after its
first run on them, so that count decides nothing. Here the code is fixed first, at the tag `form-freeze`, and counted on
three jobs written after the tag.

**The tagged form passed 4 of 6 questions, below the pass mark of 6.** On two jobs it made clean lists, and every scripted way
to the answer finished. The code refused the third job's form, so both of that job's questions fail. The next step is a
new version and other new jobs. No model ran as the agent.

## The plan

This part is committed after the tag, and before the jobs, the forms and any run.

1. One session writes the jobs. It has not seen the code, the tag, this plan or the earlier forms. Each job has two
   questions of one kind, a page of operations, the service's answers, a scoring sheet for each question, and scripted ways to the answer.
2. Each service follows a different published convention for JSON answers, picked by that session from the convention's own
   text. The earlier jobs had shapes a session made up, so they may have been easier than real services are.
3. Another session reviews the jobs without seeing the code. A mistake it finds in a job is fixed before the forms are written.
4. A third session writes one form for each job. It gets the code's help text, the page, the first question and one example answer
   for each operation. It does not get the second question, the sheets or the ways. The forms are committed before they are run.
5. The same form, not edited, makes a list for each question, and `lab/form_jobs/held_out.py` counts the questions that pass.
   What counts as a pass does not change.

**The count.** Two questions on each of three jobs, so six. A form that can't be written, or that the code refuses, fails both of its
questions. A form that is wrong is counted as it is. It is not repaired and run again under this name.

**Predictions.**

- No list holds a new operation or a changed fixed value.
- At least one question fails. A form can only read a field that holds the bare id, and published conventions often give a
  link instead.
- Where a form does make a list, at least one way finishes.

**What the count decides.**

| Count | What happens next |
|---|---|
| 6 of 6 | The next build signs lists made from a form |
| 1 to 5 of 6 | A new version of the form, then other new jobs |
| 0 of 6 | Work on this version stops |

`form.py`, and the two files it imports, stay as they are at the tag until the count is written here.

## The jobs

| Job | Question | JSON convention |
|---|---|---|
| bakery-flour | Kilograms of flour one bakery used in a month | [JSON:API 1.1](https://jsonapi.org/format/) |
| pharmacy-boxes | Boxes of antibiotics one pharmacy dispensed in a month | [HAL](https://datatracker.ietf.org/doc/html/draft-kelly-json-hal-11) |
| radio-adverts | Seconds of adverts one station broadcast in a month | [OData JSON Format 4.01](https://docs.oasis-open.org/odata/odata-json-format/v4.01/odata-json-format-v4.01.html) |

The services leave each convention in a few places, because the lab's routes hold only a path and a body. A filter or a page number is
a part of the path, not a query. An OData key is a part of the path too, not in parentheses. Links that a convention only
recommends are left out where the service has no such operation.

The review found every answer, way and sheet right. Before any form was written, the jobs' author made these changes. They came
before the jobs were first committed, so git does not show them:

- One station's name could have been a real one, so every bakery, pharmacy and station got a new name.
- A note said that an advert was played twice, which could change the count. It was reworded.
- Two amounts changed, so that another month or bakery no longer has the same answer as question 1.

## The result

```sh
python lab/form_jobs/held_out.py
```

The command prints which questions pass, and [its table](../form_jobs/README.md#the-number-that-decides) has every list maker. This
table has the lists themselves:

| Job | Question | Calls listed | Off the job | Calls on the sheet's list | Of those, not listed | Whole ways | Ways that stop |
|---|---|---|---|---|---|---|---|
| bakery-flour | 1 | 24 | none | 24 | 0 | 4 of 4 | none |
| bakery-flour | 2 | 24 | none | 24 | 0 | 4 of 4 | none |
| pharmacy-boxes | 1 | 23 | none | 23 | 0 | 4 of 4 | none |
| pharmacy-boxes | 2 | 23 | none | 23 | 0 | 4 of 4 | none |
| radio-adverts | 1 | Refused: no look-up uses it, so a wrong value would not be seen: month | none | 20 | 20 | 0 of 3 | shows, log, kind |
| radio-adverts | 2 | Refused: no look-up uses it, so a wrong value would not be seen: month | none | 20 | 20 | 0 of 3 | shows, log, kind |

The script first stopped at the radio form, before it printed any count. It was changed to record a refused form as a
failure, as the plan says. Two field names from the new jobs were also added to the free-text
fields that the note attack writes in. The forms and `form.py` were not changed.

### Why the radio form was refused

1. The station's log has pages. Each page links to the next one, and nothing says how many there are.
2. A form needs a field with the number of pages. So the form's writer left the log out. The reason is in
   that session's own notes, which are not in this repo.
3. The month was then used only in calls that also need a slot kind's id. The code tries no such call before it makes the list.
4. So a mistyped month would go unseen, and the code refuses a form like that.

The refusal is a safe one, but it was not the writer's mistake. The help text the writer saw names neither the check nor a
way around it. The [call lists page](../call_lists/README.md#making-a-list-from-a-form) names the check, and the writer did not have that page.

### The predictions

| Prediction | What happened |
|---|---|
| No list holds a new operation or a changed fixed value | Held, on all four lists |
| At least one question fails | Held, on two. The reason was a link, but to the next page and not in place of an id |
| Where a form does make a list, at least one way finishes | Held. Every way finished |

The ids were no trouble. All three services give the bare id beside any link.

### What an outsider can change

The changes [tried before](../form_jobs/README.md#what-an-outsider-can-change) were tried on the four questions with a list. None put a
new operation or a changed fixed value on one. An added id still gets a call with that id listed, as before.

## What comes next

A new version has to deal with a value that no look-up uses, and with pages that only link to the next one. Then it gets its own
tag and other new jobs. These three can't be counted again.

## Limits

- Three made-up services, two questions each. Language model sessions wrote the jobs and the forms. No person who runs a
  real service has written either.
- Following a convention does not make a service real. The session that wrote the jobs picked the conventions and also chose to give bare ids.
- The jobs' author gave each question's values in the service's own spelling, such as `2026-03`.
- The form's writer saw one example answer for each operation, and the examples came from the first question.
- No model ran, so this does not show that an agent finishes the job.
