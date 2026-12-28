#!/usr/bin/env python3
"""Use the actual GitHub event range so transient committed files are checked too."""
import json
import os
from pathlib import Path
import subprocess
import sys

event = json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text())
base = event.get('pull_request', {}).get('base', {}).get('sha') or event.get('before')
if not base or set(base) == {'0'}:
    base = Path('.security/history-base').read_text().strip()
subprocess.run(['git', 'cat-file', '-e', base + '^{commit}'], check=True)
sys.exit(subprocess.run([sys.executable, '.security/guard.py', 'check', '--range', base + '..HEAD']).returncode)
