"""Native Chromium journeys against this project's owned synthetic localhost service."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import ExitStack
import unittest

from playwright.sync_api import sync_playwright, expect
from scripts.loopback_smoke import running

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = json.loads((ROOT / 'docs/data/fixture.json').read_text())


class BrowserJourneys(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        cls.addClassCleanup(cls.stack.close)
        tmp = Path(cls.stack.enter_context(TemporaryDirectory()))
        port = cls.stack.enter_context(running(tmp / 'fleet.sqlite', tmp / 'server.log'))
        cls.url = f'http://127.0.0.1:{port}/'
        automation = cls.stack.enter_context(sync_playwright())
        cls.browser = automation.chromium.launch()
        cls.stack.callback(cls.browser.close)

    def setUp(self):
        self.context = self.browser.new_context(viewport={'width': 1280, 'height': 900}, accept_downloads=True)
        self.addCleanup(self.context.close)
        self.page = self.context.new_page()
        self.page_errors = []
        self.page.on('pageerror', lambda error: self.page_errors.append(str(error)))

    def tearDown(self):
        self.assertEqual(self.page_errors, [])

    def go(self, local=False):
        self.page.goto(self.url + ('?mode=local' if local else ''))
        expect(self.page.locator('#view-title')).to_have_text('Candidate regression')
        expect(self.page.locator('#load-error')).to_be_hidden()
        if local:
            expect(self.page.locator('#local-status')).to_contain_text('Exact fixture verified')

    def download(self, selector, name):
        with self.page.expect_download() as captured:
            self.page.locator(selector).click()
        receipt = captured.value
        self.assertEqual(receipt.suggested_filename, name)
        return json.loads(Path(receipt.path()).read_text())

    def assert_width(self, width):
        observed = self.page.evaluate('''() => ({viewport: document.documentElement.clientWidth,
          document: document.documentElement.scrollWidth,
          body: document.body.scrollWidth,
          clipped: [...document.querySelectorAll('.table-wrap')].filter(e => e.offsetWidth && e.scrollWidth>e.clientWidth).length})''')
        self.assertEqual(observed['viewport'], width)
        self.assertLessEqual(max(observed['document'], observed['body']), width+1, observed)
        if width == 320:
            self.assertGreater(observed['clipped'], 0, 'tables should scroll inside their own evidence regions')

    def test_static_keyboard_replay_and_exact_export(self):
        self.go()
        self.page.keyboard.press('Tab')
        expect(self.page.locator('.skip-link')).to_be_focused()
        self.page.keyboard.press('Enter')
        expect(self.page.locator('#workspace')).to_be_focused()
        self.page.locator('.story-card').first.focus()
        self.page.keyboard.press('Enter')
        expect(self.page.locator('#replay-control')).to_be_focused()
        self.page.locator('#begin-replay').focus()
        self.page.keyboard.press('Enter')
        slider = self.page.locator('#replay-slider')
        expect(slider).to_be_visible()
        expect(self.page.locator('#decision')).to_have_attribute('data-state', 'hold')
        slider.focus()
        self.page.keyboard.press('End')
        for _ in range(6):
            self.page.keyboard.press('ArrowLeft')
        expect(slider).to_have_value('69')
        expect(self.page.locator('#decision')).to_have_attribute('data-state', 'review')
        self.page.locator('#trace-filter').select_option('delayed')
        expect(self.page.locator('#trace-table tbody tr')).to_have_count(15)
        payload = self.download('#download', 'edgefleet-synthetic-evidence.json')
        frame = FIXTURE['replay_frames'][25]
        self.assertEqual(payload['report'], frame['report'])
        self.assertEqual(payload['trace'], frame['trace'])

    def test_static_scan_label_transport_exact_evidence_downloads(self):
        self.go()
        expect(self.page.locator('#scan-table tbody button')).to_have_count(6)
        self.page.locator('#scan-filter').select_option('hold')
        expect(self.page.locator('#scan-table tbody button')).to_have_count(6)
        first = self.page.locator('#scan-table tbody button').first
        first.focus()
        self.page.keyboard.press('Enter')
        expect(first).to_be_focused()
        expect(first).to_have_attribute('aria-pressed', 'true')
        expect(self.page.locator('#scan-detail-title')).to_contain_text('Hold')
        self.assertEqual(self.download('#scan-download', 'edgefleet-synthetic-scan.json'), FIXTURE['stress_scan']['result'])
        self.page.locator('#label-cutoff').select_option('91')
        expect(self.page.locator('#label-summary')).to_contain_text('80.0%')
        expect(self.page.locator('#label-decision')).to_contain_text('Supported regression')
        self.assertEqual(self.download('#label-export', 'edgefleet-synthetic-label-study.json'), FIXTURE['label_study']['frames'][-1])
        self.page.locator('#transport-resumed').click()
        expect(self.page.locator('#transport-summary')).to_contain_text('590 unique rows')
        self.assertEqual(self.download('#transport-export', 'edgefleet-synthetic-transport-audit.json'), FIXTURE['transport']['resumed'])

    def test_static_and_local_layout_with_dense_tables(self):
        for local in (False, True):
            for width in (320, 390, 768, 1280):
                with self.subTest(local=local, width=width):
                    self.page.set_viewport_size({'width': width, 'height': 850})
                    self.go(local)
                    self.page.locator('#scan-filter').select_option('all')
                    self.page.locator('details summary').click()
                    self.page.locator('#label-filter').select_option('all')
                    self.page.locator('#label-cohort').select_option('all')
                    self.assert_width(width)
                    if width==320:
                        table = self.page.locator('[aria-label="Multiresolution windows"][role="region"]')
                        table.focus()
                        expect(table).to_be_focused()
                        self.page.keyboard.press('End')
                        self.assert_width(width)

    def test_edited_query_discards_older_real_response_and_exports_only_visible_result(self):
        self.go(True)
        form = self.page.locator('#live-form')
        form.locator('[name=start]').fill('30')
        form.locator('[name=end]').fill('45')
        form.locator('[name=asof]').fill('44')
        routes = []
        self.page.route('**/api/investigate?*', lambda route: routes.append(route))
        with self.page.expect_request('**/api/investigate?*'):
            form.get_by_role('button', name='Query local API').click()
        expect(self.page.locator('#download')).to_be_disabled()
        expect(self.page.locator('#report-request')).to_contain_text('Query in progress')
        form.locator('[name=asof]').fill('69')
        expect(self.page.locator('#report-request')).to_contain_text('Inputs changed')
        expect(self.page.locator('#download')).to_be_enabled()
        self.assertEqual(len(routes), 1)
        with self.page.expect_response('**/api/investigate?*'):
            routes[0].continue_()
        expect(self.page.locator('#report-request')).to_contain_text('Inputs changed')
        expect(self.page.locator('#view-title')).to_have_text('Candidate regression')
        old = self.download('#download', 'edgefleet-synthetic-evidence.json')
        self.assertEqual(old['report'], next(v['report'] for v in FIXTURE['views'] if v['id']=='degraded'))
        self.page.unroute('**/api/investigate?*')
        form.get_by_role('button', name='Query local API').click()
        expect(self.page.locator('#view-title')).to_have_text('Custom local window')
        expect(self.page.locator('#window')).to_contain_text('receipt tick 69')
        expect(self.page.locator('#report-request')).to_be_hidden()
        fresh = self.download('#download', 'edgefleet-synthetic-evidence.json')
        self.assertEqual(fresh['report'], FIXTURE['replay_frames'][25]['report'])
        self.assertEqual(fresh['trace'], FIXTURE['replay_frames'][25]['trace'])

    def test_scan_edit_discards_pending_and_failure_preserves_provenance(self):
        self.go(True)
        form = self.page.locator('#scan-form')
        submit = form.locator('button[type=submit]')
        routes = []
        self.page.route('**/api/scan?*', lambda route: routes.append(route))
        with self.page.expect_request('**/api/scan?*'):
            submit.click()
        expect(self.page.locator('#scan-download')).to_be_disabled()
        form.locator('[name=asof]').fill('271')
        expect(self.page.locator('#scan-request')).to_contain_text('Inputs changed')
        self.assertEqual(len(routes), 1)
        with self.page.expect_response('**/api/scan?*'):
            routes[0].continue_()
        expect(self.page.locator('#scan-request')).to_contain_text('Inputs changed')
        self.assertEqual(self.download('#scan-download', 'edgefleet-synthetic-scan.json'), FIXTURE['stress_scan']['result'])
        self.page.unroute('**/api/scan?*')
        form.locator('[name=end]').fill('241')
        submit.click()
        expect(self.page.locator('#scan-request')).to_contain_text('Scan failed')
        expect(self.page.locator('#scan-meta')).to_contain_text('separate synthetic stress scenario')
        expect(self.page.locator('#scan-download')).to_be_enabled()
        self.assertEqual(self.download('#scan-download', 'edgefleet-synthetic-scan.json'), FIXTURE['stress_scan']['result'])

    def test_label_query_failure_retains_exact_origin_and_retry(self):
        self.go(True)
        self.page.locator('#label-cutoff').select_option('91')
        routes = []
        self.page.route('**/api/label-study?*', lambda route: routes.append(route))
        with self.page.expect_request('**/api/label-study?*'):
            self.page.locator('#label-local-load').click()
        expect(self.page.locator('#label-export')).to_be_disabled()
        expect(self.page.locator('#label-origin')).to_contain_text('Precomputed synthetic replay · receipt cutoff 91')
        self.assertEqual(len(routes), 1)
        routes[0].fulfill(status=503, body='temporarily unavailable')
        expect(self.page.locator('#label-request')).to_contain_text('Local study unavailable')
        expect(self.page.locator('#label-origin')).to_contain_text('Precomputed synthetic replay · receipt cutoff 91')
        self.assertEqual(self.download('#label-export', 'edgefleet-synthetic-label-study.json'), FIXTURE['label_study']['frames'][-1])
        self.page.unroute('**/api/label-study?*')
        self.page.locator('#label-local-load').click()
        expect(self.page.locator('#label-origin')).to_contain_text('Local persisted synthetic study · receipt cutoff 91')
        expect(self.page.locator('#label-request')).to_be_hidden()
        self.assertEqual(self.download('#label-export', 'edgefleet-synthetic-label-study.json'), FIXTURE['label_study']['frames'][-1])
