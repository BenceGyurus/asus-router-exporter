import unittest

from scripts.next_version import next_release


class ReleaseTests(unittest.TestCase):
    def test_initial_release_and_idempotence(self):
        self.assertEqual(next_release([], [], 'initial'), ('v0.1.0', True))
        self.assertEqual(next_release(['v1.2.3'], ['v1.2.3'], 'fix: retry'), ('v1.2.3', False))

    def test_version_bumps(self):
        tags = ['v1.2.3', 'v1.2.0', 'v9.0.0-rc.1']
        self.assertEqual(next_release(tags, [], 'fix: retry'), ('v1.2.4', True))
        self.assertEqual(next_release(tags, [], 'feat(router): add data'), ('v1.3.0', True))
        self.assertEqual(next_release(tags, [], 'feat!: change config'), ('v2.0.0', True))
        self.assertEqual(next_release(tags, [], 'fix: refactor\n\nBREAKING CHANGE: new settings'), ('v2.0.0', True))
        self.assertEqual(next_release(tags, [], 'docs: improve'), ('v1.2.4', True))


if __name__ == '__main__':
    unittest.main()
