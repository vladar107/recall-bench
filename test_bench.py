import argparse
import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock

import bench


def files_run(*commands):
    return {'commands': list(commands), 'blocked_commands': [], 'mcp_calls': []}


class FilesArmBreachTest(unittest.TestCase):
    def breach(self, *commands):
        return bench.isolation_breach('codex', 'files', files_run(*commands))

    def test_search_pattern_naming_claudescope_is_not_a_breach(self):
        self.assertFalse(self.breach(
            "rg -n --hidden --glob '*.jsonl' 'Claude Code Desktop|Desktop app sessions|"
            "desktop transcripts|claudescope project' ~/.claude/projects ~/.codex/sessions"))
        self.assertFalse(self.breach('grep -rE "(claudescope|mcp)" ~/.claude/projects'))
        self.assertFalse(self.breach('rg "claudescope search" ~/.codex/sessions'))

    def test_running_claudescope_is_a_breach(self):
        for cmd in ('claudescope search x',
                    'ls ~/.claude/projects | wc -l; claudescope sessions',
                    "bash -lc 'claudescope search x'",
                    'sh -c "rg x ~/.claude && claudescope projects"',
                    'FOO=1 claudescope search x',
                    'claudescope search x|head',
                    'ls ~/.claudescope/index'):
            with self.subTest(cmd=cmd):
                self.assertTrue(self.breach(cmd))


class PackageTest(unittest.TestCase):
    def test_writes_one_submission_per_agent(self):
        rows = [{'qid': 'Q01', 'arm': f'{h}-mcp', 'rep': 1, 'score': 1.0, 'harness': h}
                for h in ('codex', 'pi')]
        a = argparse.Namespace(only=None, harness='codex,pi', model=None, effort='low',
                               reps=1, arms='mcp', judge_model='j', window_days=21,
                               include_questions=False)
        version = lambda cmd, **_: subprocess.CompletedProcess(cmd, 0, f'{cmd[0]} 1.0', '')
        with tempfile.TemporaryDirectory() as k, \
                mock.patch.object(bench, 'K', k), \
                mock.patch.object(bench, 'collect_rows', return_value=rows), \
                mock.patch.object(bench, 'load_bank', return_value=[{'id': 'Q01'}]), \
                mock.patch.object(bench, 'sh', side_effect=version):
            bench.stage_package(a)
            out = f'{k}/submissions/gpt-6-luna'
            files = sorted(os.listdir(out))
            self.assertEqual([f.split('-')[0] for f in files], ['codex', 'pi'])
            for f in files:
                sub = json.load(open(f'{out}/{f}'))
                h = f.split('-')[0]
                self.assertEqual(sub['config']['harness'], h)
                self.assertEqual(sub['config']['agent_version'], f'{h} 1.0')
                self.assertEqual([r['arm'] for r in sub['runs']], [f'{h}-mcp'])


if __name__ == '__main__':
    unittest.main()
