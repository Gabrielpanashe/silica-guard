"""Approve a proposed instrument version. One command, after the Clinical Lead says yes.

    python scripts/approve_instrument.py SILICA-ASM-v1.1 --approver "Gabriel <surname>"

What it does, in order, and nothing else:

  1. Reads `clinical/proposed/<name>.yaml` and refuses unless it is a draft.
  2. Sets `status: approved` and writes `approved_by` and `approved_at`.
  3. Moves it to `clinical/instruments/<name>.yaml`.
  4. Copies the regression profiles from `backend/tests/fixtures/` to
     `clinical/instruments/<name>.fixtures.yaml`, with the same approver and
     date, because an approved instrument whose expected levels nobody has
     signed is the gap the fixtures gate exists to close.
  5. Prints the two remaining commands -- generate the migration, run the
     suite -- rather than running them, because one writes a file that wants
     reading and the other takes nine minutes.

**It does not touch a database and it does not deploy.** Approval is a change
to the repository; a pull request carries it, CI gates it, and a deploy
applies it. That ordering is the whole point: the four gates on
`clinical/instruments/` then apply in full, unmodified, which is why a draft
lives outside that directory rather than inside it with the gates relaxed.

Why a script at all: the Clinical Lead's approval should cost one action, not
six careful edits across three files in the right order. The alternative is
that approval day is also an opportunity to get the mechanics wrong.
"""

from __future__ import annotations

import argparse
import datetime as dt
import pathlib
import shutil
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parent.parent.parent
PROPOSED = REPO / "clinical" / "proposed"
INSTRUMENTS = REPO / "clinical" / "instruments"
PROFILES_DIR = REPO / "backend" / "tests" / "fixtures"

#: `SILICA-ASM-v1.1` -> `silica_asm_v1_1_profiles.yaml`
def _profiles_path(name: str) -> pathlib.Path:
    slug = name.lower().replace("-", "_").replace(".", "_")
    return PROFILES_DIR / f"{slug}_profiles.yaml"


def _die(message: str) -> None:
    print(f"refused: {message}", file=sys.stderr)
    raise SystemExit(2)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("name", help="e.g. SILICA-ASM-v1.1")
    parser.add_argument(
        "--approver",
        required=True,
        help="The Clinical Lead's name, as it should appear in the record.",
    )
    parser.add_argument(
        "--date",
        default=dt.date.today().isoformat(),
        help="Approval date, ISO. Defaults to today.",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Say what would happen and stop."
    )
    args = parser.parse_args(argv)

    source = PROPOSED / f"{args.name}.yaml"
    if not source.exists():
        _die(f"{source.relative_to(REPO)} does not exist")

    doc = yaml.safe_load(source.read_text(encoding="utf-8"))
    if doc.get("status") != "draft":
        _die(
            f"{args.name} has status {doc.get('status')!r}, not 'draft'. Only a "
            "draft is approved; an approved version is immutable and a change "
            "to it is a new version (§8.3)."
        )

    profiles_src = _profiles_path(args.name)
    if not profiles_src.exists():
        _die(
            f"no regression profiles at {profiles_src.relative_to(REPO)}. An "
            "instrument whose behaviour nobody has pinned is what the fixtures "
            "gate exists to prevent -- approving it without them would land in "
            "clinical/instruments/ and fail CI anyway."
        )

    target = INSTRUMENTS / f"{args.name}.yaml"
    fixtures_target = INSTRUMENTS / f"{args.name}.fixtures.yaml"
    if target.exists() or fixtures_target.exists():
        _die(f"{args.name} is already in clinical/instruments/")

    print(f"instrument : {source.relative_to(REPO)} -> {target.relative_to(REPO)}")
    print(f"profiles   : {profiles_src.relative_to(REPO)} -> {fixtures_target.relative_to(REPO)}")
    print(f"approver   : {args.approver}")
    print(f"date       : {args.date}")
    print(f"version    : {doc.get('version')}  (clinical name {args.name})")
    if args.dry_run:
        print("\ndry run: nothing written.")
        return 0

    # The instrument. Rewritten by text rather than re-serialised, so the
    # comments -- which carry the reasoning a reviewer approved -- survive. A
    # yaml.dump() round trip would silently delete every one of them.
    text = source.read_text(encoding="utf-8")
    if "\nstatus: draft\n" not in text:
        _die("could not find a top-level `status: draft` line to replace")
    text = text.replace(
        "\nstatus: draft\n",
        f"\nstatus: approved\n"
        f'approved_by: "{args.approver}"\n'
        f'approved_at: "{args.date}"\n',
        1,
    )
    INSTRUMENTS.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    source.unlink()

    # The profiles, with the same approval, and renamed so the regression
    # harness and validate_fixtures.py both claim them.
    ptext = profiles_src.read_text(encoding="utf-8")
    if "\nstatus: draft\n" not in ptext:
        _die("the profiles file has no top-level `status: draft` line")
    ptext = ptext.replace(
        "\nstatus: draft\n",
        f"\nstatus: approved\n"
        f'approved_by: "{args.approver}"\n'
        f'approved_at: "{args.date}"\n',
        1,
    )
    fixtures_target.write_text(ptext, encoding="utf-8")
    profiles_src.unlink()

    print("\ndone. Two commands left, both yours to run and read:\n")
    print(f"  python scripts/gen_instrument_migration.py ../clinical/instruments/{args.name}.yaml")
    print("  python -m pytest -q")
    print(
        "\nThen commit, push and merge. The deploy applies the migration -- do "
        "not run alembic by hand against production."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
