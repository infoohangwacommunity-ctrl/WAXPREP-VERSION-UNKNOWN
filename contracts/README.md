# Published Contract Schemas

`schemas/` contains files generated from `src/waxprep/contracts/`. Do not
hand-edit generated JSON files. The separate `baseline/` is used for
compatibility enforcement.

- `schemas/manifest.json` lists the current contract identities and files.
- `name@version.schema.json` is one deterministic JSON Schema Draft 2020-12 file.
- A version bump targets a new filename. Preserve prior version files; the
  generator overwrites files for the current identities and does not verify
  historical files.

Regenerate after an intentional model change:

```bash
uv run python -m waxprep.contracts.cli generate
```

CI blocks a model change whose committed schemas are stale:

```bash
uv run python -m waxprep.contracts.cli check --schemas contracts/schemas
```

Review schema diffs as contract changes, not formatting noise. Use `compat` to
classify an old/new pair; see `docs/CONTRACT_EVOLUTION.md`.

## Baseline and decisions

- `contracts/baseline/` is the repository comparison baseline, intended to
  represent the last accepted published schema set.
- `contracts/compatibility-decisions.toml` records reviewed exceptions and
  conditional changes.

CI runs `enforce` against the baseline. Do not edit a published version to make
the check pass; publish a new version. A same-version schema change is rejected
unless an explicit decision exists. The command trusts the baseline and decisions
provided in the checkout; it does not independently verify their provenance or
protect them from modification. Review changes to them against a trusted prior
version.
