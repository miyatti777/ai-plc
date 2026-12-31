# AI-PLC installer acceptance tests

The suite uses only Python 3's standard library and creates fixtures under `/private/tmp`.
It never installs into the caller's repository.

```bash
python3 tests/installers/run_acceptance.py --validate-matrix
python3 tests/installers/run_acceptance.py --batch 1
python3 tests/installers/run_acceptance.py --suite LCK --suite RACE
python3 tests/installers/run_acceptance.py --report tests/installers/results/latest.json
```

The machine-readable contract source is `case_matrix.json`. A full run requires:

- 13/13 mapped contract references and zero duplicate IDs;
- 183 cases, zero failures, errors, skips, or Not Tested cases;
- unchanged installer source hashes;
- zero temporary directories, worktrees, child processes, and transaction artifacts.

Fault-oriented tests import the filesystem helper directly or use an isolated distribution copy.
Production installer files are read-only during the run. A product failure remains a failing case;
the validation run must not patch the installer.

## `--with-jev` (experimental/jev)

`test_with_jev.py` covers the opt-in experimental package: plans and results without the flag are
compared against the installer at `e13c3fb` (override with `AI_PLC_JEV_BASELINE_REF`), plus install,
idempotent reinstall, upgrade, refusal for codex/cursor, and complete uninstall (including the
package's `.bak` files and empty directories).

```bash
python3 -m unittest tests/installers/test_with_jev.py -v
```

**Needs a full clone.** The comparison reads the baseline installer with `git show e13c3fb:...`, so it
needs the repository's git history. In a shallow clone (`git clone --depth 1`) or a release tarball the
comparison tests fail (on purpose, never skip) with a message that says so. Run
`git fetch --unshallow` first, or set `AI_PLC_JEV_BASELINE_REF` to a commit that is available (for
example the current `origin/main`, to compare the default behaviour against the released installer).
When checking a release, run the suite in a full clone and confirm 0 skipped.

It also covers an interrupted cleanup: a crash during the uninstall cleanup followed by a Codex
install (`install.sh codex` / `install-codex.sh`, which recovers the journal without resuming the
cleanup) and then an uninstall with cc; and a second crash while the cleanup is being resumed.

## Apps (`--without-apps`)

`test_apps.py` covers the viewers and tools that every install adds: each mode, sharing between
environments, `--without-apps` (leave out / take out), taking over copies made by hand (current and older
releases), copies with edits, links, and uninstall. `test_with_jev.py` compares the rest with the baseline by passing
`--without-apps`.

```bash
python3 tests/installers/test_apps.py -v
```

## Upgrades from older releases

`test_legacy_upgrade.py` installs each older release with that release's own installer and then
upgrades it with the current one. Tags are extracted with `git archive <tag> | tar -x` into a
temporary directory under `/private/tmp` (the repository's `.git` is only read) and removed on exit.
It covers every legacy group (G1-G6) for Claude Code and Cursor, dry-run / `--plan-only` with zero
changes, edited files (stop with one hint, or `--backup-modified`), ambiguity and the 50% threshold,
the superset rule, targets upgraded step by step with the old installers, a different release per
environment, `--with-jev`, ordinary updates from v1.7.0 / v1.7.1 / v1.8.0-exp.1 / v1.13.0 (for v1.13.0 also an edited rule and
Layers written for v1.13.0 read by the new scripts), a fault at the
manifest write (rollback, then a successful run), legacy uninstall, and a broken catalog index.

```bash
python3 -m unittest tests/installers/test_legacy_upgrade.py -v
```
