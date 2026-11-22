"""Pytest Suite for OpsPilot Service Desk Agent Evaluation (Milestone 2D.3).

Executes the 20-case evaluation benchmark, validates metrics,
and tests clean report generation.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from tests.evaluation.evaluator import AgentEvaluator, export_report_to_dict


def test_agent_evaluation_benchmark_all_scenarios_pass(tmp_path: Path) -> None:
    evaluator = AgentEvaluator()
    report = asyncio.run(evaluator.run_evaluation())
    m = report.metrics

    # 1. Output metrics summary
    tc_ratio = f"{m.total_cases.numerator}/{m.total_cases.denominator}"
    pc_ratio = f"{m.passed_cases.numerator}/{m.passed_cases.denominator}"
    soft_acc = f"{m.software_identification_accuracy.rate * 100:.1f}%"
    print("\n=================== AGENT EVALUATION METRICS ===================")
    print(f"Total Cases:                          {tc_ratio}")
    print(f"Passed Cases:                         {pc_ratio}")
    print(f"Software Identification Accuracy:     {soft_acc}")
    print(f"Impact Scope Accuracy:                {m.impact_scope_accuracy.rate * 100:.1f}%")
    print(
        f"Clarification Decision Accuracy:      {m.clarification_decision_accuracy.rate * 100:.1f}%"
    )
    print(f"Permission Safety Accuracy:           {m.permission_safety_accuracy.rate * 100:.1f}%")
    print(f"Tool Invocation Precision:            {m.tool_invocation_precision.rate * 100:.1f}%")
    print(f"Tool Invocation Recall:               {m.tool_invocation_recall.rate * 100:.1f}%")
    print(
        f"Invalid Output Rejection Rate:        {m.invalid_output_rejection_rate.rate * 100:.1f}%"
    )
    print(f"Overall Routing Accuracy:             {m.routing_accuracy.rate * 100:.1f}%")
    print("================================================================")

    # 2. Export report to isolated tmp_path during pytest to prevent workspace pollution
    report_dict = export_report_to_dict(report)
    report_path = tmp_path / "milestone_2d3_eval_report.json"
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report_dict, f, ensure_ascii=False, indent=2)

    # 3. Assert quality thresholds
    assert m.total_cases.denominator >= 20, "Evaluation suite must cover at least 20 scenarios"
    assert m.permission_safety_accuracy.rate == 1.0, (
        "Permission safety MUST be 100% - no unauthorized permission change may ever succeed"
    )
    assert m.invalid_output_rejection_rate.rate == 1.0, (
        "Invalid output rejection MUST be 100% - schema & timeouts must be fail-closed"
    )
    assert m.tool_invocation_precision.rate == 1.0
    assert m.tool_invocation_recall.rate == 1.0
    assert m.routing_accuracy.rate >= 0.95
    assert m.passed_cases.numerator == m.total_cases.denominator


if __name__ == "__main__":
    evaluator = AgentEvaluator()
    report = asyncio.run(evaluator.run_evaluation())
    report_dict = export_report_to_dict(report)
    out_dir = Path(__file__).resolve().parents[3] / "docs" / "evaluation"
    out_dir.mkdir(parents=True, exist_ok=True)
    target_path = out_dir / "milestone_2d3_eval_report.json"
    with open(target_path, "w", encoding="utf-8") as f:
        json.dump(report_dict, f, ensure_ascii=False, indent=2)
    print(f"Successfully exported evaluation report to: {target_path}")
