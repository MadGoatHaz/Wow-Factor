"""Engine capability disclosure (R-15 — plan §7.1, the honesty rules).

``core/schema.py::VALID_ALGORITHMS`` declares 22 algorithm identifiers
(``mips``, ``fft``, ``compress``, ``encrypt``, ``hash``, ``matrix``,
``raytrace``, ``unixbench``, ``sysbench``, …), but ``core/benchmark.py``
implements exactly ONE workload: a mixed float/int/bit arithmetic loop
(``_cpu_workload``) timed by a multiprocessing worker. The UI must NOT
advertise capabilities the engine cannot run, so this module is the single
source of truth for what WowFactor can actually execute:

* :data:`IMPLEMENTED_WORKLOADS` — the exhaustive list of workloads the
  engine runs today. This is what the UI may surface.
* :data:`SCHEMA_ALGORITHMS` — the schema-validation vocabulary, retained
  ONLY for validating historical/external profile files. It is NEVER a
  user-facing capability and the UI renders no algorithm selector.
* :func:`capability_summary` — the one honest sentence the Settings screen
  (DATA section) renders verbatim. No marketing copy about "22 algorithms".

Enforced by ``tests/test_honesty.py``: (a) no ``Select``/``RadioSet``/
``Input`` under ``ui/`` carries an id/label matching a schema algorithm
name, and (b) the rendered summary matches :data:`IMPLEMENTED_WORKLOADS`.
"""

from __future__ import annotations

from core.schema import VALID_ALGORITHMS

#: The ONE workload ``core/benchmark.py::_cpu_workload`` actually implements:
#: a mixed float/int/bit arithmetic loop. Exhaustive — if a second workload
#: ever ships, it must be added here AND the Settings summary updates itself.
IMPLEMENTED_WORKLOADS: tuple[str, ...] = ("mixed-arithmetic",)

#: Schema-validation-only vocabulary (historical/external profile files).
#: NOT a user-facing capability — see the module docstring.
SCHEMA_ALGORITHMS: frozenset[str] = frozenset(VALID_ALGORITHMS)


def capability_summary() -> str:
    """The honest one-sentence engine capability statement.

    Returns a string of the form::

        Engine: mixed-arithmetic (float/int/bit). 1 of 22 schema algorithms implemented.

    Derived from :data:`IMPLEMENTED_WORKLOADS` / :data:`SCHEMA_ALGORITHMS`
    so it can never drift from the constants (plan §7.1 test (b)).
    """
    workloads = ", ".join(IMPLEMENTED_WORKLOADS)
    return (
        f"Engine: {workloads} (float/int/bit). "
        f"{len(IMPLEMENTED_WORKLOADS)} of {len(SCHEMA_ALGORITHMS)} "
        f"schema algorithms implemented."
    )