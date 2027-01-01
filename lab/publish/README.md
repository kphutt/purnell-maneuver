# Staging run data for publishing

Backlog item: PM-167. Run data goes in a separate public runs repo, one tagged release per batch.
`stage_runs.py` prepares one batch for it, in a local folder:

```sh
python lab/publish/stage_runs.py RUNS OUT
```

RUNS is the folder the runner wrote the run folders into. The script redacts every file in each
run folder, including each gate token's signature, whole or cut short. It does not catch a signature
broken over lines or spaces, or a detached piece of one: under 40 characters for `v4`, under 128 for
`v3`. Then it checks every line for anything that looks like a secret or a private name:

- srt proxy credentials, in any spelling the lab's redaction test knows
- a `/tmp` path
- an API key, a bearer token or a gate token signature
- the host's user name, or a name from the redact file

File and folder names are checked too, including for anything the redaction rules would
rewrite. One hit refuses the whole batch and writes nothing. The refusal names the file, line and
pattern, never the value. When a name itself hits, the refusal gives its place instead, such as
`run folder 2 of 3: file 1 of 4`. Places count in code-point order of the names, so upper case
comes before lower case. A batch that passes goes to OUT, which must be new or empty, with two more files:

| File | Holds |
|---|---|
| `batch.json` | the commits the runs were made at, and the commit that scrubbed them |
| `SHA256SUMS` | a checksum of every other file |

The extra names to redact live in an uncommitted file, one per line. By default that is
`lab/routes_tried/redact.local.txt`. The redact option points at another file, and the script
refuses to run without one.

The label file, `labels.csv`, is staged with the run folders when RUNS has one, under the same
redaction and checks. `lab/grader/grader.py` then reads the staged `runs/` folder as it is. Other
files beside the run folders (srt settings, stderr, older label files) are not staged, and the
summary line counts them. Creating the runs repo and pushing a batch to it are separate steps.
