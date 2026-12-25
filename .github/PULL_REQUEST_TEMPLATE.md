## Summary
- **Component**: `LangGraph Workflow` | `ToolExecutionLedger` | `ReconciliationService` | `MCP Server` | `Tests`

## Controlled Agent Quality Checklist
- [ ] **Deterministic Unit Suite**: `pytest -q --tb=short` passes (`328 passed` baseline) in GitHub Actions CI.
- [ ] **Role & Tool Whitelist Isolation**: Read-only diagnostic nodes remain structurally prevented from binding side-effect tools.
- [ ] **Idempotency & Fail-Closed Recovery**: Any external mutation persists `STARTED` with `canonical_request_hash` prior to dispatch and transitions ambiguous timeouts to `UNKNOWN`.
- [ ] **Tenant & Secret Hygiene**: Explicit `tenant_id` scoping enforced; `0` `.env` or secret values committed.
