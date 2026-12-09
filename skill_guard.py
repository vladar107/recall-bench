#!/usr/bin/env python3
"""
skill_guard.py [--cwd DIR] [--skill-file PATH] "<shell command>" — the skill arm's
shell rule, shared by every agent.

Exit 0 if the command is a single read-only `claudescope <query>` invocation, or a
plain read of the skill file itself (`cat FILE`, `head [-n N] FILE`,
`sed -n 'N,Mp' FILE`); else exit 1 with the reason on stderr. Runners call it before
a command executes where the agent allows that, and the report applies the same check
to every logged command afterwards. Relative paths resolve against --cwd.
"""
import os, re, shlex, sys

FORBIDDEN = set(';|&$`()<>\n\\')
QUERIES = {'search', 'sessions', 'session', 'projects', 'analytics', 'digest',
           'resolve', 'status', 'help', 'version', '--help', '-h', '--version'}

def _is_skill_file(path, skill_file, cwd):
    p = os.path.join(cwd or os.getcwd(), os.path.expanduser(path))
    return os.path.realpath(p) == os.path.realpath(skill_file)

def _reads_skill_file(argv, skill_file, cwd):
    prog, rest = argv[0], argv[1:]
    if prog == 'cat':
        files = rest
    elif prog == 'head':
        files = rest[2:] if rest[:1] == ['-n'] and rest[1:2] and rest[1].isdigit() else rest
    elif prog == 'sed':
        ok = rest[:1] == ['-n'] and len(rest) > 1 and re.fullmatch(r'\d+(,\d+)?p', rest[1])
        files = rest[2:] if ok else []
    else:
        return False
    return bool(files) and all(not f.startswith('-') and _is_skill_file(f, skill_file, cwd)
                               for f in files)

def check(cmd, skill_file=None, cwd=None):
    bad = sorted(FORBIDDEN & set(cmd))
    if bad:
        return f'shell metacharacters not allowed: {"".join(bad)!r}'
    try:
        argv = shlex.split(cmd)
    except ValueError as e:
        return f'unparseable command: {e}'
    if not argv:
        return 'empty command'
    if argv[0] == 'claudescope':
        if len(argv) > 1 and argv[1] in QUERIES:
            return None
        return 'only read-only claudescope query subcommands are allowed'
    if skill_file and _reads_skill_file(argv, skill_file, cwd):
        return None
    return 'only `claudescope ...` queries (and reading the skill file) are allowed in this arm'

if __name__ == '__main__':
    args, opts = sys.argv[1:], {}
    while args[:1] and args[0] in ('--cwd', '--skill-file'):
        opts[args[0]], args = args[1], args[2:]
    reason = check(' '.join(args), opts.get('--skill-file'), opts.get('--cwd'))
    if reason:
        print(f'blocked: {reason}', file=sys.stderr)
        sys.exit(1)
