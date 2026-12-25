# Contributing to OpsPilot

**OpsPilot (`v1.0.0`)** is an enterprise controlled multi-agent backend emphasizing tool-execution idempotency, CAS optimistic locking, Fail-Closed reconciliation, and standardized HTTP JSON-RPC 2.0 `MCP` integration.

## Quick Verification

```bash
python -m pip install --upgrade pip
pip install -e ".[dev]"
pytest -q --tb=short
```

## Engineering Invariants

1. **Structural Least Privilege**: Keep `Triage` and `Diagnostic` LangGraph nodes bound strictly to read-only tools in code, never relying solely on prompt instructions.
2. **Write-Ahead Tool Ledger**: Always record `(tenant_id, idempotency_key, canonical_request_hash)` before external side-effect execution, and preserve `UNKNOWN` state for timed-out calls until reconciled.
3. **Optimistic Concurrency**: Maintain `version_id_col` CAS checks and `lease_until` atomic single-transaction recovery across workflow state transitions.
