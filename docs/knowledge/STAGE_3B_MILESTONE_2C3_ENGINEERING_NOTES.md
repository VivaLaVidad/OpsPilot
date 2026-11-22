# Milestone 2C.3 Engineering Notes

## Boundary decisions

- `development_config` is a local/test identity source, not authentication. Tenant and actor UUIDs come only from server-owned `Settings`; production rejects either development setting.
- `WorkflowExecutionService` validates requester existence, tenant match, active status and soft-delete state inside its owned transaction. Optional ticket lookup also includes tenant and soft-delete predicates.
- Request payload is normalized and hashed but not stored. Existing WorkflowExecution schema has no safe general-purpose request payload field; this milestone does not invent one.
- The DTO is a frozen dataclass containing scalar execution facts. ORM rows and Session objects do not leave the service boundary.

## Request identity and idempotency

`core.canonical_json` is shared with ToolExecution so normalization rules do not drift. ToolExecution retains its prior semantic input fields and canonical encoding. Workflow hashes include requester ID, ticket ID, workflow type, request data, workflow version and an internal schema version; transport metadata, timestamps and generated IDs are excluded.

The unique constraint `(tenant_id, idempotency_key)` is the concurrency arbitration point. Creation uses a nested savepoint and resolves only the named idempotency constraint. A same-requester same-hash duplicate returns the existing record; a different hash conflicts; a different requester receives the same NotFound behavior used for absent/out-of-scope records. This records workflow creation exactly once in the database; it does not promise exactly-once external effects.

SQLite exercises deterministic duplicate and rollback paths. PostgreSQL READ COMMITTED concurrency and migration behavior remain unverified. Future integration tests must explicitly authorize writes to a dedicated disposable database; host-local and `_test` suffix checks alone are insufficient.

## Transaction ownership and future auth integration

The service requires a clean SQLAlchemy Session and owns `session.begin()`. Repositories only query, add/flush or issue tenant/version/state-scoped CAS statements; they never commit or roll back. This keeps requester/ticket validation and execution insertion in one transaction. If later authentication or RBAC dependencies query through the same request Session before calling this service, SQLAlchemy autobegin may violate the clean-session precondition. Resolve identity using a separately managed read-only/authentication Session, or move the required identity validation inside the service-owned transaction; do not silently disable the boundary or let the repository commit.

## Lifecycle

Allowed: QUEUED → RUNNING/CANCELLED; RUNNING → WAITING_USER/SUCCEEDED/FAILED/RETRYABLE/CANCELLED; WAITING_USER → RUNNING/CANCELLED; RETRYABLE → RUNNING/CANCELLED. WAITING_APPROVAL is reserved for a future Approval Service. SUCCEEDED, FAILED and CANCELLED are terminal. `attempt` increments only on QUEUED/RETRYABLE → RUNNING. Every update uses expected version and a tenant/state/version CAS. SQLite tests validate this code path, not PostgreSQL row-lock semantics.

No LangGraph node, worker lease, retry executor, approval resume, business HTTP API or external tool runner is implemented here. PostgreSQL migration, pgvector, JWT/RBAC, RAG, evaluation and observability remain future work.

## Repository write-boundary remediation (2026-11-20)

An independent review found that direct `WorkflowExecutionRepository.create()` calls could skip the Service's requester and ticket checks, and direct `transition()` calls could submit any target state. The repository now validates requester ID, tenant, ACTIVE status, and soft-delete state itself; an optional ticket must exist in the same tenant and be undeleted. It uses `SELECT ... FOR UPDATE` so checked rows remain locked through insertion where the database supports row locks. SQLite ignores this locking behavior, so its tests do not verify PostgreSQL concurrency or soft-delete races.

`WorkflowExecutionService` calls the same repository association validator before idempotency lookup, so replays still require a currently valid requester/ticket. On a new request, `create()` repeats validation inside its own protected write path and the same transaction. The extra read is intentional; the Repository does not trust a caller-supplied “already validated” flag.

`domain.workflow_lifecycle` is the single source for an immutable transition map, transition validation, attempt-count rules, and shared workflow domain errors. Both Service and Repository use it. Repository validates before issuing UPDATE, computes attempt increments itself, and no longer trusts a caller-provided `increment_attempt` argument. Tenant/version/state compare-and-swap predicates and atomic version increments remain in SQL; CAS misses continue to map to the existing concurrency conflict at the Service boundary.

Direct Repository SQLite tests cover association validity, failure isolation/session reuse, every allowed and forbidden transition, CAS scoping, and version/attempt changes. The complete non-PostgreSQL suite reported 157 passed with two dependency deprecation warnings. PostgreSQL, Docker, WSL, migration execution, and database connections were not run; no migration or schema change was made. These protections apply to the formal Repository/Service write paths. Arbitrary application code that directly mutates ORM instances or issues SQL through a Session is outside this boundary and must not be described as prevented.
