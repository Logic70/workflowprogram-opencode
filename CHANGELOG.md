# Changelog

## Unreleased

### Added

- OpenCode-only WorkflowProgram package layout
- `project-local` and `global` install model
- `package-deploy.py` install, status, uninstall flow
- package runtime isolation at `.workflowprogram/package/runtime/`
- optional package-local Python `venv`
- explicit runtime dependency file `requirements.txt`
- layered validators for package, spec, target bundle, and run-state
- `INSTALL_WITH_OPENCODE.md` for agent-assisted installation
- S1 requirement logic interview evidence for OpenCode `develop`
- `question-backlog.json` and `requirement-logic-map.json` generation and S5 validation
- deterministic shallow draft rejection in `validate-workflow-draft.py`
- `/wp-clean` project maintenance command with dry-run-first cache and run pruning
- `package-deploy.py clean-bootstrap-cache` for versioned bootstrap cache pruning
- controlled change policy for `/wp-hotfix`, `/wp-iterate`, and `/wp-evolve`
- `resolve-change-context.py` and `validate-change-policy.py` runtime gates before managed apply
- change-policy evidence under `RUN_ROOT/outputs/change-policy/` and S5/run-state validation
- entry exposure contract: `/wp-orchestrate` is the recommended natural-language entry while direct `/wp-*` commands remain expert entries
- package contract checks for entry strategy and controlled-change command documentation
- explicit per-intent `stage_sequence` contracts in `PRODUCT_INTENT_CONTRACT`
- run-stage contract evidence at `RUN_ROOT/outputs/stage-contract.json`
- install manifest `contract_fingerprint` and drift reporting in status, doctor, and package validation
- runtime contract regression checks for stage sequence evidence and stale installed package detection
- user-visible non-JSON runtime stage progress lines such as `[S1/6 clarify] PASS`
- target bundle validator check `TGT-12` to reject old placeholder, dry-run-only, or missing implementation-strategy target runtimes
- generated target runtime implementation strategy contract with generic `state_machine` execution and explicit opt-in profiles such as `disk_cleanup`

### Changed

- Project-local `/wp-develop` now normalizes accidental `--package-root <target>/.workflowprogram/package` inputs back to the target root.
- `/wp-develop` prompt rules now distinguish pre-runtime model clarification from runtime S1 evidence generation.
- Develop readback parsing now accepts both canonical `readback` / `readback_confirmation` and plural `readback_confirmations` aliases.
- Generated target runtime wrappers now delegate to a real target runner with explicit modes: `dry-run`, generic `run`, and profile-specific modes such as `scan` and guarded `execute`.
- Host integration smoke now treats OpenCode native invocation timeouts as `ENVIRONMENT-SKIP` instead of product failure when package structure checks passed.
- Local CI now runs design-flow, doctor inventory, change-policy, and runtime-contract regression checks before build and smoke validation.
