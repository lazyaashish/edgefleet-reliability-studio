"""Run the exact local/CI verification entry point (no downloads or network)."""
import argparse
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]

def run(*args):
    print("+"," ".join(args),flush=True)
    subprocess.run(args,cwd=ROOT,check=True)

def versions():
    if sys.version_info[:2]!=(3,12):
        raise SystemExit("Expected Python 3.12; see README")
    node=subprocess.check_output(["node","--version"],text=True).strip()
    if not node.startswith("v24."):
        raise SystemExit("Expected Node.js 24; see README")
    print(f"Python {sys.version.split()[0]}; Node {node}",flush=True)
    lines=(ROOT/"requirements-linux-py312.txt").read_text().splitlines()
    checked=0
    for line in lines:
        if not line or line.startswith("#"):continue
        name,want=line.split("==")
        try:actual=version(name)
        except PackageNotFoundError:raise SystemExit(f"Missing dependency: {name}") from None
        if actual!=want:raise SystemExit(f"Version mismatch for {name}: expected {want}, got {actual}")
        checked+=1
    print(f"{checked} pinned dependency versions verified.",flush=True)

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--skip-version-check",action="store_true",help="Test another environment; not the reference release gate.")
    args=ap.parse_args()
    if not args.skip_version_check:versions()
    py=sys.executable
    run(py,"-m","unittest","discover","-s","tests","-q")
    run("node","--test","tests/js/dashboard.test.mjs","tests/js/evidence.test.mjs")
    run(py,"-m","edgefleet.demo","--check")
    run("node","--check","docs/app.js")
    run("node","--check","docs/evidence.mjs")
    print("Reference verification passed." if not args.skip_version_check else "Tests passed; version gate skipped.",flush=True)

if __name__=="__main__":main()
