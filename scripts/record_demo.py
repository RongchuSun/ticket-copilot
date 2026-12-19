"""Record actual process stdout with timestamps in asciicast v2 format."""
import json
import subprocess
import sys
import time

from src.settings import ROOT


def main():
    path = ROOT / 'docs/demo.cast'
    start = time.perf_counter()
    with path.open('w') as f:
        f.write(json.dumps({'version': 2, 'width': 120, 'height': 34, 'timestamp': int(time.time()),
                            'title': 'Ticket Copilot actual terminal demo (synthetic data)'}) + '\n')
        proc = subprocess.Popen([sys.executable, '-u', '-m', 'scripts.demo'], cwd=ROOT,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        for line in proc.stdout:
            f.write(json.dumps([round(time.perf_counter() - start, 6), 'o', line.replace('\n', '\r\n')], ensure_ascii=False) + '\n')
            f.flush()
        code = proc.wait()
    print(f'Recorded actual terminal output: {path.name}; exit={code}')
    if code:
        raise SystemExit(code)


if __name__ == '__main__':
    main()
