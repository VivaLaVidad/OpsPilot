# Security Policy

## Supported Versions

| Version | Supported | Verification Baseline |
| :--- | :---: | :--- |
| `1.0.x` (`v1.0.0`) | ✅ | `328 passed` deterministic unit suite |

---

## Security Controls in OpsPilot

1. **Code-Level Tool Whitelisting**: Read-only diagnostic agents cannot access write/mutation tools regardless of prompt injection payloads.
2. **Tenant Context Isolation**: Every workflow execution, idempotency ledger entry, and JSON-RPC 2.0 `MCP` `tools/call` invocation enforces explicit `tenant_id` scoping and audit logging (`AuditLogRepository`).
3. **Fail-Closed Ambiguity Handling**: Timed-out tool executions enter `UNKNOWN` state and require explicit single-transaction reconciliation rather than unsafe automatic retries.
4. **Hallucination & Low-Confidence Fallback**: Responses failing SOP citation grounding (`min_score = 0.15`) or confidence thresholds (`0.65`) automatically degrade to structured human ticket handoff (`ticket_fallback.py`).

## Reporting a Vulnerability

Never commit `.env` files or real credentials. To report a security vulnerability, please open a GitHub private security advisory or contact `2977130755@qq.com`.
