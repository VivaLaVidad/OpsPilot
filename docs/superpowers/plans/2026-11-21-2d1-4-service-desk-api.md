# OpsPilot 2D.1.4 Implementation Plan

> **For agentic workers:** Execute the tasks in order and keep the existing dirty worktree intact. Do not stage or commit.

**Goal:** Deliver a tenant-scoped HTTP service-desk flow that durably replays outcomes and atomically finalizes ticket fallback.

**Architecture:** Keep intake and LangGraph execution outside the completion transaction. Add tenant-scoped ticket/request persistence APIs; a short service-owned transaction creates/reuses a ticket, links it to the workflow, moves the workflow through its existing lifecycle rules, and stores the safe response. A repeated POST reads persisted state and never starts a second graph execution; STARTED tool ledger rows map to an explicit reconciliation response.

**Tech Stack:** FastAPI, Pydantic v2, SQLAlchemy 2, Alembic offline SQL, LangGraph, SQLite/Fake tests.

---

### Task 1: Ticket fallback contracts and persistence

**Files:** Add ticket repository/service and tests; modify Settings for an explicit IT support department UUID; preserve client-independent tenant and actor inputs.

- [ ] Test tenant-scoped department validation, requester validation, ticket idempotency replay, and conflicting request hash.
- [ ] Implement repository operations without commit/rollback and a service-owned transaction.

### Task 2: Durable request result and association integrity

**Files:** Modify `backend/app/db/models/service_desk.py`, `tickets.py`, `workflow.py`; add migration 0004 and schema tests; add completion service/repository methods.

- [ ] Test persisted result fields, same-tenant ticket associations, replay, and rollback.
- [ ] Add outcome, safe response, ticket link, and completion timestamp; add tenant composite keys/FKs needed for ticket links.
- [ ] Implement a short completion transaction using existing workflow transition rules and CAS.

### Task 3: Safe deferred graph finalization

**Files:** Modify `backend/app/agent/workflow.py`, add workflow tests.

- [ ] Test deferred runs leave a claimed workflow RUNNING and return its expected version.
- [ ] Route known degraded/outage/unknown status to ticket fallback; preserve the existing default finalization behavior for current callers.
- [ ] Never rerun a STARTED ledger entry.

### Task 4: HTTP API and end-to-end behavior

**Files:** Add Pydantic API schemas, service-desk router, API dependency composition, and `backend/tests/test_service_desk_api.py`; update v1 router.

- [ ] Test strict request body, POST/GET, replay, processing/reconciliation, tenant isolation, and no duplicate LLM/tool/ticket calls.
- [ ] Expose only safe response DTOs and derive actor/tenant from the existing server-side resolver.

### Task 5: Documentation and verification

**Files:** Update README, implementation plan, agent/API/database docs and interview notes; add `docs/STAGE_3B_MILESTONE_2D1_4_REPORT.md`.

- [ ] Record only measured local evidence and clearly state PostgreSQL, real LLM, real ITSM and production auth limitations.
- [ ] Run the requested pytest, Ruff, format, MyPy, uv lock and diff checks; generate migration SQL offline only.
- [ ] Capture starting/ending Git state and report no staging or commit.
