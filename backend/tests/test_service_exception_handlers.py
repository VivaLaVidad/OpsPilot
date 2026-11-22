from app.core.exceptions import install_exception_handlers
from app.security.tenant import TenantResolverConfigurationError
from app.services.exceptions import (
    ConcurrentExecutionUpdate,
    IdempotencyConflict,
    InvalidToolExecutionTransition,
    InvalidWorkflowExecutionTransition,
    ToolExecutionNotFound,
    WorkflowExecutionNotFound,
    WorkflowRequesterInvalid,
)
from app.services.service_desk_result import ServiceDeskResultUnavailable
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError, OperationalError


def test_tenant_context_configuration_error_is_safe_503() -> None:
    application = FastAPI()

    @application.get("/tenant")
    def tenant() -> None:
        raise TenantResolverConfigurationError("private configuration detail")

    install_exception_handlers(application)
    with TestClient(application) as client:
        response = client.get("/tenant")
    assert response.status_code == 503
    assert response.json()["code"] == "TENANT_CONTEXT_UNAVAILABLE"
    assert "private configuration detail" not in response.text
    assert response.headers["X-Request-ID"] == response.json()["request_id"]


def test_service_not_found_errors_map_to_same_safe_404() -> None:
    application = FastAPI()

    @application.get("/workflow")
    def workflow() -> None:
        raise WorkflowExecutionNotFound

    @application.get("/tool")
    def tool() -> None:
        raise ToolExecutionNotFound

    install_exception_handlers(application)
    with TestClient(application) as client:
        workflow_response = client.get("/workflow")
        tool_response = client.get("/tool")
    assert workflow_response.status_code == tool_response.status_code == 404
    assert workflow_response.json()["code"] == tool_response.json()["code"] == "NOT_FOUND"
    assert workflow_response.json()["message"] == tool_response.json()["message"] == "Not found"


def test_service_conflicts_map_to_safe_409() -> None:
    application = FastAPI()

    @application.get("/idempotency")
    def idempotency() -> None:
        raise IdempotencyConflict("do not expose request hashes")

    @application.get("/concurrent")
    def concurrent() -> None:
        raise ConcurrentExecutionUpdate("do not expose SQL state")

    @application.get("/transition")
    def transition() -> None:
        raise InvalidToolExecutionTransition("do not expose internal state")

    @application.get("/workflow-transition")
    def workflow_transition() -> None:
        raise InvalidWorkflowExecutionTransition("do not expose workflow state")

    install_exception_handlers(application)
    with TestClient(application) as client:
        responses = [
            client.get("/idempotency"),
            client.get("/concurrent"),
            client.get("/transition"),
            client.get("/workflow-transition"),
        ]
    assert all(response.status_code == 409 for response in responses)
    assert all("do not expose" not in response.text for response in responses)
    assert responses[0].json()["code"] == "IDEMPOTENCY_CONFLICT"
    assert responses[1].json()["code"] == "CONCURRENT_EXECUTION_UPDATE"
    assert responses[2].json()["code"] == "INVALID_EXECUTION_TRANSITION"
    assert responses[3].json()["code"] == "INVALID_WORKFLOW_TRANSITION"


def test_missing_durable_service_desk_result_maps_to_safe_409() -> None:
    application = FastAPI()

    @application.get("/service-desk-result")
    def missing_result() -> None:
        raise ServiceDeskResultUnavailable("private workflow state")

    install_exception_handlers(application)
    with TestClient(application) as client:
        response = client.get("/service-desk-result")
    assert response.status_code == 409
    assert response.json()["code"] == "BUSINESS_RESULT_UNAVAILABLE"
    assert "private workflow state" not in response.text


def test_invalid_workflow_requester_maps_to_safe_403() -> None:
    application = FastAPI()

    @application.get("/requester")
    def requester() -> None:
        raise WorkflowRequesterInvalid("private user lookup detail")

    install_exception_handlers(application)
    with TestClient(application) as client:
        response = client.get("/requester")
    assert response.status_code == 403
    assert response.json()["code"] == "WORKFLOW_REQUESTER_INVALID"
    assert "private user lookup detail" not in response.text


def test_only_confirmed_connection_failure_maps_to_503() -> None:
    application = FastAPI()

    @application.get("/connection")
    def connection_failure() -> None:
        raise OperationalError(
            "SELECT 1",
            {},
            RuntimeError("connection lost"),
            connection_invalidated=True,
        )

    @application.get("/constraint")
    def constraint_failure() -> None:
        raise IntegrityError("INSERT", {}, RuntimeError("constraint detail"))

    install_exception_handlers(application)
    with TestClient(application, raise_server_exceptions=False) as client:
        connection_response = client.get("/connection")
        constraint_response = client.get("/constraint")
    assert connection_response.status_code == 503
    assert connection_response.json()["code"] == "DEPENDENCY_UNAVAILABLE"
    assert constraint_response.status_code == 500
    assert constraint_response.json()["code"] == "INTERNAL_SERVER_ERROR"
    assert "connection lost" not in connection_response.text
    assert "constraint detail" not in constraint_response.text
