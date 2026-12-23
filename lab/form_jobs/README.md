# Three jobs for a list made from a form

The [tagged rule](../call_lists/README.md#making-a-list-from-the-job) guesses three things: the values a job fixes, which operations fit the job, and
where the open ids are. An added record changed the first guess, and an added row changed the third. On
[two jobs it had not seen](../unseen_jobs/README.md) the second guess failed, and the rule refused both.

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

All three forms were refused, so no question got a list: `refused: the form must have exactly these fields: values, ids, pages,
calls`. None of the three services has pages, and each form left `pages` out. The help text did not say that a form with
no pages must still have the field.
