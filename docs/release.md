# Reproducible verification and reviewed release payload

The reference environment is Linux, Python 3.12 and Node 24. Install the
16 exact package versions from `requirements-linux-py312.txt` into a fresh
virtual environment and run `python -m pip check` and
`python scripts/check.py`. Other platforms can install the three direct
dependencies in `requirements.txt`, but that is not the tested transitive
version set. No package updates or network calls occur inside the test
suite. The version snapshot is **not** a hash-verified distribution lock.
Success in the local development environment does not establish that all
future package downloads or platform combinations will work.

## Public payload

`release-files.txt` is the exact reviewed allowlist; source changes that add
files must update it deliberately after inspection. The staging command
copies only the listed text files, rejects symbolic links, path traversal,
private checkpoints, databases and oversized/non-text files, and reports
file-by-file SHA-256 hashes and an aggregate digest. It never uploads.

```sh
# From source root; choose a NEW directory outside the repository.
python scripts/release.py --stage ../edgefleet-release-staging
cd ../edgefleet-release-staging
python scripts/release.py --strict
PYTHONDONTWRITEBYTECODE=1 python scripts/check.py
# If local loopback sockets are supported, verify the actual CLI entry point.
PYTHONDONTWRITEBYTECODE=1 python scripts/loopback_smoke.py
```

Check that the two payload digests match, inspect the entire staged content
and publish only the reviewed source tree. A changed hash means it must be
reviewed again. The path guard is not a general-purpose secret scanner or a
security guarantee. Do not put personal data, credentials, runtime databases
or private notes anywhere in the allowlist. The generated fixture contains
fictional observations only.

The [CI workflow](../.github/workflows/verify.yml) checks the exact checkout
file inventory before testing, installs the Linux reference versions, and
runs the same test entry point with read-only permissions and no deployment
credentials. Its checkout, Python and Node setup actions are pinned to
verified official release commits. It does not deploy or install optional
services. The separate native Chromium job installs pinned Playwright and exercises the
actual static and local UI against a disposable loopback-only synthetic
service. It checks keyboard navigation, four viewport widths, real download
payloads, and delayed/failed API responses without contacting external data
sources. It is not an accessibility certification or a mobile-device test.
Run the same optional browser checks locally after installing Playwright:

```sh
python -m pip install playwright==1.62.0
python -m playwright install chromium
PYTHONDONTWRITEBYTECODE=1 python -m unittest scripts.browser_journeys -v
```

Hosted CI and public deployment must still be verified separately; a passing
DOM adapter is not a successful browser test.

## Release checklist

- No real sensor data, personal records, actual model execution or device
  commands; the dashboard and documentation state the fictional scope.
- Run deterministic fixture and independent oracle tests, including reordered
  delivery, malformed inputs, ambiguity, receipt-time censorship and
  threshold boundaries. Keep benchmark timing measurements separate from
  generated inference latencies.
- Recreate a staged tree, verify hashes and inspect every included file.
- Verify the actual repository owner, uploaded source and public deployment.
- Open the published static dashboard, exercise preset selection, trace
  filters and replay, scan drilldown, audit switches and export. Check keyboard
  focus and small-screen layout in a real browser. Never claim visual or
  accessibility validation from mocked DOM tests.
- Record real CI and deployment outcomes; preserve honest limitations.
