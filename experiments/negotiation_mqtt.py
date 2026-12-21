"""Repeat the repository's isolated MQTT smoke test with a fresh broker per trial."""
import argparse
import csv
from pathlib import Path
import re
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--runs', type=int, default=10)
    parser.add_argument('--out', type=Path, default=Path(__file__).parent/'results/negotiation/mqtt.csv')
    args = parser.parse_args()
    args.out.parent.mkdir(exist_ok=True, parents=True)
    with args.out.open('w', newline='') as fp:
        writer = csv.writer(fp)
        writer.writerow(['trial', 'status', 'brightness', 'collect_to_submit_ms'])
        for i in range(1, args.runs+1):
            run = subprocess.run([sys.executable, str(Path(__file__).with_name('e2e_negotiation.py'))],
                                 text=True, capture_output=True)
            match = re.search(r'PASS 三方协商与执行 (\d+) (\d+) ms', run.stdout)
            if run.returncode or not match:
                writer.writerow([i, 'failed', '', ''])
                print(i, run.stderr[-600:], flush=True)
            else:
                writer.writerow([i, 'passed', *match.groups()])
                print(i, match.groups(), flush=True)
            fp.flush()


if __name__ == '__main__':
    main()
