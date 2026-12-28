#!/usr/bin/env python3
"""Reject runtime data and scan secrets without executing application code."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shlex
import subprocess
import sys
import tarfile
import urllib.request
import zipfile

VERSION = '8.30.1'
# Filled from the official release checksum manifest during installation of this policy.
CHECKSUMS = {'gitleaks_8.30.1_darwin_arm64.tar.gz': 'b40ab0ae55c505963e365f271a8d3846efbc170aa17f2607f13df610a9aeb6a5', 'gitleaks_8.30.1_darwin_x64.tar.gz': 'dfe101a4db2255fc85120ac7f3d25e4342c3c20cf749f2c20a18081af1952709', 'gitleaks_8.30.1_linux_arm64.tar.gz': 'e4a487ee7ccd7d3a7f7ec08657610aa3606637dab924210b3aee62570fb4b080', 'gitleaks_8.30.1_linux_x64.tar.gz': '551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb', 'gitleaks_8.30.1_windows_arm64.zip': 'b95f5e4f5c425cedca7ee203d9afd29597e692c4924a12ed42f970537c72cc0f', 'gitleaks_8.30.1_windows_x64.zip': 'd29144deff3a68aa93ced33dddf84b7fdc26070add4aa0f4513094c8332afc4e'}


def git(*args):
    return subprocess.check_output(['git', *args])


def forbidden_path(path):
    p = PurePosixPath(path.lower())
    name = p.name
    if name == '.env' or name.startswith('.env.'):
        return not name.endswith(('.example', '.sample', '.template'))
    if name in {'id_rsa', 'id_ed25519', 'id_ecdsa', 'credentials.json', 'service-account.json'}:
        return True
    if name in {'secrets.toml', 'secrets.yaml', 'secrets.yml', 'secrets.json'}:
        return True
    return bool(re.search(r'\.(?:db|sqlite|sqlite3)(?:-(?:wal|shm|journal))?$|\.(?:dump|backup|bak|kdbx|p12|pfx|pem|key)$', name))


def sensitive_blob(data):
    if data.startswith((b'SQLite format 3\x00', b'PGDMP')):
        return 'database signature'
    if re.search(rb'(?m)^-- (?:PostgreSQL database dump|MySQL dump)', data[:4096]):
        return 'SQL database dump'
    return None


def index_entries(staged):
    changed = set(git('diff', '--cached', '--name-only', '--diff-filter=ACMR', '-z').split(b'\x00')) if staged else None
    for row in git('ls-files', '--stage', '-z').split(b'\x00'):
        if not row:
            continue
        meta, path = row.split(b'\t', 1)
        mode, oid, stage = meta.split()
        if stage == b'0' and (changed is None or path in changed):
            yield oid.decode(), path.decode('utf-8', errors='surrogateescape')


def history_entries(revision_range):
    for commit in git('rev-list', revision_range).decode().splitlines():
        rows = git('diff-tree', '-m', '-r', '--raw', '-z', '--no-abbrev', '--no-renames', '--root', '--no-commit-id', '--diff-filter=ACMR', commit).split(b'\x00')
        for i in range(0, len(rows) - 1, 2):
            if rows[i]:
                yield rows[i].split()[3].decode(), rows[i + 1].decode('utf-8', errors='surrogateescape')


def check_files(staged=False, revision_range=None):
    entries = set(index_entries(staged))
    if revision_range:
        entries.update(history_entries(revision_range))
    process = subprocess.Popen(['git', 'cat-file', '--batch'], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    rejected = set()
    try:
        for oid, path in sorted(entries):
            if forbidden_path(path):
                rejected.add((path, 'sensitive filename'))
            process.stdin.write((oid + '\n').encode())
            process.stdin.flush()
            header = process.stdout.readline().split()
            if len(header) != 3 or header[1] != b'blob':
                raise RuntimeError('Cannot inspect an indexed file; refusing to skip it')
            data = process.stdout.read(int(header[2]))
            process.stdout.read(1)
            reason = sensitive_blob(data)
            if reason:
                rejected.add((path, reason))
    finally:
        process.stdin.close()
        process.wait()
    for path, reason in sorted(rejected):
        # JSON quoting prevents control characters in filenames from changing log output.
        print('BLOCKED:', json.dumps(path), '(' + reason + ')', file=sys.stderr)
    if rejected:
        print('Remove runtime data from the index; use an example template or schema migration instead.', file=sys.stderr)
        return False
    print('Sensitive file policy passed (' + str(len(entries)) + ' indexed/history entries).')
    return True


def scanner():
    system = {'Windows': 'windows', 'Linux': 'linux', 'Darwin': 'darwin'}.get(platform.system())
    machine = platform.machine().lower()
    arch = 'x64' if machine in {'amd64', 'x86_64'} else 'arm64' if machine in {'aarch64', 'arm64'} else None
    if not system or not arch:
        raise RuntimeError('Unsupported platform; install Gitleaks ' + VERSION + ' and extend the pinned checksum list.')
    ext = 'zip' if system == 'windows' else 'tar.gz'
    asset = 'gitleaks_' + VERSION + '_' + system + '_' + arch + '.' + ext
    executable = 'gitleaks.exe' if system == 'windows' else 'gitleaks'
    tool_dir = Path(git('rev-parse', '--git-path', 'security-tools').decode().strip())
    tool_dir.mkdir(parents=True, exist_ok=True)
    archive = tool_dir / asset
    if not archive.exists() or hashlib.sha256(archive.read_bytes()).hexdigest() != CHECKSUMS[asset]:
        url = 'https://github.com/gitleaks/gitleaks/releases/download/v' + VERSION + '/' + asset
        data = urllib.request.urlopen(url, timeout=60).read()
        if hashlib.sha256(data).hexdigest() != CHECKSUMS[asset]:
            raise RuntimeError('Gitleaks checksum mismatch; refusing to execute the download')
        archive.write_bytes(data)
    data = archive.read_bytes()
    if ext == 'zip':
        with zipfile.ZipFile(io.BytesIO(data)) as bundle:
            binary = bundle.read(executable)
    else:
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as bundle:
            binary = bundle.extractfile(executable).read()
    target = tool_dir / executable
    # Re-extract verified archive bytes, rather than trusting a previously cached executable.
    target.write_bytes(binary)
    target.chmod(0o755)
    return str(target.resolve())


def check_secrets(staged):
    args = [scanner(), 'git', '.', '--config', '.security/gitleaks.toml', '--gitleaks-ignore-path', '.security/legacy.gitleaksignore', '--ignore-gitleaks-allow', '--redact=100', '--no-banner', '--max-decode-depth=3', '--max-archive-depth=2']
    args += ['--staged'] if staged else ['--log-opts=--all --full-history -m']
    return subprocess.run(args).returncode == 0


def install_hook():
    hook = Path(git('rev-parse', '--git-path', 'hooks/pre-commit').decode().strip())
    marker = '# repository-sensitive-data-guard'
    if hook.exists() and marker not in hook.read_text(encoding='utf-8', errors='replace'):
        raise RuntimeError('An existing pre-commit hook is installed. Add `python .security/guard.py staged` to it; it was not overwritten.')
    configured = subprocess.run(['git', 'config', '--get', 'core.hooksPath'], capture_output=True, text=True)
    if configured.returncode == 0:
        raise RuntimeError('core.hooksPath is configured. Add `python .security/guard.py staged` to that hook; existing hooks were preserved.')
    hook.parent.mkdir(parents=True, exist_ok=True)
    python = shlex.quote(Path(sys.executable).as_posix())
    hook.write_text('#!/bin/sh\n' + marker + '\ncd "$(git rev-parse --show-toplevel)" || exit 1\nexec ' + python + ' .security/guard.py staged\n', encoding='utf-8', newline='\n')
    hook.chmod(0o755)
    scanner()
    print('Installed the local commit hook and verified Gitleaks ' + VERSION + '.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['staged', 'check', 'files', 'install-hook'])
    parser.add_argument('--range', dest='revision_range', help='Additionally reject sensitive files in every added/modified blob in this commit range')
    args = parser.parse_args()
    os.chdir(git('rev-parse', '--show-toplevel').decode().strip())
    if args.command == 'install-hook':
        install_hook()
        return 0
    staged = args.command == 'staged'
    files_ok = check_files(staged, args.revision_range)
    secrets_ok = True if args.command == 'files' else check_secrets(staged)
    return 0 if files_ok and secrets_ok else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        print('Security check failed:', error, file=sys.stderr)
        sys.exit(1)
