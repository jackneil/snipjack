# Repository Guidelines

## Tests

### Lanes and measured runtimes

- **One unit test file** (`tests/unit/test_doctests.py`: ~3.8 s after batch 1 speed repairs, down from 25.0 s; `tests/unit/test_plat_parity.py`: ~0.95 s; `tests/unit/test_packaging_doctests.py`: ~0.40 s):
  ```sh
  PYTHONDONTWRITEBYTECODE=1 python -m pytest tests/unit/test_doctests.py
  ```
- **Targeted unit set** (~0.5 s - 3.8 s): run tests matching the touched module (for example `-k test_core_doctests`), or resolve affected test files directly:
  ```sh
  PYTHONDONTWRITEBYTECODE=1 jacked tests affected -- python -m pytest
  ```
  There are no known failing sets on `main`.
- **Full unit gate** (~5 s total on Windows after speed repairs; 22 unit tests across `tests/unit/`):
  ```sh
  if jacked tests run --help >/dev/null 2>&1; then
    PYTHONDONTWRITEBYTECODE=1 jacked tests run --kind full -- python -m pytest tests -q -rs --junitxml={junit}
    code=$?
    jacked tests loss --base main || echo "jacked tests loss made no report" >&2
    (exit "$code")
  else
    echo "jacked tests is not installed: the gate runs with no record" >&2
    PYTHONDONTWRITEBYTECODE=1 python -m pytest tests -q -rs
  fi
  ```
  Set `PYTHONDONTWRITEBYTECODE=1` in the environment (not inside the typed command) so `__pycache__/` folders are never written into the working tree.
- **UI and platform integration tier** (`python -m snipper --selftest`):
  - **Windows CI self-test**: every push runs `--checks answer,panel` (~4 min); manual `workflow_dispatch` with `checks=all` runs the full suite (~6.5 min).
  - **macOS signed-app self-test and CLI probe** (manual on macOS before release): full `--selftest` (~5 min) and `--probe answercli 240` (~2 min).

### On a red full gate

1. Run the failing test file or `-k` selection first to inspect the failure.
2. When `jacked tests history` shows the same failing set was recorded before, run those tests against `main` in a clean checkout before changing code: a failure on `main` is a baseline defect or environment state, not a regression on the branch.
3. Fix the defect, re-run the targeted test, then run the full unit gate once more.
