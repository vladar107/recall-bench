#!/usr/bin/env python3
"""
Every number the preprint prints, computed from the metrics-only submissions.

  python3 paper/analysis.py machines <submission files...>
  python3 paper/analysis.py pooled   <submission files...>

machines  One table per submission (run). Within-run inference is a port of
          the study's stats.py (seed 20260706): question-cluster bootstrap CIs
          (10,000 draws) and paired two-sided permutation tests on
          per-question means (20,000 permutations).
pooled    Cross-machine accuracy contrasts over all runs: two-level
          machine->question cluster bootstrap (port of aggregate_submissions.py,
          seed 7) whose machine clusters hold every run on that machine, a
          machines-fixed stratified CI, the same bootstrap over v2 runs only
          (the rule published in July 2026), plus pooled efficiency (medians,
          ratios, and cost per correct answer per arm) and question-weighted
          accuracy by category with its MCP - Files contrast (same two-level
          bootstrap, seed 8).

Reads only the files named; prints one JSON object on stdout.
Medians are upper medians: sorted(xs)[len(xs)//2].
"""
import json, random, sys
from collections import defaultdict

ARMS = ['mcp', 'skill', 'hybrid', 'files']
PAIRS = [('mcp', 'files'), ('mcp', 'skill'), ('hybrid', 'files'), ('skill', 'files')]
POOLED_PAIRS = PAIRS[:3]
METRICS = ['score', 'cost', 'secs']
CATS = ['needle', 'session-read', 'aggregate', 'multi-session', 'decision-recall']
MODEL, JUDGE = 'claude-sonnet-5', 'claude-opus-4-8'
STUDY_SEED, POOLED_SEED, CATEGORY_SEED = 20260706, 7, 8
CATEGORY_PAIR = ('mcp', 'files')


def med(xs): return sorted(xs)[len(xs)//2] if xs else None
def mean(xs): return sum(xs) / len(xs) if xs else None
def ratio(a, b): return a / b if a is not None and b else None
def is_v2(s): return s.get('config', {}).get('protocol', 'v1').startswith('v2')
def run_id(s): return f"m{s['machine_id']}_{'v2' if is_v2(s) else 'v1'}"
def graded(s): return [r for r in s['runs'] if r.get('score') is not None]
def unscored(s): return sum(1 for r in s['runs'] if r.get('score') is None and not r.get('dnf'))
def pair_key(pair): return f'{pair[0]}_vs_{pair[1]}'
def sel(rows, arm, cat='overall'): return [r for r in rows if r['arm'] == arm and cat in ('overall', r['category'])]
def arm_med(rows, arm, k): return med([r[k] for r in sel(rows, arm)])


def load(paths):
    subs = []
    for path in paths:
        with open(path) as f:
            s = json.load(f)
        cfg = s.get('config', {})
        if cfg.get('model') != MODEL or cfg.get('judge_model') != JUDGE:
            sys.exit(f"{path}: expected agent {MODEL} judged by {JUDGE}, "
                     f"got {cfg.get('model')} judged by {cfg.get('judge_model')}")
        subs.append(s)
    ids = [run_id(s) for s in subs]
    if len(set(ids)) != len(ids):
        sys.exit(f'duplicate submissions: {sorted(ids)}')
    return sorted(subs, key=run_id)


# ---- within-run inference (port of the study's stats.py) ----

def qmeans(rows, qids, metric):
    return {q: {a: mean([r[metric] for r in rows if r['qid'] == q and r['arm'] == a]) for a in ARMS}
            for q in qids}

def boot_ci(rng, base, stat, n=10000):
    samples = sorted(stat([base[rng.randrange(len(base))] for _ in base]) for _ in range(n))
    return stat(base), samples[int(0.025*n)], samples[int(0.975*n)]

def paired_perm(rng, diffs, n=20000):
    obs = mean(diffs)
    # Permuted means equal to |obs| in exact arithmetic can differ in the last float bit.
    hits = sum(abs(sum(d if rng.random() < .5 else -d for d in diffs) / len(diffs)) >= abs(obs) - 1e-12
               for _ in range(n))
    boots = sorted(mean([diffs[rng.randrange(len(diffs))] for _ in diffs]) for _ in range(10000))
    return {'diff': obs, 'ci': [boots[250], boots[9750]], 'p': (hits + 1) / (n + 1)}

def study_stats(s):
    """Draw order matches stats.py: per arm score/cost/secs CIs, then pairs x metrics."""
    rng = random.Random(STUDY_SEED)
    rows = graded(s)
    qids = sorted({r['qid'] for r in rows})
    qm = {m: qmeans(rows, qids, m) for m in METRICS}
    ci, paired = {}, defaultdict(dict)
    for a in ARMS:
        for metric, stat in (('score', mean), ('cost', med), ('secs', med)):
            base = [qm[metric][q][a] for q in qids if qm[metric][q][a] is not None]
            if base:
                ci[a, metric] = boot_ci(rng, base, stat)
    for pair in PAIRS:
        for metric in METRICS:
            diffs = [qm[metric][q][pair[0]] - qm[metric][q][pair[1]] for q in qids
                     if qm[metric][q][pair[0]] is not None and qm[metric][q][pair[1]] is not None]
            if diffs:
                paired[pair_key(pair)][metric] = paired_perm(rng, diffs)
    return ci, dict(paired)


# ---- descriptive tables ----

def arm_table(s, ci):
    rows = graded(s)
    reps = sorted({r['rep'] for r in rows})
    out = {}
    for a in ARMS:
        x = sel(rows, a)
        if not x:
            continue
        score, cost = sum(r['score'] for r in x), sum(r['cost'] for r in x)
        max_secs = max(r['secs'] for r in x)
        out[a] = {
            'runs': len(x),
            'accuracy': score / len(x),
            'accuracy_ci': list(ci[a, 'score'][1:]),
            'accuracy_by_rep': {f'rep{k}': mean([r['score'] for r in x if r['rep'] == k]) for k in reps},
            'dnf': sum(1 for r in x if r.get('dnf')),
            'median_cost': med([r['cost'] for r in x]),
            'median_secs': med([r['secs'] for r in x]),
            'median_turns': med([r['turns'] for r in x]),
            'cost_per_correct': ratio(cost, score),
            'max_secs': max_secs,
            'max_minutes': max_secs / 60,
            'max_cost': max(r['cost'] for r in x),
        }
    return out

def efficiency_ratios(rows):
    m = {(a, k): arm_med(rows, a, k) for a in ('mcp', 'skill', 'files') for k in ('secs', 'cost')}
    return {'latency_files_over_mcp': ratio(m['files', 'secs'], m['mcp', 'secs']),
            'latency_skill_over_mcp': ratio(m['skill', 'secs'], m['mcp', 'secs']),
            'cost_files_over_mcp': ratio(m['files', 'cost'], m['mcp', 'cost']),
            'cost_skill_over_mcp': ratio(m['skill', 'cost'], m['mcp', 'cost'])}

def run_ratios(rows, arms):
    def v(a, k): return arms.get(a, {}).get(k)
    return {**efficiency_ratios(rows),
            'turns_skill_over_mcp': ratio(v('skill', 'median_turns'), v('mcp', 'median_turns')),
            'cost_per_correct_files_over_mcp': ratio(v('files', 'cost_per_correct'), v('mcp', 'cost_per_correct'))}

def categories(rows, fields):
    out = {}
    for c in CATS + ['overall']:
        cells = {a: sel(rows, a, c) for a in ARMS}
        cells = {a: x for a, x in cells.items() if x}
        if cells:
            out[c] = {a: {k: f(x) for k, f in fields.items()} for a, x in cells.items()}
    return out

ACCURACY = {'accuracy': lambda x: mean([r['score'] for r in x])}


# ---- parts ----

def part_machines(subs):
    out = {}
    for s in subs:
        rows = graded(s)
        ci, paired = study_stats(s)
        arms = arm_table(s, ci)
        out[run_id(s)] = {
            'machine_id': s['machine_id'], 'protocol': s['config'].get('protocol'), 'date': s['date'],
            'n_questions': len(s['questions']), 'reps': s['config']['reps'], 'judged_runs': len(rows),
            'unscored_runs': unscored(s),
            'arms': arms,
            'paired': paired,
            'categories': {c: {a: v['accuracy'] for a, v in cell.items()}
                           for c, cell in categories(rows, ACCURACY).items()},
            'ratios': run_ratios(rows, arms),
        }
    return {'part': 'machines', 'runs': out}


def qscores(s, cat='overall'):
    qm = defaultdict(dict)
    for r in graded(s):
        if cat in ('overall', r['category']):
            qm[r['qid']].setdefault(r['arm'], []).append(r['score'])
    return [{a: sum(v) / len(v) for a, v in arms.items()} for arms in qm.values()]

def qdiffs(s, pair, cat='overall'):
    return [m[pair[0]] - m[pair[1]] for m in qscores(s, cat) if pair[0] in m and pair[1] in m]

def cluster_boot(rng, by_m, resample_machines, n=10000):
    machines = list(by_m)
    pooled = [d for m in machines for d in by_m[m]]
    boots = []
    for _ in range(n):
        ms = [machines[rng.randrange(len(machines))] for _ in machines] if resample_machines else machines
        pool = [d for m in ms for d in [by_m[m][rng.randrange(len(by_m[m]))] for _ in by_m[m]]]
        boots.append(mean(pool))
    boots.sort()
    return {'diff': mean(pooled), 'ci': [boots[int(0.025*n)], boots[int(0.975*n)]],
            'question_pairs': len(pooled), 'machines': len(machines)}

def contrasts(subs, resample_machines, by_machine=False):
    """Pair order and draw order match aggregate_submissions.py, which draws skill-files
    last, so leaving that pair out keeps the other three CIs unchanged. A machine's
    cluster holds the per-question contrasts of every run on it, in run order."""
    rng = random.Random(POOLED_SEED)
    out = {}
    for pair in POOLED_PAIRS:
        by_m = defaultdict(list)
        for s in subs:
            by_m[s['machine_id']].extend(qdiffs(s, pair))
        by_m = {m: d for m, d in by_m.items() if d}
        if not by_m:
            continue
        out[pair_key(pair)] = cluster_boot(rng, by_m, resample_machines)
        if by_machine:
            out[pair_key(pair)]['question_pairs_by_machine'] = {m: len(d) for m, d in by_m.items()}
    return out

def pooled_categories(subs):
    """Question-weighted accuracy per category over all runs, and the MCP - Files contrast
    with the primary two-level bootstrap on its own seed, so the other draws are unchanged."""
    rng = random.Random(CATEGORY_SEED)
    out = {}
    for c in CATS:
        qs = [m for s in subs for m in qscores(s, c)]
        by_m = defaultdict(list)
        for s in subs:
            by_m[s['machine_id']].extend(qdiffs(s, CATEGORY_PAIR, c))
        by_m = {m: d for m, d in by_m.items() if d}
        if qs and by_m:
            out[c] = {'questions': len(qs),
                      'accuracy': {a: mean([m[a] for m in qs if a in m]) for a in ARMS},
                      pair_key(CATEGORY_PAIR): cluster_boot(rng, by_m, resample_machines=True)}
    return out

def part_pooled(subs):
    v2 = [s for s in subs if is_v2(s)]
    rows = [r for s in subs for r in graded(s)]
    pooled_ratios = efficiency_ratios(rows)
    per_run = [efficiency_ratios(graded(s)) for s in subs]
    known = {k: [m[k] for m in per_run if m[k] is not None] for k in pooled_ratios}
    out = {'part': 'pooled', 'totals': {
        'machines': len({s['machine_id'] for s in subs}),
        'runs': len(subs),
        'questions': sum(len(s['questions']) for s in subs),
        'judged_runs': sum(len(graded(s)) for s in subs),
        'by_protocol': {p: {'submissions': len(g), 'questions': sum(len(s['questions']) for s in g),
                            'judged_runs': sum(len(graded(s)) for s in g)}
                        for p in sorted({s['config'].get('protocol', 'v1') for s in subs})
                        for g in [[s for s in subs if s['config'].get('protocol', 'v1') == p]]}}}
    out['primary'] = contrasts(subs, resample_machines=True, by_machine=True)
    out['stratified'] = contrasts(subs, resample_machines=False)
    if v2:
        out['v2_only'] = contrasts(v2, resample_machines=True, by_machine=True)
    def mcp_below_files(k):
        below = defaultdict(list)
        for s in subs:
            m, f = arm_med(graded(s), 'mcp', k), arm_med(graded(s), 'files', k)
            below[s['machine_id']].append(m is not None and f is not None and m < f)
        return sum(map(sum, below.values())), sum(1 for b in below.values() if all(b))
    runs_faster, machines_faster = mcp_below_files('secs')
    runs_cheaper, machines_cheaper = mcp_below_files('cost')
    out['efficiency'] = {
        'median_cost': {a: arm_med(rows, a, 'cost') for a in ARMS},
        'median_secs': {a: arm_med(rows, a, 'secs') for a in ARMS},
        'ratios': {k: {'pooled': v, 'min': min(known[k], default=None), 'max': max(known[k], default=None)}
                   for k, v in pooled_ratios.items()},
        'runs': len(subs),
        'machines': len({s['machine_id'] for s in subs}),
        'runs_mcp_faster_than_files': runs_faster,
        'machines_mcp_faster_than_files': machines_faster,
        'runs_mcp_cheaper_than_files': runs_cheaper,
        'machines_mcp_cheaper_than_files': machines_cheaper,
        'cost_per_correct': {a: ratio(sum(r['cost'] for r in sel(rows, a)), sum(r['score'] for r in sel(rows, a)))
                             for a in ARMS},
    }
    out['categories'] = pooled_categories(subs)
    return out


def rounded(x, key=None):
    # p keeps 5 decimals: the permutation floor 1/20001 would round up to 1e-4 at 4.
    if isinstance(x, float):
        return round(x, 5 if key == 'p' else 4)
    if isinstance(x, dict):
        return {k: rounded(v, k) for k, v in x.items()}
    if isinstance(x, list):
        return [rounded(v, key) for v in x]
    return x


PARTS = {'machines': part_machines, 'pooled': part_pooled}

if __name__ == '__main__':
    if len(sys.argv) < 3 or sys.argv[1] not in PARTS:
        sys.exit(__doc__)
    print(json.dumps(rounded(PARTS[sys.argv[1]](load(sys.argv[2:]))), indent=1))
