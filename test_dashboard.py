import json
from pathlib import Path
import re
import unittest


class DashboardTests(unittest.TestCase):
    def test_dashboard_queries_reference_exported_metrics(self):
        root = Path(__file__).parent
        dashboard = json.loads((root / 'dashboards/asus-router.json').read_text())
        source = (root / 'asus_exporter.py').read_text()
        exported = set(re.findall(r'metric\("(asus_router_[a-z_]+)"', source))
        queried = set()
        for panel in dashboard['panels']:
            self.assertEqual(panel['datasource']['uid'], '${DS_PROMETHEUS}')
            for target in panel['targets']:
                queried.update(re.findall(r'\basus_router_[a-z_]+\b', target['expr']))
                self.assertIn('job=~"$job"', target['expr'])
                self.assertIn('instance=~"$instance"', target['expr'])
        self.assertTrue(queried)
        self.assertEqual(queried - exported, set())
        self.assertEqual(exported - queried, set())
        self.assertEqual({v['name'] for v in dashboard['templating']['list']}, {'job', 'instance'})


if __name__ == '__main__':
    unittest.main()
