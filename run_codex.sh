#!/bin/zsh
# run_codex.sh <qid> <arm: mcp|files|hybrid|skill> <rep> <question-text>
# One cold, isolated, tool-restricted Codex CLI run. Writes out/<qid>_codex-<arm>_r<rep>.json,
# its .err, and the raw event stream to out/raw/. Exits 75 on rate/usage/auth errors (no .json).
set -u
B="${0:A:h}"
SKILL_FILE="$B/runhome/.claude/skills/claudescope-history/SKILL.md"

if [[ "${1:-}" == "--guard" ]]; then
  # PreToolUse hook of the skill arm: Codex passes the tool call as JSON on stdin.
  # Exit 2 blocks the call; any failure inside the guard must block too.
  GUARD_PY=$(cat <<'EOF'
import json, subprocess, sys
B, skill_file, log, cwd = sys.argv[1:5]
cmd, reason = '', None
try:
    ev = json.load(sys.stdin)
    tool = ev.get('tool_name') or ''
    cmd = (ev.get('tool_input') or {}).get('command') or ''
    if tool == 'Bash':
        r = subprocess.run([sys.executable, f'{B}/skill_guard.py', '--cwd', cwd, '--skill-file', skill_file,
                            cmd], capture_output=True, text=True, timeout=20)
        reason = (r.stderr.strip() or 'blocked') if r.returncode else None
    else:
        cmd = f'{tool}: {cmd}'
        reason = f'blocked: {tool} is not available in this arm'
except Exception as e:
    reason = f'blocked: guard error: {e!r}'
try:
    with open(log, 'a') as f:
        f.write(json.dumps({'command': cmd, 'blocked': bool(reason)}) + '\n')
except Exception as e:
    reason = reason or f'blocked: guard log error: {e!r}'
if reason:
    print(reason, file=sys.stderr)
    sys.exit(2)
EOF
)
  python3 -c "$GUARD_PY" "$B" "$SKILL_FILE" "$2" "$3"
  rc=$?
  (( rc == 0 )) && exit 0
  (( rc == 2 )) || echo "blocked: guard exited $rc" >&2
  exit 2
fi

QID="$1"; ARM="$2"; REP="$3"; QUESTION="$4"
LABEL="codex-${ARM}"
OUT="$B/out/${QID}_${LABEL}_r${REP}.json"
[[ -s "$OUT" ]] && { echo "skip $OUT (exists)"; exit 0; }
[[ "$ARM" == (mcp|files|hybrid|skill) ]] || { echo "unknown arm $ARM" >&2; exit 2; }
mkdir -p "$B/out/raw"

# Codex reads skills from .agents/skills under the run cwd, not .claude/skills, so the
# skill arm runs from its own dir whose only skill is a tracked link to the runhome skill.
SKILLHOME="$B/runhome-codex-skill"
if [[ "$ARM" == skill && ! -f "$SKILLHOME/.agents/skills/claudescope-history/SKILL.md" ]]; then
  echo "missing $SKILLHOME/.agents/skills/claudescope-history/SKILL.md: restore the tracked link with" \
       "git checkout -- runhome-codex-skill" >&2
  exit 2
fi

python3 - "$B" "$QID" "$ARM" "$REP" "$QUESTION" <<'EOF'
import glob, json, os, re, shlex, signal, subprocess, sys, tempfile, threading, time
B, qid, arm, rep, question = sys.argv[1:6]
label = f'codex-{arm}'
base = f'{qid}_{label}_r{rep}'
out, err, raw = f'{B}/out/{base}.json', f'{B}/out/{base}.err', f'{B}/out/raw/{base}.jsonl'
model = os.environ.get('BENCH_MODEL', 'gpt-6-luna')
effort = os.environ.get('BENCH_EFFORT', 'low')
max_turns = int(os.environ.get('BENCH_MAX_TURNS', '40'))
WALL = 600
codex_home = os.environ.get('CODEX_HOME') or os.path.expanduser('~/.codex')
version = subprocess.run(['codex', '--version'], capture_output=True, text=True).stdout.split()[-1:]
version = version[0] if version else ''

def toml(s):
    return json.dumps(s, ensure_ascii=False)

def user_skill_names():
    names = []
    for root in (os.path.expanduser('~/.agents/skills'), f'{codex_home}/skills'):
        # Codex 0.171 finds SKILL.md up to 6 dirs deep and skips hidden dirs (as glob does);
        # a fixed depth keeps symlink cycles finite.
        for depth in range(1, 7):
            for p in glob.glob(os.path.join(glob.escape(root), *['*'] * depth, 'SKILL.md')):
                try:
                    head = open(p, errors='replace').read(4096)
                except OSError:
                    continue
                m = re.search(r'^name:\s*["\']?([^"\'\n]+)', head, re.M)
                names.append(m.group(1).strip() if m else os.path.basename(os.path.dirname(p)))
    return sorted({n for n in names if n != 'claudescope-history'})

shell = arm in ('files', 'hybrid', 'skill')
mcp = arm in ('mcp', 'hybrid')
cwd = f'{B}/runhome-codex-skill' if arm == 'skill' else f'{B}/runhome'
# Codex puts its permissions block right after this text; untagged, the model copied it
# into the answer as if it were part of the required format.
arm_prompt = f'<benchmark_instructions>\n{open(f"{B}/arms/{arm}.md").read().strip()}\n</benchmark_instructions>'
args = ['codex', 'exec', '--json', '--ephemeral', '--skip-git-repo-check', '--color', 'never',
        '--ignore-user-config', '--ignore-rules', '-C', cwd, '-m', model,
        '-c', f'model_reasoning_effort={toml(effort)}',
        '-c', 'approval_policy="never"',
        '-c', 'web_search="disabled"',
        '-c', 'agents.enabled=false',
        '-c', 'skills.bundled.enabled=false',
        '-c', f'developer_instructions={toml(arm_prompt)}']
for f in ('multi_agent', 'goals', 'plugins', 'apps', 'memories', 'browser_use', 'in_app_browser',
          'computer_use', 'image_generation', 'tool_suggest', 'sleep_tool', 'view_image',
          'skill_search'):
    args += ['--disable', f]
if not shell:
    args += ['--disable', 'shell_tool', '--disable', 'unified_exec']
if mcp:
    args += ['-c', 'mcp_servers.claudescope.command="claudescope"',
             '-c', 'mcp_servers.claudescope.args=["mcp"]',
             '-c', 'mcp_servers.claudescope.default_tools_approval_mode="approve"']
guard_log = None
if arm == 'skill':
    # The claudescope CLI probes its daemon with kill(pid, 0), which every Codex sandbox
    # denies, so this arm runs unsandboxed and skill_guard.py gates each command up front.
    fd, guard_log = tempfile.mkstemp(prefix='codex-guard-', suffix='.jsonl')
    os.close(fd)
    hook = f"{shlex.quote(B + '/run_codex.sh')} --guard {shlex.quote(guard_log)} {shlex.quote(cwd)}"
    args += ['-s', 'danger-full-access', '--enable', 'hooks', '--dangerously-bypass-hook-trust',
             '-c', f'hooks.PreToolUse=[{{matcher="*",hooks=[{{type="command",command={toml(hook)},timeout=30}}]}}]',
             '-c', 'skills.config=[' + ','.join(f'{{name={toml(n)},enabled=false}}'
                                                for n in user_skill_names()) + ']']
else:
    args += ['-s', 'read-only', '--disable', 'hooks', '-c', 'skills.include_instructions=false']
args += ['--', question]

sessions = f'{codex_home}/sessions'
LIMIT = (r'usage.?limit|rate.?limit|too many requests|\b429\b|unauthori[sz]ed|\b401\b'
         r'|log ?in again|sign(?:ing)? in again|not logged in|refresh token|token (?:is )?expired'
         r'|auth(?:entication)? (?:failed|error|required)')
LIMIT_STDERR = re.compile(LIMIT, re.I)
LIMIT_EVENT = re.compile(LIMIT + r'|quota|credentials|oauth|authentication|\b403\b', re.I)

def session_files():
    found = set()
    for root, _, files in os.walk(sessions):
        found.update(os.path.join(root, f) for f in files)
    return found

def limit_failure(errors, stderr_lines):
    if errors:
        return errors[-1] if LIMIT_EVENT.search(errors[-1]) else None
    return next((l for l in reversed(stderr_lines) if LIMIT_STDERR.search(l)), None)

before = session_files()
env = dict(os.environ, RUST_LOG='warn,codex_otel.trace_safe=info')
t0 = time.time()
proc = subprocess.Popen(args, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, text=True, bufsize=1, start_new_session=True)
st = {'responses': 0, 'pending_tools': 0, 'sampled': None, 'killed': None,
      'trace_usage': [0, 0, 0, 0], 'events': [], 'tools': 0, 'execs': []}
lock = threading.Lock()

def kill(why):
    with lock:
        if st['killed']:
            return
        st['killed'] = why
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            return
        try:
            proc.wait(timeout=5)
            return
        except subprocess.TimeoutExpired:
            pass

def num(line, key):
    m = re.search(rf'\b{key}=(\d+(?:\.\d+)?)', line)
    return float(m.group(1)) if m else 0

def read_stderr():
    with open(err, 'w') as f:
        for line in proc.stderr:
            f.write(line)
            if 'codex_otel.trace_safe' not in line:
                continue
            ev = re.search(r'event\.name="([^"]+)"', line)
            ev = ev.group(1) if ev else ''
            # the websocket warm-up also completes a response; only sampling ones carry the effort
            if 'kind=response.completed' in line and 'model_reasoning_effort=' in line:
                st['responses'] += 1
                for i, k in enumerate(('input_token_count', 'cached_token_count',
                                       'output_token_count', 'reasoning_token_count')):
                    st['trace_usage'][i] += int(num(line, k))
                if st['pending_tools'] and st['responses'] >= max_turns:
                    threading.Thread(target=kill, args=('error_max_turns',), daemon=True).start()
                st['pending_tools'] = 0
            elif ev == 'codex.tool_call_received':
                st['pending_tools'] += 1
                # code mode: an `exec` cell counts as a tool call only when it ran no nested tool
                if 'tool_source="direct"' in line and 'tool_name="exec"' in line:
                    st['execs'].append(0)
                else:
                    st['tools'] += 1
                    if 'tool_source="direct"' not in line and st['execs']:
                        st['execs'][-1] += 1
                if st['responses'] >= max_turns:
                    threading.Thread(target=kill, args=('error_max_turns',), daemon=True).start()
            elif ev == 'codex.turn_profile':
                st['sampled'] = (st['sampled'] or 0) + int(num(line, 'sampling_request_count'))

def read_stdout():
    with open(raw, 'w') as f:
        for line in proc.stdout:
            f.write(line)
            try:
                st['events'].append(json.loads(line))
            except ValueError:
                pass

threads = [threading.Thread(target=read_stderr, daemon=True), threading.Thread(target=read_stdout, daemon=True)]
for t in threads:
    t.start()
try:
    proc.wait(timeout=WALL)
except subprocess.TimeoutExpired:
    kill('error_timeout')
proc.wait()
for t in threads:
    t.join(timeout=10)
duration_ms = int((time.time() - t0) * 1000)

items, order, result, errors, usage = {}, [], '', [], None
for e in st['events']:
    typ = e.get('type', '')
    if typ in ('item.started', 'item.updated', 'item.completed'):
        it = e.get('item') or {}
        if it.get('id') not in items:
            order.append(it.get('id'))
        items[it.get('id')] = it
        if typ == 'item.completed' and it.get('type') == 'agent_message':
            result = it.get('text') or ''
    elif typ == 'turn.completed':
        u = e.get('usage') or {}
        usage = [a + b for a, b in zip(usage or [0, 0, 0, 0],
                 (u.get('input_tokens', 0), u.get('cached_input_tokens', 0),
                  u.get('output_tokens', 0), u.get('reasoning_output_tokens', 0)))]
    elif typ == 'error':
        errors.append(e.get('message') or json.dumps(e))
    elif typ == 'turn.failed':
        errors.append((e.get('error') or {}).get('message') or json.dumps(e))

def unwrap(c):
    try:
        a = shlex.split(c)
    except ValueError:
        return c
    if len(a) == 3 and a[0].rsplit('/', 1)[-1] in ('zsh', 'bash', 'sh') and a[1] in ('-lc', '-c'):
        return a[2]
    return c

commands, mcp_calls = [], []
for i in order:
    it = items[i]
    t = it.get('type')
    if t == 'command_execution':
        commands.append(unwrap(it.get('command') or ''))
    elif t == 'mcp_tool_call':
        mcp_calls.append(f"mcp__{it.get('server')}__{it.get('tool')}")
blocked = []
if guard_log:
    for line in open(guard_log):
        g = json.loads(line)
        if g['blocked']:
            blocked.append(g['command'])
    os.remove(guard_log)
commands += blocked

leaked = session_files() - before
if leaked:
    with open(err, 'a') as f:
        f.write(f'run_codex: new session files appeared: {sorted(leaked)}\n')

if st['killed']:
    subtype = st['killed']
elif proc.returncode == 0 and usage is not None:
    subtype = 'success'
else:
    subtype = 'error_exit'
    msg = limit_failure(errors, [l for l in open(err, errors='replace') if 'codex_otel' not in l])
    if msg:
        print(f'rate/auth limit {base}: {" ".join(msg.split())[:300]}', file=sys.stderr)
        sys.exit(75)
if subtype != 'success':
    result = ''

usage = usage or st['trace_usage']
run = {'result': result, 'subtype': subtype, 'duration_ms': duration_ms,
       'num_turns': st['sampled'] if st['sampled'] is not None and not st['killed'] else st['responses'],
       'tool_calls': st['tools'] + st['execs'].count(0),
       'usage': {'input_tokens': usage[0], 'cached_input_tokens': usage[1],
                 'output_tokens': usage[2], 'reasoning_tokens': usage[3]},
       'total_cost_usd': 0.0,
       'commands': commands, 'blocked_commands': blocked, 'mcp_calls': mcp_calls,
       'tools_available': [],
       'harness': 'codex', 'model': model, 'effort': effort, 'agent_version': version, 'arm': arm}
json.dump(run, open(out, 'w'), indent=1)
print(f'done {base} rc={proc.returncode} {subtype}')
EOF
