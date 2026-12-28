#!/usr/bin/env python3
"""Check each new blob, including after a branch rebase or an approved history cleanup."""
import json
import os
from pathlib import Path
import subprocess
import sys

event = json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text())
base = event.get('pull_request', {}).get('base', {}).get('sha') or event.get('before')
exists = bool(base) and set(base) != {'0'} and subprocess.run(
    ['git', 'cat-file', '-e', base + '^{commit}'],
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
).returncode == 0
if not exists:
    # A force-push/rebase can remove the event's former commit from fetched refs.
    # Fall back to the audited boundary, never to an empty or skipped scan.
    base = Path('.security/history-base').read_text().strip()
    print('Using the audited history boundary; the event base is unavailable.')
subprocess.run(['git', 'cat-file', '-e', base + '^{commit}'], check=True)
sys.exit(subprocess.run([sys.executable, '.security/guard.py', 'check', '--range', base + '..HEAD']).returncode)
