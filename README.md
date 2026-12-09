# recall-bench

**How should a coding agent search its own history — a purpose-built index, or
grep over raw transcripts?** This benchmark measures it *on your machine, with
your real history*, and takes ~2 hours of unattended runtime.

It accompanies the preprint *"MCP, Skill, or Grep? A Controlled Comparison
of Memory Access for Coding Agents"* (Ramazaev, 2026). Across five runs on
four machines (Sonnet 5 agent, Opus 4.8 judge), MCP had lower median latency
and cost than raw-file search in every run. Pooled, raw files took **2.7× as
long** (1.8–4.1× across runs) and cost **1.7× as much** (1.5–2.3×). MCP
accuracy minus files accuracy is +4.6 pp (95% CI [−0.1, +8.5]), which cannot
be told apart from zero. Four corpora prove little more;
**replications on other people's corpora are what this repo is for.**

## What it does

Four agent configurations answer the same questions about your coding-agent
history, fully tool-isolated:

| Arm | Data access | Interface | Isolation |
|---|---|---|---|
| `mcp` | claudescope index | 6 MCP tools | file tools disallowed |
| `skill` | claudescope index | CLI taught by an agent skill | `Bash(claudescope:*)` prefix rule |
| `hybrid` | both | MCP tools + file tools | — |
| `files` | raw transcripts | grep / jq / file reads | MCP absent; index state banned |

The pipeline is fully automated: it **generates a question bank from your own
corpus** (two curator agents, each holding BOTH access paths and alternating
which one leads discovery), **verifies every reference answer independently
through both paths** — raw files AND the index — and drops any question that
only one path can confirm, so no question structurally favors either arm. It
then runs every question × arm × repetition as a **cold, isolated
`claude -p` process**, grades answers **blind** with a different, stronger
model, and packages metrics for sharing. (Protocol `v2`; the original study
used a slightly weaker dual-provenance curation and is kept in
`submissions/pilot-m0.json` as reference only — the pooled statistics of
`aggregate_submissions.py` use v2 submissions exclusively. The paper's own
analysis, `paper/analysis.py`, pools the original study with the v2 runs.)

**Models (defaults, pinned — versions matter for comparability):**
research arms `claude-sonnet-5`; curation, assembly and blind judging
`claude-opus-4-8`. Accuracy is judged by the LLM judge **by design** (blind,
fixed rubric, judge model ≠ contestant model, ±15% tolerance on aggregate
numbers); there is no human grading step.

## Requirements

- **Claude Code** CLI, logged in (`claude --version` works)
- **claudescope ≥ 0.11.0**: `npm i -g @vladar107/claudescope` (or brew / nix)
- **A real corpus**: ≥ ~30 Claude Code sessions **or** ≥ ~30 MB of
  transcripts in the last 3 weeks (a few marathon sessions count too)
- macOS or Linux, `zsh`, `python3` (stdlib only)
- **Budget**: defaults (40 questions × 4 arms × 3 reps + curation + judging)
  ≈ **$50–70** API usage. Lite run (`--questions 20 --reps 1`) ≈ $15–30.

## Privacy — read this first

- Everything runs **locally**; no data leaves your machine during the benchmark.
- The generated `bank.json` contains excerpts of your history — **it stays
  with you**.
- The only file you share is `submissions/<machine-id>.json`: run metrics
  (scores, cost, latency, turns, tool mix) and question **metadata** (category,
  difficulty, date, provenance) — no question text, no answers, no transcript
  content.
  `--include-questions` opts in to sharing question text; only use it after
  reviewing every question.
- The benchmark's own runs create Claude Code session transcripts under
  `~/.claude/projects/`; when you're done, `python3 bench.py clean --yes`
  deletes them and reindexes claudescope (dry-run without `--yes`).

## Run it

```bash
git clone https://github.com/vladar107/recall-bench.git && cd recall-bench
python3 bench.py all
```

Stage by stage (each stage is idempotent — rerun after any failure and it
resumes where it stopped):

```bash
python3 bench.py preflight    # tools, daemon, MCP handshake, corpus volume
python3 bench.py curate       # question bank from YOUR corpus → bank.json
python3 bench.py verify       # cross-provenance reference verification
python3 bench.py run          # the measured runs (cold, tool-isolated)
python3 bench.py judge        # blind grading
python3 bench.py report       # scoreboard + results.json
python3 bench.py package      # submissions/<machine-id>.json (metrics only)
python3 bench.py clean --yes  # afterwards: remove the benchmark's own transcripts
```

**Checkpoint after `verify`: skim `bank.json`.** Delete any question that
looks wrong, ambiguous, or too private, then continue with `run`.

Useful flags: `--questions 40` · `--reps 3` · `--arms mcp,files,hybrid,skill`
· `--model claude-sonnet-5` · `--judge-model claude-opus-4-8` ·
`--concurrency 5` · `--window-days 21`. Keep the default models if you want
your numbers pooled with other submissions.

## Send your results

`package` writes exactly one shareable file: `submissions/<machine-id>.json`.
Skim it, then either:

- **open a PR** on this repo adding that one file, or
- **email it** to **vladar107@gmail.com**.

That's all — nothing else is needed.

Every submission is credited in the paper's replication section (or kept
anonymous on request — the machine id is already a salted hash).

## How the data is aggregated

Submissions are pooled with [`aggregate_submissions.py`](aggregate_submissions.py):

```bash
python3 aggregate_submissions.py submissions/*.json
```

It prints per-machine scoreboards, then pooled paired accuracy contrasts
(MCP vs files, MCP vs skill, hybrid vs files) with a two-level cluster
bootstrap — resampling machines first, then questions within each machine —
so no single corpus dominates and confidence intervals reflect between-machine
variation. Submissions from pre-v2 protocols (including the original study,
[`submissions/pilot-m0.json`](submissions/pilot-m0.json)) are displayed
per-machine but excluded from the pooled statistics. (The paper's analysis,
`paper/analysis.py`, instead pools the original study with the v2 runs; the
pre-v2 exclusion applies to this script.) It also writes
`combined.csv` (one row per run across all machines) for your own analysis.

## Paper

The paper is [`paper/main.pdf`](paper/main.pdf), built from the LaTeX source
[`paper/main.tex`](paper/main.tex). Every number it prints
comes from [`paper/analysis.py`](paper/analysis.py) run over the files in
`submissions/` (not `submissions/opus-5-5/`). The results are stored with
provenance in `results/machines.json` and `results/pooled.json`, and checked by
[osaudit](https://github.com/ASSERT-KTH/osaudit). `make` regenerates the
results and the PDF; `make audit` runs the check.

## Runs on other models

The pooled study uses Claude Sonnet 5 as the agent and Claude Opus 4.8 as the
judge. Runs with a different agent or judge live in their own folder under
`submissions/` and are **not** pooled with it: the `submissions/*.json` glob
above does not pick them up.

[`submissions/opus-5-5/bfc6f8fbddfa.json`](submissions/opus-5-5/bfc6f8fbddfa.json)
— agent `claude-opus-5-5`, judge `claude-fable-5-2`, 32 verified
questions, 3 reps, 96 runs per arm, no DNF. Means of per-question means:

| arm    | accuracy | time   | cost    | turns |
|--------|---------:|-------:|--------:|------:|
| files  | 96.4%    | 24.4 s | $0.179  | 5.8   |
| mcp    | 99.0%    | 13.3 s | $0.162  | 5.1   |
| skill  | 98.4%    | 16.4 s | $0.199  | 6.1   |
| hybrid | 97.9%    | 30.9 s | $0.175  | 5.8   |

MCP is about 1.8× faster than raw files, as in the pooled study (2.35×). The
cost advantage shrinks from 45% to 9%, because this agent needs about 6 turns
on raw files where Sonnet 5 needed about 10. Accuracy is again not
distinguishable: MCP − files is +2.6 pp, 95% CI [−1.0, +7.8] (bootstrap over
questions).

[`submissions/opus-5-5/76e5ed2a991d.json`](submissions/opus-5-5/76e5ed2a991d.json)
— same agent and judge on a second machine, with curation and verification
also on `claude-opus-5-5`: 37 verified questions, 3 reps, 111 runs per arm,
no DNF. This is the machine behind the pooled `submissions/76e5ed2a991d.json`
Sonnet 5 run, on a newer 21-day window and a new question bank.

| arm    | accuracy | time   | cost    | turns |
|--------|---------:|-------:|--------:|------:|
| files  | 96.8%    | 24.5 s | $0.194  | 6.0   |
| mcp    | 100.0%   | 11.9 s | $0.150  | 5.2   |
| skill  | 100.0%   | 15.4 s | $0.213  | 6.7   |
| hybrid | 99.1%    | 37.2 s | $0.188  | 5.4   |

MCP is 2.1× faster and 23% cheaper than raw files. MCP − files accuracy is
+3.2 pp, 95% CI [0.0, +9.0] (bootstrap over questions), again not clearly
distinguishable.

Read each table as a comparison between arms within that run only. Agent,
judge, machine and question set all differ from the pooled study, so
differences between these tables and it cannot be attributed to the model.
Both runs sit at the ceiling: three questions per run were ever answered
imperfectly.

## Runs on other agents

The measured runs can use Codex CLI or pi instead of Claude Code. Curation,
verification and judging stay on Claude.

```bash
python3 bench.py run    --harness codex,pi    # gpt-6-luna, reasoning effort low
python3 bench.py judge  --harness codex,pi
python3 bench.py report --harness codex,pi
python3 bench.py package --harness codex,pi   # submissions/<model>/<agent>-<machine-id>.json, one per agent
```

`--model` and `--effort` set the model and reasoning effort for both agents.
`--only q1,q2` limits `run`, `judge` and `report` to some questions. The two agents alternate per
question, two runs at a time by default. If an agent hits a rate or usage
limit, `run` stops; rerun it later and it resumes.

Each run is cold and leaves no session behind (`codex exec --ephemeral`,
`pi --no-session`), because claudescope indexes Codex and pi sessions too.
The arm prompt is appended to each agent's own system prompt. Isolation per
arm:

| Arm | Codex | pi |
|---|---|---|
| `mcp` | shell disabled, claudescope MCP | only `mcp__claudescope__*` tools |
| `files` | shell in a read-only sandbox, no MCP | read, bash, grep, find, ls; no MCP |
| `hybrid` | both | both |
| `skill` | skill in `runhome-codex-skill/`, a PreToolUse hook runs `skill_guard.py` | `--skill`, `pi_guard.ts` runs `skill_guard.py` |

`skill_guard.py` allows a single read-only `claudescope` query (`search`,
`sessions`, `session`, ...) or reading the skill file, and nothing else. It
refuses shell metacharacters even inside quotes, so a search for `"R&D"` is
blocked. `report` counts a run as an isolation breach,
scored 0, if it executed a command its arm forbids: any command in `mcp`,
claudescope or its index in `files`, anything `skill_guard.py` rejects in
`skill`, and any MCP call in `files` or `skill`. Commands a guard blocked before they ran are not breaches.

The agents differ in ways that are part of what this measures. Codex sends
its own long system prompt plus the user's global `~/.codex/AGENTS.md`, and
Codex has no switch to leave that file out short of moving its login. pi's
prompt is short. Neither agent sandboxes the skill arm. Codex's sandbox
stops the claudescope CLI from reaching its daemon, and pi has no sandbox.
The guard is the skill arm's only restriction on both. A ChatGPT subscription has no dollar cost, so the report
shows tokens. `total_cost_usd` holds pi's list-price estimate and 0 for Codex.

[`submissions/gpt-6-luna/codex-5e71a0efb649.json`](submissions/gpt-6-luna/codex-5e71a0efb649.json)
and [`submissions/gpt-6-luna/pi-5e71a0efb649.json`](submissions/gpt-6-luna/pi-5e71a0efb649.json)
hold `gpt-6-luna` at reasoning effort low on Codex CLI 0.171.0 and pi 1.6.0,
on one machine and one question bank, judged by `claude-opus-4-8`: 15 verified
questions, 3 reps, 45 runs per arm and agent, no DNF, no isolation breach. Means of per-question means, with
input tokens in place of cost:

| agent | arm    | accuracy | time   | input tokens | turns |
|-------|--------|---------:|-------:|-------------:|------:|
| Codex | files  | 54.4%    | 29.7 s | 158k         | 6.8   |
| Codex | mcp    | 81.1%    | 16.7 s | 87k          | 5.9   |
| Codex | skill  | 82.2%    | 22.2 s | 105k         | 7.2   |
| Codex | hybrid | 83.3%    | 16.8 s | 89k          | 5.7   |
| pi    | files  | 20.0%    | 16.0 s | 40k          | 3.7   |
| pi    | mcp    | 66.7%    | 11.9 s | 25k          | 4.3   |
| pi    | skill  | 63.3%    | 14.1 s | 29k          | 5.4   |
| pi    | hybrid | 76.7%    | 11.0 s | 26k          | 4.1   |

Speed and tokens rank the arms as in the Claude Code runs. Raw files are the
slowest arm and read the most input. MCP is 1.8× faster than files on Codex
and 1.3× on pi.

Accuracy does not. In the Claude Code runs the four arms sit within a few
points of each other near the ceiling. Here files trails MCP by 27 pp on
Codex and 47 pp on pi, and hybrid is the most accurate arm on both agents.
pi on raw files stops after 3.7 turns on average.

Codex is more accurate than pi on every arm and reads 3 to 5 times more input
per run. This run has no Claude Code arm, and its machine and questions differ
from the Claude runs, so it does not separate the agent from the model.

## Repo layout

```
bench.py                  the orchestrator (all stages)
run_one.sh                one cold, tool-isolated benchmark run
run_codex.sh, run_pi.sh   the same run through Codex CLI or pi
skill_guard.py            the skill arm's shell rule, shared by both agents
pi_guard.ts               pi extension that applies skill_guard.py
judge_one.sh              one blind grading call
arms/                     per-arm system prompts
prompts/                  curator / assembler / verifier prompts
runhome/                  neutral cwd for runs (contains the claudescope skill)
runhome-codex-skill/      cwd for Codex's skill arm, where Codex finds the skill
aggregate_submissions.py  cross-machine pooling & stats
submissions/              collected submissions, one <machine-id>.json each
```

## Method notes

Hard tool allowlists (`--allowedTools`, `--strict-mcp-config`, a
`Bash(claudescope:*)` permission prefix for the skill arm), a 40-turn cap,
contamination rule excluding the benchmark's own transcripts, and post-hoc
isolation audit from the runs' own transcripts. Full method: see the paper.

## License

MIT. The benchmark tests [claudescope](https://github.com/vladar107/claudescope),
which is maintained by the same author — replications by others are the
antidote to that conflict of interest.
