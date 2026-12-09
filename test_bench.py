import unittest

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


if __name__ == '__main__':
    unittest.main()
