"""Jinja environment for Architect prompts with shared skill references."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Collection, List, Sequence

import jinja2

from rhesis.sdk.agents.architect.intents import menu_intents
from rhesis.sdk.agents.architect.references import resolve_skills_references_dir
from rhesis.sdk.agents.architect.workflow import WorkflowPath
from rhesis.sdk.agents.constants import AgentMode

logger = logging.getLogger(__name__)


class _PlainTextLoader(jinja2.FileSystemLoader):
    """The published skill's Markdown, which isn't a template: its ``{{ expected.response }}``
    is an example for the reader, not a variable."""

    def get_source(self, environment: jinja2.Environment, template: str):
        source, filename, uptodate = super().get_source(environment, template)
        return f"{{% raw %}}{source}{{% endraw %}}", filename, uptodate


def build_architect_jinja_env(templates_dir: Path) -> jinja2.Environment:
    """Build a Jinja env that resolves templates from Architect and skill refs."""
    loaders: List[jinja2.BaseLoader] = [jinja2.FileSystemLoader(str(templates_dir))]

    skills_dir = resolve_skills_references_dir()
    if skills_dir is not None:
        loaders.append(_PlainTextLoader(str(skills_dir)))

    env = jinja2.Environment(
        loader=jinja2.ChoiceLoader(loaders),
        autoescape=False,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    # A global, not render context: workflow-routing.j2 is included from
    # system_prompt.j2, which renders with no context of its own.
    env.globals["menu_intents"] = menu_intents()
    return env


# Its reference is only worth its tokens to users the tool list lets read the audit log.
AUDIT_TOOL = "list_audit_events"


def phase_include_names(
    mode: AgentMode, workflow_path: WorkflowPath, tool_names: Collection[str] = ()
) -> List[str]:
    """Return template/reference names to inject for this turn."""
    includes: List[str] = []
    wp = workflow_path
    m = mode

    if m == AgentMode.DISCOVERY:
        if wp == WorkflowPath.EXPLORE:
            includes.extend(
                [
                    "phases/discovery.md",
                    "exploration-strategies.md",
                ]
            )
        elif wp == WorkflowPath.PRD:
            includes.append("spec-workflow.md")
        elif wp == WorkflowPath.RUN_ANALYZE:
            includes.extend(
                [
                    "phases/execution.md",
                    "phases/analysis.md",
                    "result-analysis.md",
                    "insights-summary.md",
                ]
            )
        elif wp == WorkflowPath.DIRECT:
            includes.append("phases/direct-requests.md")
            # audit_review shares this path, and includes follow the path, not the intent.
            if AUDIT_TOOL in tool_names:
                includes.append("audit-log.md")
        # UNSET: routing only (system prompt) — no phase block

    elif m == AgentMode.PLANNING:
        includes.extend(
            [
                "phases/planning.md",
                "phases/reuse.md",
                "metric-targets.md",
                "metric-authoring.md",
                "telemachus-save-plan.j2",
            ]
        )
        if wp == WorkflowPath.PRD:
            includes.extend(["spec-workflow.md", "use-case-bracketfeld.md"])

    elif m == AgentMode.CREATING:
        includes.extend(
            [
                "phases/creation.md",
                "metric-targets.md",
                "metric-authoring.md",
            ]
        )
        if wp == WorkflowPath.PRD:
            includes.append("spec-workflow.md")

    elif m == AgentMode.EXECUTING:
        includes.extend(
            [
                "phases/execution.md",
                "phases/analysis.md",
                "result-analysis.md",
            ]
        )
        # Keep the Insights handoff guidance loaded once analysis starts.
        # An execute_test_set call switches the mode to EXECUTING;
        # without this, insights-summary.md (only loaded in DISCOVERY) is
        # dropped mid-turn and the agent falls back to the single-run patterns
        # in result-analysis.md, summarizing one run instead of the whole scope.
        if wp == WorkflowPath.RUN_ANALYZE:
            includes.append("insights-summary.md")

    return includes


def render_includes(env: jinja2.Environment, names: Sequence[str]) -> str:
    """Render a list of templates/includes into one markdown block."""
    chunks: List[str] = []
    for name in names:
        try:
            template = env.get_template(name)
            chunks.append(template.render().strip())
        except jinja2.TemplateNotFound:
            logger.warning("Phase include not found: %s", name)
    return "\n\n".join(chunk for chunk in chunks if chunk)


def render_phase_knowledge(
    env: jinja2.Environment,
    mode: AgentMode,
    workflow_path: WorkflowPath,
    tool_names: Collection[str] = (),
) -> str:
    """Build phase-specific guidance for the current iteration prompt."""
    names = phase_include_names(mode, workflow_path, tool_names)
    if not names:
        return ""
    return render_includes(env, names)
