#!/usr/bin/env python3
"""
Every number the preprint prints, computed from the metrics-only submissions.

  python3 paper/analysis.py pilot    submissions/pilot-m0.json
  python3 paper/analysis.py machines <submission files...>
  python3 paper/analysis.py pooled   <pilot and v2 submission files...>

pilot     The original single-machine study (pre-v2 protocol). Inference is a
          port of the study's stats.py (seed 20260706): question-cluster
          bootstrap CIs (10,000 draws) and paired two-sided permutation tests
          on per-question means (20,000 permutations).
machines  One table per submission, with the same within-run inference.
pooled    Cross-machine accuracy contrasts over v2 submissions: two-level
          machine->question cluster bootstrap (port of aggregate_submissions.py,
          seed 7), a machines-fixed stratified CI, a sensitivity run with the
          pilot substituted for its machine's v2 run, plus pooled efficiency.

Reads only the files named; prints one JSON object on stdout.
Medians are upper medians: sorted(xs)[len(xs)//2].
"""
import json, random, sys
from collections import Counter, defaultdict
from datetime import date, timedelta

ARMS = ['mcp', 'skill', 'hybrid', 'files']
PAIRS = [('mcp', 'files'), ('mcp', 'skill'), ('hybrid', 'files'), ('skill', 'files')]
POOLED_PAIRS = PAIRS[:3]
METRICS = ['score', 'cost', 'secs']
CATS = ['needle', 'session-read', 'aggregate', 'multi-session', 'decision-recall']
SYNTHESIS = ('aggregate', 'multi-session')
MODEL, JUDGE = 'claude-sonnet-5', 'claude-opus-4-8'
STUDY_SEED, POOLED_SEED = 20260706, 7


def med(xs): return sorted(xs)[len(xs)//2] if xs else None
def mean(xs): return sum(xs) / len(xs) if xs else None
def ratio(a, b): return a / b if a is not None and b else None
def is_v2(s): return s.get('config', {}).get('protocol', 'v1').startswith('v2')
def run_id(s): return f"m{s['machine_id']}_{'v2' if is_v2(s) else 'v1'}"
def graded(s): return [r for r in s['runs'] if r.get('score') is not None]
def unscored(s): return sum(1 for r in s['runs'] if r.get('score') is None and not r.get('dnf'))
def pair_key(pair): return f'{pair[0]}_vs_{pair[1]}'
def sel(rows, arm, cat='overall'): return [r for r in rows if r['arm'] == arm and cat in ('overall', r['category'])]
def tool(r, kind): return r.get('tool_mix', {}).get(kind, 0)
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
    hits = sum(abs(sum(d if rng.random() < .5 else -d for d in diffs) / len(diffs)) >= abs(obs)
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
FIGURES = {**ACCURACY,
           'median_secs': lambda x: med([r['secs'] for r in x]),
           'median_cost': lambda x: med([r['cost'] for r in x])}


def bank(s):
    qs, cfg = s['questions'], s['config']
    end = date.fromisoformat(s['date'])
    start = end - timedelta(days=cfg['window_days'])
    weeks = [0] * (cfg['window_days'] // 7)
    for q in qs:
        day = date.fromisoformat(q['day'])
        if not start <= day <= end:
            sys.exit(f"question {q['id']} day {q['day']} outside window {start}..{end}")
        # The window includes both endpoints (22 days for 21-day windows), so the
        # end date folds into the last week, as in the draft's 13/11/17 spread.
        weeks[min((day - start).days // 7, len(weeks) - 1)] += 1
    cats = Counter(q['category'] for q in qs)
    return {'questions': len(qs),
            'by_category': {c: cats[c] for c in CATS if cats[c]},
            'by_provenance': dict(sorted(Counter(q['provenance'] for q in qs).items())),
            'window': {'start': start.isoformat(), 'end': end.isoformat(), 'days': cfg['window_days']},
            'by_week': {f'week{i + 1}': n for i, n in enumerate(weeks)}}


# ---- parts ----

def part_pilot(subs):
    if len(subs) != 1 or is_v2(subs[0]):
        sys.exit('pilot: pass exactly one pre-v2 submission')
    s = subs[0]
    rows = graded(s)
    ci, paired = study_stats(s)
    arms = arm_table(s, ci)
    for a, t in arms.items():
        for metric in ('cost', 'secs'):
            est, lo, hi = ci[a, metric]
            t[f'question_median_{metric}'] = {'estimate': est, 'ci': [lo, hi]}
    cats = categories(rows, FIGURES)
    hyb = [r for r in s['runs'] if r['arm'] == 'hybrid']
    skill = [r for r in s['runs'] if r['arm'] == 'skill']
    mcp_only = sum(1 for r in hyb if tool(r, 'mcp') and not tool(r, 'file'))
    return {
        'part': 'pilot',
        'source': {'machine_id': s['machine_id'], 'protocol': s['config'].get('protocol'), 'date': s['date']},
        'bank': bank(s),
        'runs': {'judged': len(rows), 'reps': s['config']['reps'],
                 'unscored': unscored(s),
                 'dnf': sum(1 for r in rows if r.get('dnf')),
                 'dnf_files_synthesis': sum(1 for r in rows if r.get('dnf') and r['arm'] == 'files'
                                            and r['category'] in SYNTHESIS)},
        'arms': arms,
        'paired': paired,
        'ratios': {**run_ratios(rows, arms),
                   'latency_skill_minus_mcp_secs': arms['skill']['median_secs'] - arms['mcp']['median_secs'],
                   'aggregate_accuracy_mcp_minus_files': cats['aggregate']['mcp']['accuracy']
                                                         - cats['aggregate']['files']['accuracy']},
        'categories': cats,
        'hybrid_tool_preference': {
            'runs': len(hyb), 'mcp_only': mcp_only,
            'mixed': sum(1 for r in hyb if tool(r, 'mcp') and tool(r, 'file')),
            'files_only': sum(1 for r in hyb if tool(r, 'file') and not tool(r, 'mcp')),
            'mcp_only_share': mcp_only / len(hyb),
            'mcp_calls': sum(tool(r, 'mcp') for r in hyb),
            'file_calls': sum(tool(r, 'file') for r in hyb)},
        'skill_persisted': {
            'runs': len(skill),
            'runs_with_persisted': sum(1 for r in skill if tool(r, 'persisted')),
            'persisted_reads': sum(tool(r, 'persisted') for r in skill)},
    }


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


def qdiffs(s, pair):
    qm = defaultdict(dict)
    for r in graded(s):
        qm[r['qid']].setdefault(r['arm'], []).append(r['score'])
    means = [{a: sum(v) / len(v) for a, v in arms.items()} for arms in qm.values()]
    return [m[pair[0]] - m[pair[1]] for m in means if pair[0] in m and pair[1] in m]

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
    last, so leaving that pair out keeps the other three CIs unchanged."""
    rng = random.Random(POOLED_SEED)
    out = {}
    for pair in POOLED_PAIRS:
        by_m = {s['machine_id']: qdiffs(s, pair) for s in subs}
        by_m = {m: d for m, d in by_m.items() if d}
        if not by_m:
            continue
        out[pair_key(pair)] = cluster_boot(rng, by_m, resample_machines)
        if by_machine:
            out[pair_key(pair)]['question_pairs_by_machine'] = {m: len(d) for m, d in by_m.items()}
    return out

def part_pooled(subs):
    v2 = [s for s in subs if is_v2(s)]
    pilots = [s for s in subs if not is_v2(s)]
    if not v2 or len(pilots) > 1:
        sys.exit('pooled: pass at least one v2 submission and at most one pilot')
    rows = [r for s in v2 for r in graded(s)]
    pooled_ratios = efficiency_ratios(rows)
    per_machine = [efficiency_ratios(graded(s)) for s in v2]
    known = {k: [m[k] for m in per_machine if m[k] is not None] for k in pooled_ratios}
    out = {'part': 'pooled', 'totals': {
        'machines': len({s['machine_id'] for s in subs}),
        'v2_machines': len({s['machine_id'] for s in v2}),
        'submissions': len(subs), 'v2_submissions': len(v2),
        'questions': sum(len(s['questions']) for s in subs),
        'v2_questions': sum(len(s['questions']) for s in v2),
        'judged_runs': sum(len(graded(s)) for s in subs),
        'by_protocol': {p: {'submissions': len(g), 'questions': sum(len(s['questions']) for s in g),
                            'judged_runs': sum(len(graded(s)) for s in g)}
                        for p in sorted({s['config'].get('protocol', 'v1') for s in subs})
                        for g in [[s for s in subs if s['config'].get('protocol', 'v1') == p]]}}}
    out['primary'] = contrasts(v2, resample_machines=True, by_machine=True)
    out['stratified'] = contrasts(v2, resample_machines=False)
    if pilots:
        pilot = pilots[0]
        twin = [s for s in v2 if s['machine_id'] == pilot['machine_id']]
        if not twin:
            sys.exit(f"pooled: the pilot's machine {pilot['machine_id']} has no v2 submission, "
                     'so sensitivity and same_machine cannot be computed; pass its v2 file or drop the pilot')
        out['sensitivity'] = {'substituted_machine': pilot['machine_id'], **contrasts(
            [pilot if s is twin[0] else s for s in v2], resample_machines=True)}
        same = {}
        for label, s in (('v1', pilot), ('v2', twin[0])):
            _, paired = study_stats(s)
            same[label] = {'protocol': s['config'].get('protocol'),
                           'accuracy': {a: mean([r['score'] for r in sel(graded(s), a)]) for a in ARMS},
                           'mcp_vs_files': paired.get('mcp_vs_files', {}).get('score')}
        out['same_machine'] = {'machine_id': pilot['machine_id'], **same}
    def mcp_below_files(k):
        meds = [(arm_med(graded(s), 'mcp', k), arm_med(graded(s), 'files', k)) for s in v2]
        return sum(1 for m, f in meds if m is not None and f is not None and m < f)
    out['efficiency'] = {
        'median_cost': {a: arm_med(rows, a, 'cost') for a in ARMS},
        'median_secs': {a: arm_med(rows, a, 'secs') for a in ARMS},
        'ratios': {k: {'pooled': v, 'min': min(known[k], default=None), 'max': max(known[k], default=None)}
                   for k, v in pooled_ratios.items()},
        'machines': len(v2),
        'machines_mcp_faster_than_files': mcp_below_files('secs'),
        'machines_mcp_cheaper_than_files': mcp_below_files('cost'),
    }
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


PARTS = {'pilot': part_pilot, 'machines': part_machines, 'pooled': part_pooled}

if __name__ == '__main__':
    if len(sys.argv) < 3 or sys.argv[1] not in PARTS:
        sys.exit(__doc__)
    print(json.dumps(rounded(PARTS[sys.argv[1]](load(sys.argv[2:]))), indent=1))
