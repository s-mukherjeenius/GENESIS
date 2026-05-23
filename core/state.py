from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class PipelineState:
    run_id: str = ""
    started_at: str = ""
    status: str = "idle"

    # ── Stage 1: SCOUT ─────────────────────────────────────────────
    discovered_problems: list = field(default_factory=list)
    problem_title: str = ""
    problem_description: str = ""
    problem_domain: str = ""
    problem_source: str = ""
    problem_tags: list = field(default_factory=list)
    problem_user_pain: str = ""

    # ── Custom problem (bypasses Scout) ────────────────────────────
    custom_problem: str = ""
    setup_requirements: list = field(default_factory=list)
    setup_answers: dict = field(default_factory=dict)
    user_setup_instructions: str = ""

    # ── Stage 2: GAP ANALYSIS ──────────────────────────────────────
    existing_solutions: list = field(default_factory=list)
    gap_score: float = 0.0
    gap_summary: str = ""
    market_validated: bool = False

    # ── Stage 3: PRODUCT MANAGER (NEW) ─────────────────────────────
    user_stories: list = field(default_factory=list)         # [{"id": "US-1", "story": "...", "acceptance": [...]}]
    acceptance_criteria: list = field(default_factory=list)  # flat list of testable criteria
    feature_priority: list = field(default_factory=list)     # ordered feature list: MUST/SHOULD/COULD
    product_vision: str = ""                                  # 1-sentence north star

    # ── Stage 4: RESEARCH ──────────────────────────────────────────
    research_findings: str = ""
    target_users: str = ""
    key_requirements: list = field(default_factory=list)
    constraints: list = field(default_factory=list)

    # ── Stage 5: ARCHITECT ─────────────────────────────────────────
    project_name: str = ""
    solution_concept: str = ""
    tech_stack: str = ""
    architecture_plan: str = ""
    file_plan: list = field(default_factory=list)
    prototype_type: str = ""

    # THE TECHNICAL CONTRACT — shared by all builder sub-agents & tester
    technical_contract: dict = field(default_factory=dict)
    # Shape:
    # {
    #   "api_endpoints": {
    #     "POST /calculate": {
    #       "request_fields": ["expression"],
    #       "response_fields": ["result", "history"],
    #       "description": "..."
    #     }
    #   },
    #   "html_element_ids": {
    #     "calculator-input": {"tag": "input", "purpose": "expression input field"},
    #     "calculator-result": {"tag": "div", "purpose": "result display area"},
    #   },
    #   "css_classes": {
    #     "calculator-grid": "4-column grid container for keypad buttons",
    #   },
    #   "db_tables": {
    #     "calculations": ["id", "expression", "result", "timestamp"]
    #   },
    #   "jinja_variables": {
    #     "index.html": {"history": "list of calculation dicts"}
    #   },
    #   "js_event_hooks": {
    #     "calculate": "POST /calculate with {expression}",
    #     "clearHistory": "POST /clear_history"
    #   }
    # }

    # ── Stage 6: PROJECT MANAGER (NEW) ─────────────────────────────
    sprint_plan: list = field(default_factory=list)          # ordered build tasks with dependencies
    build_assignments: dict = field(default_factory=dict)    # filename → sub-agent role
    delivery_checklist: list = field(default_factory=list)   # PM-defined done criteria
    pm_review_notes: str = ""                                 # Final PM review after build

    # ── Stage 7: BUILDER ───────────────────────────────────────────
    generated_files: dict = field(default_factory=dict)
    build_iterations: int = 0
    build_log: list = field(default_factory=list)            # per-file build notes

    # ── Stage 8: TESTER ────────────────────────────────────────────
    test_results: list = field(default_factory=list)
    contract_violations: list = field(default_factory=list)  # contract validator findings
    integration_issues: list = field(default_factory=list)   # cross-file validator findings
    qa_review: str = ""                                       # QA reviewer summary
    syntax_valid: bool = False
    validation_passed: bool = False
    validation_notes: str = ""
    deployment_guide: str = ""

    # ── Output ─────────────────────────────────────────────────────
    project_dir: str = ""
    output_path: str = ""

    # ── Logs ───────────────────────────────────────────────────────
    logs: list = field(default_factory=list)

    def log(self, agent: str, message: str):
        self.logs.append({
            "time": datetime.now().strftime("%H:%M:%S"),
            "agent": agent,
            "message": message,
        })

    def to_dict(self) -> dict:
        return {
            "run_id": self.run_id,
            "started_at": self.started_at,
            "status": self.status,
            "problem_title": self.problem_title,
            "problem_description": self.problem_description,
            "problem_domain": self.problem_domain,
            "problem_source": self.problem_source,
            "problem_tags": self.problem_tags,
            "problem_user_pain": self.problem_user_pain,
            "gap_score": self.gap_score,
            "gap_summary": self.gap_summary,
            "existing_solutions": self.existing_solutions,
            "market_validated": self.market_validated,
            "product_vision": self.product_vision,
            "user_stories": self.user_stories[:3],
            "research_findings": str(self.research_findings or "")[:500],
            "target_users": str(self.target_users or ""),
            "key_requirements": self.key_requirements,
            "project_name": self.project_name,
            "solution_concept": self.solution_concept,
            "tech_stack": self.tech_stack,
            "prototype_type": self.prototype_type,
            "file_plan": self.file_plan,
            "generated_files": list(self.generated_files.keys()),
            "build_iterations": self.build_iterations,
            "syntax_valid": self.syntax_valid,
            "validation_passed": self.validation_passed,
            "validation_notes": self.validation_notes,
            "contract_violations": self.contract_violations,
            "project_dir": self.project_dir,
            "output_path": self.output_path,
            "logs": self.logs,
        }
