Verbatim copies of `shared/rules-engine-js/engine.js` and `predicates.js`
(Panashe's port of `backend/services/rules_engine.py`, kept identical to the
server by `backend/tests/test_engine_equivalence.py`).

Copied rather than imported as a `file:../shared` dependency because an EAS
build uploads only `mobile/`; a path outside it would break the build. **Do not
edit these files.** To update: re-copy from `shared/rules-engine-js/`.
`diff -r` against the shared copy must be empty.
