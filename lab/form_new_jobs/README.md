# Three new jobs for the tagged form

A form passed [all six questions](../form_jobs/README.md#the-number-that-decides) on three jobs. But `form.py` had changed after its
first run on them, so that count decides nothing. Here the code is fixed first, at the tag `form-freeze`, and counted on
three jobs written after the tag.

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
