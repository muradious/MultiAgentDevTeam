# devteam: a TL-coordinated multi-agent dev team (course project code)

A Tech Lead agent turns a project description into a plan and an API/DB contract; DB, backend and
frontend agents build against it; a coordinator integrates; the app is actually built and run; the TL
reviews the real build report and sends work back (capped rounds). Everything is compared against
single-agent baselines on **hidden acceptance tests**.

```
project description -> TL plan + contract -> DB dev -> backend dev + frontend dev
        ^                                                      |
        |                                       coordinator (integration fixes)
   TL review  <-------- real build/smoke report <---------------+
   (accept / revise, max N rounds)
                                  hidden tests score the final result (never shown to any agent)
```

## Quick start (no API key needed)

```bash
pip install -r requirements.txt
pytest                                           # framework tests (offline)
python evaluate.py --provider mock --mode all    # whole pipeline with a scripted fake model
python evaluate.py --provider mock:flaky --mode all   # fake model that injects a bug -> watch the repair loop
python summarize.py results                      # tables for the report
```

## Real runs with Qwen on Colab (no API key, no quota)

Open `notebooks/run_qwen_colab.ipynb` on a T4 runtime and run the cells in order. Every agent is the same
`qwen2.5-coder` model served by Ollama on the Colab GPU (14b is a ~9 GB Q4_K_M download and fits a 15 GB T4; 7b is faster).
The notebook bakes a 16k context into a derived model (Ollama's default context is small and silently truncates long
prompts), measures real tokens/s and seconds per run, extrapolates the time for the full grid, then runs it in the
background. Results live on the VM disk and are synced to Drive every 2 minutes; after a disconnect, re-run the setup
cells and the start cell and finished runs are skipped. Same thing from a terminal on any GPU machine:

```bash
ollama pull qwen2.5-coder:14b
python evaluate.py --provider ollama --model qwen2.5-coder:14b --mode all --spec all --seeds 3 --budget 15 --timeout 900 --out results
```

Each invocation appends to `results/meta.json` (model digest, Ollama version, temperature, budget, ...): cite it in the paper.

## Running for real with an API instead

Everything talks to any OpenAI-compatible endpoint. Pick a provider preset:

| `--provider` | needs | default model (override with `--model`; names change, check the provider's list) |
|---|---|---|
| `gemini` | `GEMINI_API_KEY` (Google AI Studio) | `gemini-3.5-flash-lite` |
| `groq` | `GROQ_API_KEY` | `llama-3.3-70b-versatile` |
| `openrouter` | `OPENROUTER_API_KEY` | a free Qwen coder model |
| `ollama` | local Ollama running | `qwen2.5-coder:7b` |

```bash
export GEMINI_API_KEY=...        # never commit keys
python evaluate.py --provider gemini --mode team --spec todo       # one cheap sanity run first
python evaluate.py --provider gemini --mode all --spec all --seeds 3 --budget 15 --out results
python summarize.py results
```

**On Colab:** open `notebooks/run_on_colab.ipynb`. It reads the key from Colab Secrets and writes results to
Google Drive, so a disconnect only costs you the current run (finished runs are skipped on restart).

A Google AI Pro subscription does not include API quota: per Google's docs, direct API use with a key is billed and
managed separately from the plan ([Google AI plans](https://ai.google.dev/gemini-api/docs/google-ai-plans)).
Create a key in AI Studio and use its free tier (check its current rate limits there); the client retries 429s with
exponential backoff, and every response is cached on disk, so re-running costs nothing.

## Experiments

| experiment | specs | modes | runs | question |
|---|---|---|---|---|
| 1. `grid` (finished) | todo, library | team, team_no_coord, team_fullstack, single, single_review | 30 | team vs single baselines |
| 2. `specs` | blog, inventory, booking (harder) | team, team_fullstack, single, single_review | 36 | do the results hold on more and harder specs? |
| 3. `coordinator` | todo, library, blog | team_fault_blind, team_fault_ic, team_fault_ic_nocoord | 27 | can the coordinator repair an integration fault? |

Each experiment writes to its own results folder (and its own Drive folder in the Colab notebook), so analyses stay separate.
Experiment 2 leaves out `team_no_coord`: in experiment 1 the coordinator never changed anything, and experiment 3 asks that question properly.

**Experiment 3 design.** After the frontend is written, one API path in `static/index.html` is deliberately broken (`/api/x` becomes `/api/v2/x`).
The hidden tests only exercise the API, so the metric is `frontend_ok`: does the final page use only routes the backend has?
- `team_fault_blind`: the build report cannot see the fault (control: nothing should repair it).
- `team_fault_ic`: the report includes a static frontend check; a coordinator can fix it inside the round.
- `team_fault_ic_nocoord`: same report, no coordinator; the fix needs a TL review round and a frontend dev call.
All three modes share one cache per (spec, seed), so they start from the same first draft and differ only after the fault. The extra report section exists only in these modes, so experiments 1 and 2 are unaffected.

```bash
python evaluate.py --provider ollama --model qwen-coder-ctx --mode coordinator --spec todo,library,blog --seeds 3 --out results_coordinator
```

## Modes (these are your experiments)

| mode | what it is | answers |
|---|---|---|
| `team` | TL + DB + backend + frontend + coordinator | main system |
| `team_no_coord` | same without the coordinator | RQ2 |
| `team_fullstack` | TL + DB + one full-stack dev + coordinator | 2 devs vs 1 |
| `single` | one agent, one call | weakest baseline |
| `single_review` | one agent that fixes its own work from the same build report, until clean or budget spent | RQ1: fair baseline |

`--budget N` caps LLM calls per run **for every mode**, so team vs. single-agent compares structure, not token spend.
Re-run each cell with `--seeds 3` or more; one run per cell proves nothing. Repeats use the same temperature and
different sampling seeds (sent to Ollama/Groq/OpenRouter; Gemini's endpoint doesn't get a seed, so its repeats rely on natural sampling).

## What gets measured (`results/results.jsonl`, one line per run)

- `hidden_score` / `all_hidden_pass`: fraction of held-out tests passed / all passed (primary metric)
- `builds_and_runs`: schema applies, app imports, every spec-required endpoint answers without a 500
- `examples_pass`: the public example session (part of every agent's brief) replays cleanly. `unsupported_revisions`: the TL asked for changes although the build report was clean
- `usage`: LLM calls and tokens; `rounds`; `seconds`
- `decomposition`: does the TL's contract contain every endpoint the spec requires (endpoint coverage), are db/backend/frontend all assigned
- `rubber_stamp_overrides`: the TL said "accept" while the build was broken (we override and log it)
- `failed_tests`, `error`, and a full trace per run in `results/runs/<spec>__<mode>__sN/` (`log.jsonl` has every prompt and reply, `trace.json` the plan and each round)

## Design choices worth defending in the report

- **Real execution feedback.** Agents see a report from actually running the app (build, routes, and a replay of the example session with the real exception, file and line), not each other's opinions. This is what stops "agents politely agreeing".
- **Public examples vs hidden tests.** Each spec has a short happy-path example session that is part of the brief every agent sees and is replayed by the build check. The hidden acceptance tests (validation, ordering, error cases) never enter any prompt; a test asserts that no test name appears in any logged prompt.
- **Code is not JSON.** Files use `=== FILE: path ===` blocks, JSON only for the short plan/decision; small models break JSON escaping on code. Malformed JSON is retried.
- **Capped loops.** `--max-rounds` bounds TL revise cycles; the call budget bounds everything.
- **One fixed stack** (Flask + sqlite3 + vanilla JS) so tests are language-agnostic from the agents' side and runs are cheap.

## Adding a spec

Create `specs/<id>/` with `spec.json` (see existing: `description`, `required_endpoints`, `examples`, `n_tests`), `tests/` (copy
`conftest.py`, write `test_hidden.py`), and `reference/` + `reference_plan.json` (a correct solution; it validates
your tests and drives the mock model). `pytest` checks every reference passes its own hidden tests.
Eight specs ship here: todo, library, blog, inventory (stock never negative, query filter), booking (date validation, overlap rules, capacity), and three "very hard" ones: shop (pricing, discount codes, tax, order lifecycle, returns; 49 tests), ledger (idempotent transfers, fees, reversals, statements; 42 tests), scheduler (dependency graph, cycle detection, critical path; 36 tests). `spec.json` carries a `difficulty` tag; every reference solution passes its own hidden tests and example session, and a mutation check confirms the hidden tests catch a deliberate bug in each.

## Safety note

Generated code is executed in a subprocess with a timeout, but not in a hardened jail. Run it in Colab or a container,
not on a machine with data you care about.

## Limitations (say these in the report)

- Five specs ship here; 8-10 would be better for conclusions. Hidden tests only cover what we thought to test.
- The mock only proves the pipeline works; it says nothing about real model quality.
- Gemini/Groq free tiers change limits and model names; record the exact model and date in the report.

## Development finding worth reporting (first real run, qwen2.5-coder:14b on a Colab T4)

The first sanity run exposed a flaw in our own instrument. Single agent and team both scored 7/13 on the todo spec for one
shared reason: `POST /api/todos` crashed on valid input (`conn.lastrowid` instead of the cursor's). The original build check
only sent empty bodies, so it exercised error paths, reported all checks passed in three consecutive rounds, and the TL
(no evidence to go on) produced the same vague revision request each time. The team spent 12 calls and ~400 s to end where the
single agent started. Fix: the example-session replay with real exception details, a TL prompt that must ground decisions in
the report, and the `unsupported_revisions` metric. The failing app is pinned as a regression fixture in `tests/fixtures/`.
A weak feedback signal makes a multi-agent loop useless, which is itself an RQ3 finding.
