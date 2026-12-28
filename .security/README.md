# Preventing committed secrets and runtime data

Install the local commit hook in every new clone (Python 3.10+ and Git):

```sh
python .security/guard.py install-hook
```

The first run downloads Gitleaks 8.30.1 and verifies its SHA-256 against the checksums pinned in the guard. Only the verified binary is extracted, into Git's local metadata directory. Existing custom hooks are preserved: if installation reports one, add `python .security/guard.py staged` to that hook. The checked-in Husky hook, where present, already calls this guard.

The hook scans staged blobs, so an unstaged edit cannot hide an indexed secret. CI checks the tracked snapshot, every changed blob in the push/PR range (including files deleted in a later commit), and reachable Git history for secrets. All scanner output is redacted. GitHub's native push protection provides an additional check for supported credential formats before accepting pushes. No scanner can identify every arbitrary password or disguised/encoded file; do not bypass these checks for real credentials.

Runtime `.env` files, secret configuration files, database files/sidecars, dumps, backups and private-key containers must stay outside Git. SQLite and PostgreSQL dump signatures are rejected even if the file is renamed. SQL migrations and `.env.example`/`.env.*.example`, sample and template files remain usable; examples must contain placeholders, not credentials. Keep database files and backups outside the source checkout when possible.

Run the same checks manually:

```sh
python .security/guard.py staged
python .security/guard.py check
```

`.security/legacy.gitleaksignore` records only exact fingerprints of pre-existing scanner findings from the security audit, including historical test/demo data and false positives. It contains no credential values. It is not a path-wide or rule-wide exception: new occurrences still fail. Do not regenerate it automatically or add entries to hide a real leak. Review any exception with the repository owner. `.security/history-base` records the audited history boundary for newly created branches; CI normally uses the event's actual base commit.

If a secret is exposed, revoke/rotate it first, reset affected passwords, and review provider activity. Removing a file from the latest commit does not remove it from history. Coordinate history rewrites and affected clones with the owner; do not merge old history back after a cleanup. Never paste secrets into issues, logs or scanner exceptions.
