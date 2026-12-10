# Proposed instruments — not instruments

A file here is a **proposal awaiting the Clinical Lead's approval**. It is not
an instrument and it gates nothing. `instrument_store.read_active()` selects
`status: approved` only, so nothing here can classify anybody.

`clinical/instruments/` is the directory for the real thing, and four gates
guard it: every instrument there needs a fixtures file; those fixtures must
carry `approved_by` and `approved_at`; an approved version is immutable; and
`scripts/validate_fixtures.py` scans `clinical/` recursively for
`*.fixtures.yaml`. Those gates are correct and are deliberately **not**
modified to accommodate a draft — a draft lives here instead.

A proposal still gets `scripts/validate_instrument.py`, which scans
`clinical/` recursively: schema, predicate grammar and channel equivalence are
all checked. Its regression profiles live in
`backend/tests/fixtures/` (deliberately not named `*.fixtures.yaml`, so they
are not mistaken for approved clinical assertions) and run on every CI pass
via `backend/tests/test_instrument_v1_1_draft.py`.

**Approving a proposal** is one command — `python scripts/approve_instrument.py`
— which sets the status, records the approver and date, moves both files into
`clinical/instruments/`, and generates the data migration. The four gates then
apply in full, unmodified.

| Proposal | Supplied | State |
|---|---|---|
| `SILICA-ASM-v1.1` | 10 December 2026, Clinical Lead's specification | Draft. Reverses v1's four Level 4 downgrades, grades the symptom questions, switches deterioration on. Awaiting approval. |
