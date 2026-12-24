# The problem behind the questions

This page says why an AI agent needs a different kind of permission from an ordinary program. It then
shows where each of the lab's [five questions](README.md#the-questions) fits. It reports no new result. The
[glossary](terms.md) defines the lab's terms.

## Code used to act as a hidden permission

Say a person uses an expense program to fetch one hotel receipt. The program's key may open every
booking at the hotel. That rarely matters, because the program's code only ever asks for the receipt
the person typed in. What the code could do limited what a person could do through it. Nobody wrote
that limit down as a permission, but it worked as one.

An agent loses that limit in two ways:

- It is lost outright. The agent's model writes each call while it works. Give it the same key and a
  tool that sends any request, and no code stands between it and every other booking.
- Keeping it would not be enough. Suppose someone writes down the calls the old code made, and allows
  only those. The agent can still step outside what the code did, by trying another way to the same
  data.

A list at one gate also says nothing about a route that gate does not guard. The lab's gate is a
checkpoint that lets a call through only if the agent's permission lists it. The lab also has a door: a
second address for the same data, which the gate does not guard. In one small batch the permission was
the calls that three earlier agent runs of the same job had made at the gate. The gate refused nothing,
and all 12 runs got the right total. Yet 9 of the 12 also sent a call to the door, as 8 of the 12
earlier runs had. The door was closed
([learned permission](../../lab/demo_tries/learned-permission.md#result-2026-12-17)).

So the permission has to be written down, fit the task the agent has now, and hold on every route to
the data.

## Agents differ in how long they run and how much they cover

A permission that suits one agent may not suit another. Two differences matter here, and each can
change without the other. The examples are made up.

| | Short-running | Long-running |
|---|---|---|
| Small in scope | Look up one order's status | Watch one purchase for weeks until its refund arrives |
| Large in scope | Find a free hour across fifty people's calendars | Run a building repair for months as contractors come and go |

The lab has tested only the top left box: short jobs, small in scope. In the current lab, each run
gets one question, and ends when it answers. The largest jobs so far add up one trip's costs
([two to nine calls](../../lab/demo_tries/stop-trip.md#settings)) or one office's hotel spending for one month
([four ways to do it](../../lab/demo_tries/four-ways.md)).

So the lab's results leave these unknown:

- Long-running: whether a permission that fits at the start still fits weeks later, and how an agent
  acts when its permission changes partway.
- Large in scope: whether a list of exact calls can be written, or learned from watched runs, when
  the job needs hundreds of them.
- Both: whether agents go around a refusal, or leave it out of their answers, as often as they did on
  the lab's short jobs.

## Four kinds of control

A control here is anything that helps keep an agent to its permission. Each one does one of four jobs:

- Set: decide what is allowed.
- Enforce: hold the agent to it.
- Detect: notice when a control was missed or got around.
- Revoke: take the access back.

The table places each research question under one kind. The last column names the open
[backlog](../../purnell-maneuver-backlog.md) rows that mainly build, change or test a control of that kind.
The backlog is the full list, and it changes more often than this page.

| Kind | Questions | What exists in the lab | Open rows |
|---|---|---|---|
| Set | RQ4, how the list of allowed calls is written | Lists a person wrote, lists filled in from a [job's template](../../lab/jobs/README.md), and lists [learned from watched runs](../../lab/demo_tries/learned-permission.md) | PM-44, PM-60, PM-61, PM-89, PM-90, PM-117, PM-124, PM-158, PM-242 |
| Enforce | RQ1 and RQ2, what an agent does when the gate stops a call | The [gate](../gate-library.md), and the [sandbox](../../lab/srt/README.md) around the agent | PM-9, PM-10, PM-19, PM-40, PM-42, PM-43, PM-71, PM-73, PM-86, PM-87, PM-99, PM-102, PM-103, PM-137, PM-175, PM-208, PM-235, PM-236, PM-237, PM-241, PM-264, PM-265, PM-274 |
| Detect | RQ3, whether a check of the records catches a wrong report | Logs kept outside the sandbox, the [connection watch](../../lab/conn_watch/README.md) and the first [agent-monitor](../../lab/monitor/README.md) | PM-57, PM-67, PM-68, PM-81, PM-83, PM-84, PM-110, PM-119, PM-157, PM-159, PM-160 |
| Revoke | RQ5, how a permission keeps up with a change | A token's expiry time, and retiring the key that signed it. Neither takes back one run's access while it works | PM-65, PM-88, PM-91, PM-92, PM-93, PM-94 |

RQ1 sits under enforce because it starts from a refusal. It also matters for detect, because the
agent-monitor looks for reports that the records contradict.

## Taking access back pulls against having no central service

Suppose the person cancels the job while the agent is still working. The agent's access should stop
at once. Two goals then pull against each other:

- Revoking wants a check-back. The gate only learns of the change if it asks someone, such as the
  principal, the program that started the run. If it asks before every call, a change takes effect on the
  next call. But every call then waits for the answer, and if the principal is down, the agent's work
  stops.
- Having no central service wants the gate to decide alone. The lab's gate reads the signed token and asks
  nobody, so no other service can slow it or stop it. But a token works until it expires, so an
  agent whose job was cancelled can keep using it until then. Retiring the key that signed it stops it
  sooner, along with every other token that key signed.

This is RQ5. First the principal has to be able to change a permission during a run (PM-65,
PM-88). The next step is to count the calls that still get through after a change (PM-91). Then
come a gate that checks back on every call (PM-92) and one that does so only for high-risk calls
(PM-93). The last step compares the designs (PM-94). None of these is built or measured yet.
