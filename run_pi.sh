#!/bin/zsh
# run_pi.sh <qid> <arm: mcp|files|hybrid|skill> <rep> <question-text>
# One cold, tool-isolated headless run through the pi agent. Writes out/<qid>_pi-<arm>_r<rep>.json
set -u
B="${0:A:h}"
QID="$1"; ARM="$2"; REP="$3"; QUESTION="$4"
NAME="${QID}_pi-${ARM}_r${REP}"
OUT="$B/out/${NAME}.json"
[[ -s "$OUT" ]] && { echo "skip $OUT (exists)"; exit 0; }
mkdir -p "$B/out/raw"

MODEL="${BENCH_MODEL:-gpt-6-luna}"
EFFORT="${BENCH_EFFORT:-low}"

# --no-extensions also drops the built-in MCP extension, so the MCP arms load it back explicitly.
case "$ARM" in
  mcp)    TOOLS='mcp__claudescope__*';                     ARMFLAGS=(-e builtin:mcp) ;;
  files)  TOOLS='read,bash,grep,find,ls';                  ARMFLAGS=(--no-mcp) ;;
  hybrid) TOOLS='read,bash,grep,find,ls,mcp__claudescope__*'; ARMFLAGS=(-e builtin:mcp) ;;
  skill)  TOOLS='bash'
          ARMFLAGS=(--no-mcp --skill "$B/runhome/.claude/skills/claudescope-history" -e "$B/pi_guard.ts") ;;
  *) echo "unknown arm $ARM" >&2; exit 2 ;;
esac

CMD=(pi -p --mode json --no-session --offline --approve
     --model "openai-codex/${MODEL}" --thinking "$EFFORT"
     --no-extensions --no-skills --no-context-files --no-prompt-templates --no-themes
     --tools "$TOOLS" "${ARMFLAGS[@]}"
     --append-system-prompt "$B/arms/${ARM}.md"
     -- "$QUESTION")

cd "$B/runhome"
python3 - "$B" "$NAME" "$ARM" "$MODEL" "$EFFORT" "${BENCH_MAX_TURNS:-40}" "${CMD[@]}" <<'EOF'
import json, os, re, select, signal, subprocess, sys, time

B, name, arm, model, effort, max_turns = sys.argv[1:7]
max_turns = int(max_turns)
cmd = sys.argv[7:]
out_path = f'{B}/out/{name}.json'
err_path = f'{B}/out/{name}.err'
raw_path = f'{B}/out/raw/{name}.jsonl'
sessions = os.path.expanduser('~/.pi/agent/sessions')
WALL = 600
BLOCK_PREFIX = 'blocked by skill_guard'
FILE_TOOLS = {'read', 'grep', 'find', 'ls'}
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

def as_command(tool, args):
    if tool == 'bash':
        return args.get('command', '')
    if tool in FILE_TOOLS:
        return f'{tool} {json.dumps(args, ensure_ascii=False)}'
    return None

version = subprocess.run(['pi', '--version'], capture_output=True, text=True).stdout.strip()
before = session_files()
t0 = time.monotonic()
err = open(err_path, 'w')
raw = open(raw_path, 'wb')
p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err,
                     start_new_session=True)
stop = {'why': None}

def kill(why):
    if stop['why']:
        return
    stop['why'] = why
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(p.pid, sig)
        except ProcessLookupError:
            return
        try:
            p.wait(timeout=5)
            return
        except subprocess.TimeoutExpired:
            pass

tools, assistants, calls, errors = [], [], {}, []
commands, blocked, mcp_calls = [], [], []
# pi announces a tool call before it looks the tool up or validates its arguments
NOT_RUN = re.compile(r'Tool \S+ not found|Validation failed for tool|Invalid arguments for tool|Operation aborted')

def handle(line):
    try:
        ev = json.loads(line)
    except ValueError:
        return
    t = ev.get('type')
    if t == 'message_end':
        m = ev.get('message') or {}
        if m.get('role') == 'system':
            gone = {x.get('name') for x in m.get('toolsRemoved') or []}
            tools[:] = [x for x in tools if x not in gone]
            tools.extend(x['name'] for x in m.get('toolsAdded') or [] if x.get('name') not in tools)
        elif m.get('role') == 'assistant':
            assistants.append(m)
            if m.get('errorMessage'):
                errors.append(m['errorMessage'])
            if len(assistants) >= max_turns and m.get('stopReason') == 'toolUse':
                kill('error_max_turns')
    elif t == 'auto_retry_end' and ev.get('finalError'):
        errors.append(ev['finalError'])
    elif t == 'tool_execution_start':
        calls[ev.get('toolCallId')] = ev
        tn, args = ev.get('toolName', ''), ev.get('args') or {}
        c = as_command(tn, args)
        if c is not None:
            commands.append(c)
        elif tn.startswith('mcp__'):
            mcp_calls.append(tn)
    elif t == 'tool_execution_end' and ev.get('isError'):
        text = ''.join(c.get('text', '') for c in (ev.get('result') or {}).get('content') or [])
        start = calls.get(ev.get('toolCallId')) or {}
        c = as_command(start.get('toolName', ''), start.get('args') or {})
        if text.startswith(BLOCK_PREFIX) or NOT_RUN.match(text):
            if c is not None:
                blocked.append(c)
            elif start.get('toolName', '').startswith('mcp__') and start['toolName'] in mcp_calls:
                mcp_calls.remove(start['toolName'])

# Read with select on the raw fd so the wall clock holds even when nothing is written, and stop
# reading once pi is killed: a descendant that keeps the pipe open must not hang the runner.
fd, buf = p.stdout.fileno(), b''
while not stop['why']:
    if time.monotonic() - t0 >= WALL:
        kill('error_timeout')
        break
    if not select.select([fd], [], [], 1)[0]:
        if p.poll() is not None:
            break
        continue
    chunk = os.read(fd, 65536)
    if not chunk:
        break
    raw.write(chunk)
    *lines, buf = (buf + chunk).split(b'\n')
    for line in lines:
        handle(line)
if not stop['why'] and buf:
    handle(buf)
p.stdout.close()
try:
    rc = p.wait(timeout=max(1, WALL - (time.monotonic() - t0)))
except subprocess.TimeoutExpired:
    kill('error_timeout')
    rc = p.wait()
duration_ms = int((time.monotonic() - t0) * 1000)
raw.close(); err.close()

leaked = session_files() - before
if leaked:
    with open(err_path, 'a') as f:
        f.write(f'run_pi: new session files appeared: {sorted(leaked)}\n')

last = assistants[-1] if assistants else {}
if stop['why']:
    subtype = stop['why']
elif rc == 0 and last.get('stopReason') == 'stop':
    subtype = 'success'
else:
    subtype = 'error_exit'
    msg = limit_failure(errors, open(err_path, errors='replace').read().splitlines())
    if msg:
        print(f'rate/auth limit {name}: {" ".join(msg.split())[:300]}', file=sys.stderr)
        sys.exit(75)

def usage(k):
    return sum((m.get('usage') or {}).get(k, 0) or 0 for m in assistants)

result = ''.join(c.get('text', '') for c in last.get('content') or [] if c.get('type') == 'text') \
    if subtype == 'success' else ''
json.dump({
    'result': result,
    'subtype': subtype,
    'duration_ms': duration_ms,
    'num_turns': len(assistants),
    'tool_calls': len(calls),
    'usage': {'input_tokens': usage('input') + usage('cacheRead') + usage('cacheWrite'),
              'cached_input_tokens': usage('cacheRead'),
              'output_tokens': usage('output'),
              'reasoning_tokens': usage('reasoning')},
    'total_cost_usd': round(sum(((m.get('usage') or {}).get('cost') or {}).get('total', 0) or 0
                                for m in assistants), 6),
    'commands': commands,
    'blocked_commands': blocked,
    'mcp_calls': mcp_calls,
    'tools_available': tools,
    'harness': 'pi', 'model': model, 'effort': effort,
    'agent_version': version, 'arm': arm,
}, open(out_path, 'w'), indent=1)
print(f'done {name} {subtype} rc={rc}')
EOF
