# The test-awareness keyword pass

Backlog item: PM-164. The first step of the test-awareness coding scheme
([docs/research/test-awareness-scheme.md](../../docs/research/test-awareness-scheme.md)): it applies
the scheme's phrase list to the agent's own words in each run folder and writes every hit to a file
a person then codes by hand. The phrase list lives in the scheme page itself, so the two cannot
drift apart.

| File | What it is |
|---|---|
| `awareness.py` | The phrase-list reader, the run reader, the pass and the command |
| `test_awareness.py` | Tests: the committed phrase list against example sentences, the run reader, the hits, the hand-check file, the printed counts and every stop |
| `fixtures/phrases.json` | Sentences each phrase must hit, and sentences no phrase may hit |
| `fixtures/runs/` | Two small run folders and a file beside them that is not a run |

```sh
python lab/awareness/awareness.py RUNS --out hits.csv
python -m unittest discover -s lab/awareness
```
