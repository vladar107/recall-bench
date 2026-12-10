import argparse
import json
import os
import shutil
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
    def package(self, harness, rows, model=None):
        a = argparse.Namespace(only=None, harness=harness, model=model, effort='low',
                               reps=1, arms='mcp', judge_model='j', window_days=21,
                               include_questions=False)
        version = lambda cmd, **_: subprocess.CompletedProcess(cmd, 0, f'{cmd[0]} 1.0', '')
        k = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, k)
        with mock.patch.object(bench, 'K', k), \
                mock.patch.object(bench, 'collect_rows', return_value=rows), \
                mock.patch.object(bench, 'load_bank', return_value=[{'id': 'Q01'}]), \
                mock.patch.object(bench, 'sh', side_effect=version):
            bench.stage_package(a)
        return f'{k}/submissions'

    def test_writes_one_submission_per_agent(self):
        rows = [{'qid': 'Q01', 'arm': f'{h}-mcp', 'rep': 1, 'score': 1.0, 'harness': h}
                for h in ('codex', 'pi')]
        out = f"{self.package('codex,pi', rows)}/gpt-6-luna"
        files = sorted(os.listdir(out))
        self.assertEqual([f.split('-')[0] for f in files], ['codex', 'pi'])
        for f in files:
            sub = json.load(open(f'{out}/{f}'))
            h = f.split('-')[0]
            self.assertEqual(sub['config']['harness'], h)
            self.assertEqual(sub['config']['agent_version'], f'{h} 1.0')
            self.assertEqual([r['arm'] for r in sub['runs']], [f'{h}-mcp'])

    def test_claude_on_another_model_goes_to_a_model_folder(self):
        rows = [{'qid': 'Q01', 'arm': 'mcp', 'rep': 1, 'score': 1.0}]
        default = self.package('claude', rows)
        self.assertTrue(all(f.endswith('.json') for f in os.listdir(default)))
        other = self.package('claude', rows, model='claude-opus-5-5')
        self.assertEqual(os.listdir(other), ['claude-opus-5-5'])
        sub = json.load(open(f"{other}/claude-opus-5-5/{os.listdir(f'{other}/claude-opus-5-5')[0]}"))
        self.assertEqual(sub['config']['model'], 'claude-opus-5-5')

if __name__ == '__main__':
    unittest.main()
