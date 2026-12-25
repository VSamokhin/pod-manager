# Contributing

## Branches and pull requests

- `feature/<description>`: new features and enhancements
- `bugfix/<description>`: bug fixes
- `chore/<description>`: maintenance (CI/CD, dependencies, documentation)

`main` only changes through pull requests. The local `no-commit-to-branch` hook refuses commits on `main`.

## Versions and releases

Versions follow [SemVer](https://semver.org) and come from the labels of merged pull requests ([Release Drafter](https://github.com/release-drafter/release-drafter)):

| Label | Set by | Next version |
|---|---|---|
| `minor` | automatically for `feature/*` branches | 0.**X**.0 |
| `patch` | automatically for `bugfix/*`, `chore/*` and Dependabot branches | 0.0.**X** |
| `major` | by hand, only for serious, incompatible changes the maintainer agreed to | **X**.0.0 |
| `skip-changelog` | by hand | left out of the release notes |

Every PR needs exactly one of these labels (checked in CI). Every push to `main` updates a **draft** release with the computed version and notes. The maintainer publishes the draft when ready; publishing creates the `vX.Y.Z` tag and the `ghcr.io/vsamokhin/pod-manager:X.Y.Z` and `:latest` images.

## Database changes

Production holds real data and updates itself after every merge, so each change to the models in `app/db.py` needs a migration that upgrades existing databases. `tests/test_migrations.py` fails without one.

```bash
alembic upgrade head                             # bring your local database (POD_DATA_DIR) up to date
alembic revision --autogenerate -m "drop season" # write the migration, then read and correct it
pytest tests/test_migrations.py
```

- **Prefer additions.** A new table or a nullable column is safe. A new `NOT NULL` column needs a `server_default`, or a step that fills it in for existing rows.
- **Move data before removing anything.** Autogenerate sees a rename as a drop and an add, which loses the data: write `alter_column(new_column_name=...)` or copy the values yourself. Drop a column only in a release after the one that stopped using it.
- **Write migrations against tables, not models.** Use `op.execute` or `sa.table`; the models will have changed by the time an old database runs the migration.
- **Never edit a migration that is on `main`.** Databases that already ran it won't run it again; add a new one.
- **Replacing a table** (`op.batch_alter_table`) keeps the rows in other tables that refer to it, but can lose `CHECK` constraints, `COLLATE` and `AUTOINCREMENT` unless you repeat them. The tests catch this. To drop a constraint, pass `naming_convention=NAMING_CONVENTION` from `app/db.py`, as older databases have no names for them.
- **No downgrades.** Going back means restoring the backup made before the upgrade (see the README).
- **Two branches with a migration each** give two heads, and a test fails: in the one merged second, set `down_revision` to the other's revision. The preview instance also refuses to start after switching from one such branch to another; restore its backup, as the README describes.

When a migration changes existing data, add a test with rows it affects.

## Local checks

```bash
python3.15 -m venv .venv && . .venv/bin/activate   # the Python version the image uses
pip install -r requirements-dev.txt   # also provides mypy for the pre-commit hook
pre-commit install            # pre-commit and pre-push hooks
pre-commit run --all-files    # everything once
```

On commit: ruff (lint and format), mypy, bandit, codespell, gitleaks, hadolint, actionlint, workflow and Dependabot schema checks, file hygiene. On push: the test suite with the coverage gate, and pip-audit when requirements change.

## CI gates (GitHub Actions)

| Workflow | Gate |
|---|---|
| CI › Lint & static checks | all pre-commit hooks |
| CI › Tests, coverage & licence gate | pytest, branch coverage ≥ 90 % (`pyproject.toml`), no copyleft runtime dependencies |
| CI › Dependency vulnerabilities | pip-audit, no known vulnerabilities (exceptions are listed with a reason in `ci.yml`) |
| CI › Security scan | bandit, nothing of medium severity or above; results in code scanning |
| CI › Docker build & image scan | image builds and starts, Trivy finds no fixable critical/high issues, Dockerfile/compose config scan |
| CodeQL | Python, JavaScript and workflow analysis (security-and-quality) |
| Dependency review | new dependencies: no moderate+ vulnerabilities, no GPL/AGPL/SSPL/non-commercial licences |
| Secret scan | gitleaks over the full history |
| Release drafter | PR labels, exactly one version label |
| OpenSSF Scorecard | supply-chain posture, weekly and on `main` |

Actions are pinned to commit SHAs. Dependabot checks the Python packages, the Actions, the base image and the pre-commit hooks every Monday and opens one grouped PR per ecosystem for minor and patch updates (major updates get their own PR). It waits three days after a release before proposing it. CI also re-runs on `main` every Monday, so newly published advisories show up in pip-audit and Trivy even without code changes.

The Python version is named in the Dockerfile, `ci.yml` and `pyproject.toml`; `tests/test_versions.py` fails if they drift apart, for example when Dependabot proposes a new Python minor for the base image.

## Licences

The project is MIT licensed. New dependencies must be permissive (MIT, BSD, Apache-2.0, ISC, PSF, …) or LGPL used as an unmodified library, and must be added to [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). The licence test fails otherwise.
