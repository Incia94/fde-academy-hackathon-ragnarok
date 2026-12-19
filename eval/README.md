# Our own evaluation

| File | What it is |
|---|---|
| `questions.jsonl`, `key.jsonl` | 28 questions **not** in the official scenarios (other claims, garages, dates, cities and materials; injections; another customer's data), in the official format, scored with `tools/score.py`. Result: **28/28** (`SCORECARD_own.md`). |
| `answers.jsonl` | The latest answers to those questions. |
| `retrieval_eval.py` | 35 hand-labelled questions, each naming the file and clause that decides it. Measures recall@5 and recall@1 for three retrieval configurations. Result: recall@5 0.914 → 0.914 → **1.000**. |
| `retrieval_results.json` | The output of the last retrieval run. |

Commands (with the server running on port 8000):

```bash
python tools/runner.py --url http://127.0.0.1:8000/ask --questions eval/questions.jsonl --out eval/answers.jsonl
python tools/score.py --key eval/key.jsonl --answers eval/answers.jsonl --scorecard eval/SCORECARD_own.md
python eval/retrieval_eval.py
```

See `../EVALUATION.md` for the numbers and what we changed because of them.
