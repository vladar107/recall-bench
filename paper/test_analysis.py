import itertools, random, unittest

import analysis

TIES = [-0.5, 0.5, 1/3, -2/3, -1/6, 0.5, 1/6, 2/3, 0.5, -5/6]


def exact_p(diffs):
    obs = abs(sum(diffs) / len(diffs))
    signs = itertools.product((1, -1), repeat=len(diffs))
    hits = sum(abs(sum(s * d for s, d in zip(sg, diffs)) / len(diffs)) >= obs - 1e-12 for sg in signs)
    return hits / 2 ** len(diffs)


class PairedPermTest(unittest.TestCase):
    def test_counts_tied_permutations(self):
        p = analysis.paired_perm(random.Random(1), TIES, n=20000)['p']
        self.assertAlmostEqual(p, exact_p(TIES), delta=0.01)


if __name__ == '__main__':
    unittest.main()
