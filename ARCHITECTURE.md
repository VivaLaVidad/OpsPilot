# OpsPilot System Architecture

> **Version**: `v1.0.0` · **Scope**: Enterprise Controlled Multi-Agent Service Desk Backend, 4-State Tool Idempotency Ledger, CAS Concurrency Recovery & JSON-RPC 2.0 MCP Server

---

## 1. End-to-End Request & Concurrency Topology

```mermaid
flowchart LR
    Client["REST / MCP Client (Tenant-Scoped)"] --> Intake["Intake & Canonical Hash Idempotency Check"]
    Intake --> Graph["LangGraph StateGraph (Triage -> Diagnostic -> Action)"]
    Graph --> Ledger["4-State ToolExecutionLedger (STARTED / SUCCEEDED / FAILED / UNKNOWN)"]
    Graph --> Ground["IT-SOP Citation Grounding (Token Overlap >= 0.15 & Confidence >= 0.65)"]
    Ledger --> DB["SQLAlchemy 2 (PostgreSQL / SQLite · version_id CAS + lease_until)"]
    Recon["ServiceDeskReconciliationService (Fail-Closed Single-Tx Recovery)"] --> DB
```

---

## 2. Core Architectural Pillars

### 2.1 Structural Role Isolation (`backend/app/agent/multi_agent/`)
Rather than trusting prompt instructions alone to prevent privilege escalation, `MultiAgentWorkflow` separates tool bindings in code across three explicit `StateGraph` nodes:
- **`TriageAgent`**: Classifies ticket intent, urgency, and routing path (`_route_after_triage`) with zero side-effect tool access.
- **`DiagnosticAgent`**: Bound strictly to a **read-only diagnostic tool whitelist** (`query_service_status`, `search_it_sop`) and citation grounding checks.
- **`ActionAgent`**: Gated behind minimum confidence (`MINIMUM_CONFIDENCE = 0.65`), approval state verification (`ApprovalRequest`), and idempotent ledger persistence.

### 2.2 Pre-Execution 4-State Idempotency Ledger (`backend/app/services/tool_execution.py`)
External side-effect calls face the classic distributed ambiguity where a network timeout occurs *after* the downstream system executes the mutation:
1. Before invoking any tool, `ToolExecutionService` computes `canonical_request_hash` over normalized arguments and persists a `STARTED` row keyed by `(tenant_id, idempotency_key)`.
2. Replays with the same `Idempotency-Key` and matching payload hash return the cached `ToolExecutionReceipt`; mismatched payloads raise `IdempotencyConflict`.
3. Ambiguous timeouts transition to **`UNKNOWN`** (never `FAILED`), blocking blind retries until `ServiceDeskReconciliationService` resolves downstream ground truth.

### 2.3 Optimistic Concurrency & Lease Self-Healing (`backend/app/db/models/workflow.py`)
- **`version_id_col` CAS Optimistic Locking**: Concurrent workers attempting to mutate the same `WorkflowExecution` row trigger deterministic `ConcurrentExecutionUpdate` rejection rather than silent lost updates.
- **`lease_until` Expiration & Fail-Closed Reconciliation**: Crashed workers whose lease expires are reclaimed in a single atomic database transaction (`ServiceDeskReconciliationService`), validating legal transitions (`validate_workflow_transition`) and appending immutable entries via `AuditLogRepository`.

### 2.4 Standardized JSON-RPC 2.0 MCP Server (`backend/app/mcp/server.py`)
`OpsPilotMCPServer` implements `initialize`, `ping`, `tools/list`, and `tools/call` over HTTP JSON-RPC 2.0 with strict `tenant_id` context isolation and full audit trail persistence.
