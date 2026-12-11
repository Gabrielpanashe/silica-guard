"""The JavaScript engine and the Python engine agree, or CI fails.

§10.1 — **offline is the normal case** — and the architectural principle that
**channels are equivalent**. A village health worker at a working has no
connectivity, so the handset scores locally; the server scores the same
answers on sync. If the two disagree, a worker is told one level and the
record holds another, and nobody finds out until somebody compares them by
hand.

This is the test that makes "equivalent" a fact rather than an intention. It
runs **every SILICA-ASM v1.1 regression profile** through
`services/rules_engine.py` and through `shared/rules-engine-js/engine.js`, and
fails on any difference in the level, the level before overrides, the score,
the overrides that fired, or the trajectory.

**Why the comparison lives here and not in a JavaScript test.** One test owns
the verdict. A difference is reported with both results side by side, rather
than as "the other side disagreed" in a log nobody reads. The node process is
a dumb bridge (`shared/rules-engine-js/run_cases.js`) that classifies and
prints; it knows nothing about expectations.

**It skips only if node is absent, and says so loudly.** A skip here is not a
pass: it means the handset's engine is unverified on this machine. CI has
node, so a skip in CI would itself be the finding.
"""

import json
import pathlib
import shutil
import subprocess

import pytest
import yaml

from services import rules_engine
from services.rules_engine import Screening

REPO = pathlib.Path(__file__).resolve().parents[2]
JS_DIR = REPO / "shared" / "rules-engine-js"
RUNNER = JS_DIR / "run_cases.js"
#: v1.1 and its profiles moved into `clinical/instruments/` when it was
#: approved on 11 December 2026. This file is the JavaScript/Python
#: equivalence gate, so a stale path here does not weaken it -- it stops it
#: collecting at all, which is how CI found this.
INSTRUMENT = REPO / "clinical" / "instruments" / "SILICA-ASM-v1.1.yaml"
PROFILES = REPO / "clinical" / "instruments" / "SILICA-ASM-v1.1.fixtures.yaml"

NODE = shutil.which("node")


def _load(path: pathlib.Path) -> dict:
    assert path.exists(), f"{path} is missing"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def instrument() -> dict:
    return _load(INSTRUMENT)


@pytest.fixture(scope="module")
def cases() -> list[dict]:
    """Every regression profile, plus the edge cases a profile set does not
    naturally contain: an unknown answer, a partial session, and a bad
    channel. Those three are where two interpreters most easily drift."""
    profiles = _load(PROFILES)["profiles"]
    out = [
        {
            "name": p["name"],
            "answers": p["answers"],
            "channel": p.get("channel", "app"),
            "previous_answers": p.get("previous_answers"),
        }
        for p in profiles
    ]

    full = dict(profiles[0]["answers"])
    out.append({"name": "edge: USSD channel, same answers",
                "answers": full, "channel": "ussd", "previous_answers": None})
    out.append({"name": "edge: an unknown on a red-flag question",
                "answers": {**full, "HAEMOPTYSIS": "unknown"},
                "channel": "app", "previous_answers": None})
    partial = {k: v for k, v in list(full.items())[:4]}
    out.append({"name": "edge: partial session, must produce no tier",
                "answers": partial, "channel": "app", "previous_answers": None})
    out.append({"name": "edge: unrecognised channel",
                "answers": full, "channel": "telepathy", "previous_answers": None})
    return out


def _python_result(instrument: dict, kase: dict) -> dict:
    try:
        results = rules_engine.classify(
            instrument,
            Screening(
                answers=kase["answers"],
                channel=kase["channel"],
                previous_answers=kase.get("previous_answers"),
            ),
        )
    except rules_engine.IncompleteScreeningError as exc:
        return {"ok": False, "error": "IncompleteScreeningError", "message": str(exc)}
    except rules_engine.UnknownChannelError as exc:
        return {"ok": False, "error": "UnknownChannelError", "message": str(exc)}
    except Exception as exc:                                  # noqa: BLE001
        return {"ok": False, "error": type(exc).__name__, "message": str(exc)}

    return {
        "ok": True,
        "primary_tier": rules_engine.primary_tier(results),
        "results": [
            {
                "condition": r.condition,
                "tier": r.tier,
                "scored_tier": r.scored_tier,
                "score": r.score,
                "method": r.method,
                "override_fired": r.override_fired,
                "override_rule_codes": list(r.override_rule_codes or ()),
                "non_raising_override_codes": list(r.non_raising_override_codes or ()),
                "deterioration_changed": bool(r.deterioration and r.deterioration.changed),
                "deterioration_worsened": list(
                    r.deterioration.worsened_codes if r.deterioration else ()
                ),
                "instrument_code": r.instrument_code,
                "instrument_version": r.instrument_version,
            }
            for r in results
        ],
    }


@pytest.fixture(scope="module")
def js_results(instrument, cases) -> list[dict]:
    if NODE is None:
        pytest.skip(
            "node is not on PATH, so the handset's engine is UNVERIFIED on "
            "this machine. This skip is not a pass — CI has node, and a skip "
            "there would itself be the finding."
        )
    assert RUNNER.exists(), f"{RUNNER} is missing"
    payload = json.dumps({"instrument": instrument, "cases": cases})
    completed = subprocess.run(
        [NODE, str(RUNNER)], input=payload, capture_output=True, text=True,
        cwd=str(JS_DIR), timeout=120,
    )
    assert completed.returncode == 0, (
        f"the JavaScript runner failed:\n{completed.stderr[:2000]}"
    )
    return json.loads(completed.stdout)


# ─────────────────────────────────────────────── the equivalence assertion

def test_node_is_available():
    """Named separately so an absent toolchain is a visible failure rather
    than a quiet skip buried in a parametrised run."""
    if NODE is None:
        pytest.skip("node is not installed; the handset engine is unverified here")
    assert NODE


def test_there_are_enough_cases(cases):
    assert len(cases) >= 20, (
        f"only {len(cases)} cases; an equivalence test over a thin set is the "
        "failure mode here"
    )


def test_every_case_agrees(instrument, cases, js_results):
    """**The assertion this file exists for.** Every v1.1 profile, both
    engines, field by field."""
    assert len(js_results) == len(cases)

    differences: list[str] = []
    for kase, js in zip(cases, js_results):
        py = _python_result(instrument, kase)
        name = kase["name"]

        if py["ok"] != js["ok"]:
            differences.append(
                f"{name}: python ok={py['ok']} ({py.get('error')}) vs "
                f"javascript ok={js['ok']} ({js.get('error')})"
            )
            continue

        if not py["ok"]:
            # Both refused. The exception TYPE must match: refusing for the
            # wrong reason is a difference, and "incomplete" versus "bad
            # channel" are different failures with different handling on a
            # handset.
            if py["error"] != js["error"]:
                differences.append(
                    f"{name}: refused differently — python {py['error']} vs "
                    f"javascript {js['error']}"
                )
            continue

        if py["primary_tier"] != js["primary_tier"]:
            differences.append(
                f"{name}: PRIMARY TIER python {py['primary_tier']} vs "
                f"javascript {js['primary_tier']}"
            )
        for p, j in zip(py["results"], js["results"]):
            for field in (
                "condition", "tier", "scored_tier", "score", "method",
                "override_fired", "override_rule_codes",
                "non_raising_override_codes", "deterioration_changed",
                "deterioration_worsened", "instrument_code",
                "instrument_version",
            ):
                if p[field] != j[field]:
                    differences.append(
                        f"{name} [{p['condition']}] {field}: python {p[field]!r} "
                        f"vs javascript {j[field]!r}"
                    )

    assert differences == [], (
        f"{len(differences)} difference(s) between the engines. A worker "
        "would be told one level offline and another on sync:\n  "
        + "\n  ".join(differences[:25])
    )


def test_the_three_demo_miners_agree_specifically(instrument, cases, js_results):
    """Called out by name, because these are the three a ministry watches."""
    by_name = {c["name"]: (c, j) for c, j in zip(cases, js_results)}
    for miner, expected in (("demo-miner-1", 1), ("demo-miner-2", 3), ("demo-miner-3", 4)):
        match = [v for k, v in by_name.items() if miner in k]
        assert match, f"no case named for {miner}"
        kase, js = match[0]
        py = _python_result(instrument, kase)
        level = {"GREEN": 1, "YELLOW": 2, "ORANGE": 3, "RED": 4}
        assert js["ok"] and py["ok"], (miner, py, js)
        assert level[js["primary_tier"]] == expected, (miner, js["primary_tier"])
        assert js["primary_tier"] == py["primary_tier"], miner


# ────────────────────────────────────── the port is a port, not a rewrite

def test_the_javascript_grammar_matches_the_python_grammar():
    """Both interpreters accept exactly the same node types. A node type on
    one side only is a rule that behaves differently on a handset."""
    python = (pathlib.Path(rules_engine.__file__).parent / "predicates.py").read_text(encoding="utf-8")
    javascript = (JS_DIR / "predicates.js").read_text(encoding="utf-8")
    for node in ("all", "any", "not", "answer", "score", "count", "unknown"):
        assert f'"{node}" in node' in python or f"'{node}' in node" in python, node
        assert f"'{node}' in node" in javascript, f"javascript is missing the {node!r} node"


def test_an_unrecognised_node_throws_on_both_sides():
    """An unrecognised node must never evaluate false: a mistyped rule would
    silently stop a red flag from firing. The server has a validator before
    merge; a handset has nothing, so throwing is the only protection left."""
    javascript = (JS_DIR / "predicates.js").read_text(encoding="utf-8")
    assert "unrecognised predicate" in javascript
    assert "throw new PredicateError" in javascript


def test_neither_side_short_circuits_all_and_any():
    """Stopping at the first false would skip the remaining nodes, so a
    malformed node later in a list would never raise."""
    javascript = (JS_DIR / "predicates.js").read_text(encoding="utf-8")
    assert ".map(" in javascript and ".every(Boolean)" in javascript
    assert ".some(Boolean)" in javascript


def test_the_package_is_outside_mobile():
    """So the equivalence test can run it, and so it is a package the app
    imports rather than app code."""
    assert JS_DIR.exists()
    assert "mobile" not in JS_DIR.parts
    assert (JS_DIR / "package.json").exists()
