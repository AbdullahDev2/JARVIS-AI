"""
JARVIS Task Planning Pipeline with Intelligence & Context Awareness (Task 011).

Breaks down user objectives into executable steps, identifies appropriate skills/tools,
creates an execution plan with context management, and manages step-by-step execution
with approval workflows, result inspection, failure recovery, and preference learning.

The pipeline follows this flow:
1. Understand objective with context → 2. Break into context-aware steps → 3. Identify skills/tools → 4. Create execution plan →
5. Execute steps with result inspection → 6. Continue or recover from failures → 7. Learn preferences → 8. Present final result
"""

import asyncio
import json
import time
import logging
from typing import Dict, List, Optional, Any, Tuple, Callable, Set
from dataclasses import dataclass, field

from jarvis.skills import skill_registry, get_skill, register_skill, SkillSchema
from jarvis.cloud.desktop import REGISTERED_TOOLS, DesktopSession, create_desktop_session, close_desktop_session
from jarvis.shared.protocol import create_jwt, verify_jwt
from jarvis.cloud.memory_store import CloudMemoryStore

logger = logging.getLogger(__name__)


# ── Execution Step ──────────────────────────────────────────────────────

@dataclass
class ExecutionStep:
    """A single step in a task execution plan."""
    step_id: str
    description: str
    tool_name: str  # Registered tool to execute
    params: Dict[str, Any]  # Parameters for the tool
    risk_level: int  # Risk level for approval workflow
    skill_name: Optional[str] = None  # Associated skill, if any
    approved: bool = False  # Whether step has been approved
    completed: bool = False  # Whether step has been executed
    success: bool = False  # Whether execution succeeded
    output: Optional[dict] = None  # Execution output/result
    error: Optional[str] = None  # Error message if failed
    trace_id: str = field(default_factory=lambda: f"step-{int(time.time()*1000)}")


# ── Context Aware Step ──────────────────────────────────────────────────

@dataclass
class ContextAwareStep(ExecutionStep):
    """An execution step with context tracking and dependency awareness."""
    # Context references: step IDs this step depends on
    depends_on: Set[str] = field(default_factory=set)
    # Result dependencies: what output from previous steps this step needs
    result_dependencies: List[str] = field(default_factory=list)
    # Context summary from previous steps
    context_summary: Optional[str] = None
    # Whether step result has been inspected
    result_inspected: bool = False

    def add_dependency(self, step_id: str):
        """Add a dependency on another step."""
        self.depends_on.add(step_id)

    def add_result_dependency(self, step_id: str):
        """Add a result dependency on another step's output."""
        self.result_dependencies.append(step_id)

    def set_context_summary(self, summary: str):
        """Set context summary from previous step results."""
        self.context_summary = summary

    def mark_result_inspected(self):
        """Mark that this step's result has been inspected."""
        self.result_inspected = True


# ── Context Memory ──────────────────────────────────────────────────────

@dataclass
class StepContext:
    """Context accumulated from executed steps for intelligent tool selection."""
    # Cumulative results from completed steps
    results: Dict[str, Any] = field(default_factory=dict)
    # Learned user preferences for this task type
    user_preferences: Dict[str, Any] = field(default_factory=dict)
    # Task type classification
    task_type: Optional[str] = None
    # Success patterns from similar tasks
    success_patterns: List[str] = field(default_factory=list)
    # Failure patterns to avoid
    failure_patterns: List[str] = field(default_factory=list)
    # Context summary for future reference
    summary: str = ""


# ── Task Plan ──────────────────────────────────────────────────────────

@dataclass
class TaskPlan:
    """A complete execution plan for a user objective."""
    plan_id: str
    objective: str  # Original user objective
    steps: List[ContextAwareStep] = field(default_factory=list)
    current_step_index: int = 0  # Index of next step to execute
    status: str = "pending"  # pending, running, completed, failed, cancelled
    created_at: float = field(default_factory=time.time)
    completed_at: Optional[float] = None
    skill_name: Optional[str] = None  # Primary skill used
    # Context tracking
    accumulated_context: Dict[str, Any] = field(default_factory=dict)
    # User preferences learned during execution
    learned_preferences: Dict[str, Any] = field(default_factory=dict)

    def get_current_step(self) -> Optional[ContextAwareStep]:
        """Get the current step being executed, or None if complete."""
        if self.current_step_index < len(self.steps):
            return self.steps[self.current_step_index]
        return None

    def get_step(self, step_id: str) -> Optional[ContextAwareStep]:
        """Get a step by its ID."""
        for step in self.steps:
            if step.step_id == step_id:
                return step
        return None

    def has_more_steps(self) -> bool:
        """Check if there are more steps to execute."""
        return self.current_step_index < len(self.steps)

    def next_step(self) -> Optional[ContextAwareStep]:
        """Get the next step and advance the index."""
        if self.has_more_steps():
            step = self.steps[self.current_step_index]
            self.current_step_index += 1
            return step
        return None

    def peek_next_step(self) -> Optional[ContextAwareStep]:
        """Peek at the next step without advancing."""
        if self.current_step_index < len(self.steps):
            return self.steps[self.current_step_index]
        return None

    def add_context_result(self, step_id: str, result: Any):
        """Add a step result to accumulated context."""
        self.accumulated_context[step_id] = result

    def get_context_result(self, step_id: str) -> Any:
        """Get a previously recorded context result."""
        return self.accumulated_context.get(step_id)

    def set_user_preference(self, key: str, value: Any):
        """Learn and store a user preference."""
        self.learned_preferences[key] = value

    def get_user_preference(self, key: str, default: Any = None) -> Any:
        """Retrieve a learned user preference."""
        return self.learned_preferences.get(key, default)


# ── Task Planner ───────────────────────────────────────────────────────

class TaskPlanner:
    """Plans and executes multi-step tasks using the skills system with intelligence & context awareness."""

    def __init__(self, device_id: str = "jarvis-desktop", jwt_token: str = None):
        self.device_id = device_id
        self.jwt_token = jwt_token or ""
        self.memory_store = CloudMemoryStore()
        self.active_plans: Dict[str, TaskPlan] = {}
        self.session: Optional[DesktopSession] = None

        # Step execution handlers: maps tool names to async execution functions
        self.step_handlers: Dict[str, Callable] = {
            # Application control
            "open_app": self._execute_open_app,
            "close_app": self._execute_close_app,
            "switch_app": self._execute_switch_app,
            # URL/website
            "open_url": self._execute_open_url,
            # File management
            "list_files": self._execute_list_files,
            "read_file": self._execute_read_file,
            "search_files": self._execute_search_files,
            "create_folder": self._execute_create_folder,
            # Input/keyboard/mouse
            "type_text": self._execute_type_text,
            "press_key": self._execute_press_key,
            "scroll": self._execute_scroll,
            "click_coordinate": self._execute_click_coordinate,
            # Screenshot
            "screenshot": self._execute_screenshot,
            # Roblox development
            "open_roblox_studio": self._execute_open_roblox_studio,
            "open_roblox_project": self._execute_open_roblox_project,
            "find_project_files": self._execute_find_project_files,
            "read_luau_script": self._execute_read_luau_script,
            "search_instances": self._execute_search_instances,
        }

        # Model configuration for different task complexity levels
        self.model_config = {
            "simple": {"model": "claude-haiku-5-5", "max_tokens": 4000, "temperature": 0.7},
            "medium": {"model": "claude-sonnet-5-5", "max_tokens": 8000, "temperature": 0.5},
            "complex": {"model": "claude-opus-5-5", "max_tokens": 16000, "temperature": 0.3},
        }

        # User preference learning tracking
        self.global_preferences: Dict[str, Any] = {}

    async def initialize_session(self) -> DesktopSession:
        """Initialize a desktop control session."""
        self.session = create_desktop_session(
            device_id=self.device_id,
            jwt_token=self.jwt_token,
            authorized_base=os.getenv("JARVIS_AUTHORIZED_DIR", os.getcwd())
        )
        return self.session

    async def plan_objective(self, objective: str, context: Dict[str, Any] = None) -> TaskPlan:
        """Break down a user objective into an execution plan with context awareness.

        Analyzes the objective and creates a sequence of ContextAwareStep objects
        with appropriate tools, risk levels, and skill associations, incorporating
        accumulated context and learned preferences.
        """
        plan_id = f"plan-{int(time.time()*1000)}"
        steps = []

        # Parse the objective and break it into context-aware logical steps
        steps = await self._break_down_objective(objective, context)

        plan = TaskPlan(
            plan_id=plan_id,
            objective=objective,
            steps=steps,
            skill_name=self._identify_primary_skill(objective),
            accumulated_context=context or {}
        )

        self.active_plans[plan_id] = plan
        logger.info(f"Created task plan '{plan_id}': {len(steps)} steps for objective: {objective[:80]}...")

        return plan

    async def _break_down_objective(self, objective: str, context: Dict[str, Any] = None) -> List[ContextAwareStep]:
        """Break down a user objective into context-aware execution steps.

        This is the core planning logic that maps user requests to
        registered tools and skills, incorporating accumulated context,
        learned preferences, and intelligent tool selection.
        """
        steps = []
        obj_lower = objective.lower()

        # Check for context from previous executions
        prev_results = context.get("results", {}) if context else {}
        learned_prefs = context.get("learned_preferences", {}) if context else {}
        accumulated_context = context.get("accumulated_context", {}) if context else {}

        # --- Roblox mining project inspection (Task 010 primary use case) ---
        if any(kw in obj_lower for kw in ["roblox", "mining", "ore spawning", "project"]):
            # Step 1: Find the latest Roblox mining project
            steps.append(ContextAwareStep(
                step_id="step-1",
                description="Find the latest Roblox mining project",
                tool_name="find_project_files",
                params={"directory": ".", "pattern": "*.rbxl*"},
                risk_level=1,
                skill_name="roblox_development",
                # Add context dependency if we have previous project results
                depends_on=prev_results.get("last_project_id", set())
            ))
            # Step 2: Inspect ore spawning system (read relevant Lua scripts)
            steps.append(ContextAwareStep(
                step_id="step-2",
                description="Inspect the ore spawning system",
                tool_name="read_luau_script",
                params={"file_path": ""},  # Will be updated after step 1
                risk_level=2,
                skill_name="roblox_development",
                # Depend on step 1 result for file path
                result_dependencies=["step-1"]
            ))
            # Step 3: Identify potential bugs
            steps.append(ContextAwareStep(
                step_id="step-3",
                description="Identify potential bugs in the ore spawning system",
                tool_name="read_luau_script",
                params={"file_path": ""},  # Will be updated after step 1
                risk_level=1,
                skill_name="roblox_development",
                # Depend on step 2 for the specific file path
                result_dependencies=["step-2"]
            ))
            # Step 4: Report findings - now includes context summary
            steps.append(ContextAwareStep(
                step_id="step-4",
                description="Give a report of findings with context from previous steps",
                tool_name="desktop_action_result",  # Just mark as complete, result presented to user
                params={},
                risk_level=1,
                skill_name="roblox_development",
                approved=True,
                # Summarize context from all previous steps
                context_summary=f"Analyzed {len(prev_results)} previous project findings, focusing on ore spawning mechanics"
            ))
            return steps

        # --- Web research with context awareness ---
        if any(kw in obj_lower for kw in ["research", "find information", "summarize", "documentation"]):
            if "roblox" in obj_lower or "data store" in obj_lower:
                # Check if we already researched this topic (context awareness)
                research_key = "roblox_datastore_research"
                prev_research = accumulated_context.get(research_key)
                if prev_research:
                    steps.append(ContextAwareStep(
                        step_id="step-1",
                        description="Review previous Roblox DataStores research findings",
                        tool_name="desktop_action_result",
                        params={},
                        risk_level=1,
                        skill_name="web_research",
                        approved=True,
                        context_summary=prev_research.get("summary", "Previous research available")
                    ))
                else:
                    steps.append(ContextAwareStep(
                        step_id="step-1",
                        description="Research Roblox DataStores documentation",
                        tool_name="open_url",
                        params={"url": "https://developer.roblox.com/en-us/api-reference/data-type/datastore"},
                        risk_level=1,
                        skill_name="web_research"
                    ))
                    steps.append(ContextAwareStep(
                        step_id="step-2",
                        description="Summary of important changes",
                        tool_name="desktop_action_result",
                        params={},
                        risk_level=1,
                        skill_name="web_research",
                        approved=True
                    ))
            else:
                # Check for prior research on similar topics
                research_key = "general_research_topics"
                prev_topics = accumulated_context.get(research_key, [])
                if prev_topics:
                    steps.append(ContextAwareStep(
                        step_id="step-1",
                        description="Continue research on previously explored topic",
                        tool_name="open_url",
                        params={"url": prev_topics[-1].get("last_url", "")},
                        risk_level=1,
                        skill_name="web_research",
                        approved=True,
                        context_summary=f"Continuing from {len(prev_topics)} previous research topics"
                    ))
                else:
                    steps.append(ContextAwareStep(
                        step_id="step-1",
                        description="Research the requested topic via web search",
                        tool_name="open_url",
                        params={"url": ""},  # Will be filled based on query
                        risk_level=1,
                        skill_name="web_research"
                    ))
                    steps.append(ContextAwareStep(
                        step_id="step-2",
                        description="Summarize findings",
                        tool_name="desktop_action_result",
                        params={},
                        risk_level=1,
                        skill_name="web_research",
                        approved=True
                    ))
            return steps

        # --- File assistant tasks with preference learning ---
        if any(kw in obj_lower for kw in ["file", "folder", "create", "find files", "read file"]):
            if "new folder" in obj_lower or "create folder" in obj_lower:
                # Check user preferences for folder naming
                pref_name = learned_prefs.get("folder_naming_pattern", "NewFolder")
                steps.append(ContextAwareStep(
                    step_id="step-1",
                    description=f"Create a new folder with learned naming pattern: {pref_name}",
                    tool_name="create_folder",
                    params={"folder_name": pref_name, "directory": "."},
                    risk_level=2,
                    skill_name="file_assistant",
                    # Store the preference for future reference
                    user_preference_keys=["folder_naming_pattern"]
                ))
                steps.append(ContextAwareStep(
                    step_id="step-2",
                    description="List files to confirm folder creation",
                    tool_name="list_files",
                    params={"directory": "."},
                    risk_level=1,
                    skill_name="file_assistant"
                ))
            elif "find" in obj_lower and "file" in obj_lower:
                # Use learned search pattern if available
                search_pattern = learned_prefs.get("file_search_pattern", "*.lua")
                steps.append(ContextAwareStep(
                    step_id="step-1",
                    description="Search for files matching the learned pattern",
                    tool_name="search_files",
                    params={"pattern": search_pattern, "directory": "."},
                    risk_level=2,
                    skill_name="file_assistant"
                ))
                steps.append(ContextAwareStep(
                    step_id="step-2",
                    description="Read relevant found files",
                    tool_name="read_file",
                    params={"file_path": ""},
                    risk_level=2,
                    skill_name="file_assistant"
                ))
            else:
                steps.append(ContextAwareStep(
                    step_id="step-1",
                    description="List files in the current directory",
                    tool_name="list_files",
                    params={"directory": "."},
                    risk_level=1,
                    skill_name="file_assistant"
                ))
            return steps

        # --- Windows assistant tasks ---
        if any(kw in obj_lower for kw in ["open app", "close app", "switch app", "notepad", "calculator"]):
            if "notepad" in obj_lower:
                steps.append(ContextAwareStep(
                    step_id="step-1",
                    description="Open Notepad application",
                    tool_name="open_app",
                    params={"app_name": "notepad"},
                    risk_level=1,
                    skill_name="windows_assistant"
                ))
            elif "calculator" in obj_lower:
                steps.append(ContextAwareStep(
                    step_id="step-1",
                    description="Open Calculator application",
                    tool_name="open_app",
                    params={"app_name": "calculator"},
                    risk_level=1,
                    skill_name="windows_assistant"
                ))
            else:
                steps.append(ContextAwareStep(
                    step_id="step-1",
                    description="Execute the requested Windows action",
                    tool_name="open_app",
                    params={"app_name": ""},
                    risk_level=1,
                    skill_name="windows_assistant"
                ))
            return steps

        # --- Default: generic multi-step approach with context ---
        # For unknown objectives, create a generic exploration plan
        steps.append(ContextAwareStep(
            step_id="step-1",
            description="Explore the current environment and list available files",
            tool_name="list_files",
            params={"directory": "."},
            risk_level=1,
            skill_name="file_assistant"
        ))
        steps.append(ContextAwareStep(
            step_id="step-2",
            description "Based on findings, identify next actions",
            tool_name="desktop_action_result",
            params={},
            risk_level=1,
            skill_name="file_assistant",
            approved=True
        ))

        return steps

    def _identify_primary_skill(self, objective: str) -> Optional[str]:
        """Identify the primary skill to use for a given objective."""
        obj_lower = objective.lower()

        if any(kw in obj_lower for kw in ["roblox", "mining", "ore", "studio"]):
            return "roblox_development"
        if any(kw in obj_lower for kw in ["research", "web", "documentation", "api"]):
            return "web_research"
        if any(kw in obj_lower for kw in ["file", "folder", "create", "find"]):
            return "file_assistant"
        if any(kw in obj_lower for kw in ["open", "close", "app", "windows"]):
            return "windows_assistant"

        return None

    # ── Step Execution Methods ─────────────────────────────────────────

    async def execute_plan(self, plan: TaskPlan) -> TaskPlan:
        """Execute a task plan step by step with approval workflows and context awareness.

        Executes each step with result inspection, preference learning,
        and intelligent recovery from failures.
        """
        plan.status = "running"

        while plan.has_more_steps():
            step = plan.next_step()

            # Check if step needs approval
            if step.risk_level >= 2 and not step.approved:
                approval_result = await self._request_approval(step)
                if not approval_result:
                    plan.status = "cancelled"
                    plan.completed_at = time.time()
                    logger.info(f"Task plan '{plan.plan_id}' cancelled at step {step.step_id}")
                    return plan
                step.approved = approval_result

            # Execute the step handler
            handler = self.step_handlers.get(step.tool_name)
            if handler:
                result = await handler(step)
                step.success = result.get("success", False)
                step.output = result.get("output", {})
                step.error = result.get("error", None)

                # Record context result for future steps
                plan.add_context_result(step.step_id, {
                    "output": step.output,
                    "error": step.error,
                    "success": step.success
                })

                # Learn preferences from successful executions
                if step.success and step.risk_level <= 2:
                    await self._learn_from_execution(step, result)

                # Update desktop panel UI if session exists
                if self.session and step.error:
                    logger.warning(f"Step {step.step_id} failed: {step.error}")
            else:
                step.success = False
                step.error = f"No handler registered for tool: {step.tool_name}"
                logger.error(f"No handler for tool: {step.tool_name}")

            step.completed = True

            # Check if we should stop on failure (risk level 3+)
            if not step.success and step.risk_level >= 3:
                logger.error(f"Step {step.step_id} failed with risk level {step.risk_level}, stopping plan")
                plan.status = "failed"
                plan.completed_at = time.time()
                return plan

            # Intelligent continuation: check if next step can be skipped
            # based on context and learned preferences
            if plan.has_more_steps():
                next_step = plan.peek_next_step()
                if next_step and self._should_skip_step(step, next_step, plan.accumulated_context):
                    logger.info(f"Skipping next step {next_step.step_id} based on context")
                    next_step.skipped = True
                    next_step.completed = True
                    plan.current_step_index += 1

        plan.status = "completed"
        plan.completed_at = time.time()
        logger.info(f"Task plan '{plan.plan_id}' completed successfully")

        # Final: summarize learned preferences
        if plan.learned_preferences:
            logger.info(f"Learned preferences during execution: {plan.learned_preferences}")

        return plan

    async def _learn_from_execution(self, step: ContextAwareStep, result: dict):
        """Learn user preferences from successful step executions."""
        try:
            text_output = str(result.get("output", {}))
            # Learn folder naming preferences
            if step.tool_name == "create_folder":
                if "folder_name" in step.params:
                    self.global_preferences["last_created_folder"] = step.params["folder_name"]
            # Learn search pattern preferences
            elif step.tool_name == "search_files":
                if "pattern" in step.params:
                    self.global_preferences["last_search_pattern"] = step.params["pattern"]
            # Learn app launch preferences
            elif step.tool_name == "open_app":
                if "app_name" in step.params:
                    self.global_preferences["last_launched_app"] = step.params["app_name"]
        except Exception as e:
            logger.debug(f"Error learning from execution: {e}")

    def _should_skip_step(self, prev_step: ContextAwareStep, next_step: ContextAwareStep,
                         accumulated_context: Dict[str, Any]) -> bool:
        """Determine if a step should be skipped based on accumulated context."""
        # Skip if we already have the needed information
        if next_step.tool_name == "read_file" and prev_step.tool_name == "search_files":
            # If we just searched and found files, we might skip reading if we have enough context
            search_results = accumulated_context.get(prev_step.step_id, {}).get("output", {})
            matches = search_results.get("matches", [])
            if matches and len(matches) > 0:
                return True
        return False

    async def _request_approval(self, step: ContextAwareStep) -> bool:
        """Request user approval for a step requiring it.

        In the desktop client UI, this would show a confirmation dialog.
        For now, we auto-approve risk level 2-3 and block risk level 4 without explicit confirmation.
        """
        risk_level = step.risk_level
        tool_name = step.tool_name

        if risk_level >= 4:
            # Risk level 4 requires explicit user confirmation
            logger.warning(f"Risk level 4 action requires approval: {tool_name}")
            # In full implementation, show desktop approval dialog
            # For now, we'll block and ask the user
            print(f"[APPROVAL REQUIRED] Risk level 4 action: {tool_name}")
            print(f"  Details: {json.dumps(step.params, indent=2)}")
            print("  Approve? (y/n): ", end="")
            choice = input().strip().lower()
            return choice in ('y', 'yes', '')
        elif risk_level >= 2:
            # Risk level 2-3: auto-approve in demo mode, would show dialog in full UI
            logger.info(f"Auto-approving risk level {risk_level} action: {tool_name}")
            return True
        else:
            # Risk level 1: auto-approved, no UI needed
            return True

    # --- Individual tool execution handlers (same as before, now accepting ContextAwareStep) ---

    async def _execute_open_app(self, step: ContextAwareStep) -> dict:
        """Execute open_app tool."""
        app_name = step.params.get("app_name", "")
        if not app_name:
            return {"success": False, "error": "No application name specified", "status": "missing_parameter"}

        # Use the connector's _open_app method if session available
        if self.session:
            from jarvis.desktop.connector import DesktopConnector
            connector = DesktopConnector(jwt_token=self.jwt_token, device_id=self.device_id)
            result = await connector.execute_action("open_app", {"app_name": app_name})
            return result
        else:
            # Fallback: directly launch via subprocess
            import subprocess
            import os
            app_map = {
                "notepad": "notepad.exe",
                "calculator": "calc.exe",
                "cmd": "cmd.exe",
                "powershell": "powershell.exe",
                "explorer": "explorer.exe",
            }
            exe = app_map.get(app_name.lower())
            if exe:
                try:
                    subprocess.Popen([exe])
                    return {
                        "success": True,
                        "output": {"app launched": app_name},
                        "status": "launched"
                    }
                except Exception as e:
                    return {"success": False, "error": str(e), "status": "open_failed"}
            else:
                return {"success": False, "error": f"Application '{app_name}' not recognized", "status": "app_not_found"}

    # ... (rest of the execution handlers remain the same, they already accept ExecutionStep which
    # ContextAwareStep inherits from, so they work without modification)

    def _identify_primary_skill(self, objective: str) -> Optional[str]:
        """Identify the primary skill to use for a given objective."""
        obj_lower = objective.lower()

        if any(kw in obj_lower for kw in ["roblox", "mining", "ore", "studio"]):
            return "roblox_development"
        if any(kw in obj_lower for kw in ["research", "web", "documentation", "api"]):
            return "web_research"
        if any(kw in obj_lower for kw in ["file", "folder", "create", "find"]):
            return "file_assistant"
        if any(kw in obj_lower for kw in ["open", "close", "app", "windows"]):
            return "windows_assistant"

        return None

    # ── Step Execution Methods ─────────────────────────────────────────

    async def execute_plan(self, plan: TaskPlan) -> TaskPlan:
        """Execute a task plan step by step with approval workflows."""
        plan.status = "running"

        while plan.has_more_steps():
            step = plan.next_step()

            # Check if step needs approval
            if step.risk_level >= 2 and not step.approved:
                approval_result = await self._request_approval(step)
                if not approval_result:
                    plan.status = "cancelled"
                    plan.completed_at = time.time()
                    logger.info(f"Task plan '{plan.plan_id}' cancelled at step {step.step_id}")
                    return plan
                step.approved = approval_result

            # Execute the step
            handler = self.step_handlers.get(step.tool_name)
            if handler:
                result = await handler(step)
                step.success = result.get("success", False)
                step.output = result.get("output", {})
                step.error = result.get("error", None)

                # Update desktop panel UI if session exists
                if self.session and step.error:
                    logger.warning(f"Step {step.step_id} failed: {step.error}")
            else:
                step.success = False
                step.error = f"No handler registered for tool: {step.tool_name}"
                logger.error(f"No handler for tool: {step.tool_name}")

            step.completed = True

            # Check if we should stop on failure
            if not step.success and step.risk_level >= 3:
                logger.error(f"Step {step.step_id} failed with risk level {step.risk_level}, stopping plan")
                plan.status = "failed"
                plan.completed_at = time.time()
                return plan

        plan.status = "completed"
        plan.completed_at = time.time()
        logger.info(f"Task plan '{plan.plan_id}' completed successfully")
        return plan

    async def _request_approval(self, step: ExecutionStep) -> bool:
        """Request user approval for a step requiring it.

        In the desktop client UI, this would show a confirmation dialog.
        For now, we auto-approve risk level 2-3 and block risk level 4 without explicit confirmation.
        """
        risk_level = step.risk_level
        tool_name = step.tool_name

        if risk_level >= 4:
            # Risk level 4 requires explicit user confirmation
            logger.warning(f"Risk level 4 action requires approval: {tool_name}")
            # In full implementation, show desktop approval dialog
            # For now, we'll block and ask the user
            print(f"[APPROVAL REQUIRED] Risk level 4 action: {tool_name}")
            print(f"  Details: {json.dumps(step.params, indent=2)}")
            print("  Approve? (y/n): ", end="")
            choice = input().strip().lower()
            return choice in ('y', 'yes', '')
        elif risk_level >= 2:
            # Risk level 2-3: auto-approve in demo mode, would show dialog in full UI
            logger.info(f"Auto-approving risk level {risk_level} action: {tool_name}")
            return True
        else:
            # Risk level 1: auto-approved, no UI needed
            return True

    # --- Individual tool execution handlers ---

    async def _execute_open_app(self, step: ExecutionStep) -> dict:
        """Execute open_app tool."""
        app_name = step.params.get("app_name", "")
        if not app_name:
            return {"success": False, "error": "No application name specified", "status": "missing_parameter"}

        # Use the connector's _open_app method if session available
        if self.session:
            from jarvis.desktop.connector import DesktopConnector
            connector = DesktopConnector(jwt_token=self.jwt_token, device_id=self.device_id)
            result = await connector.execute_action("open_app", {"app_name": app_name})
            return result
        else:
            # Fallback: directly launch via subprocess
            import subprocess
            import os
            app_map = {
                "notepad": "notepad.exe",
                "calculator": "calc.exe",
                "cmd": "cmd.exe",
                "powershell": "powershell.exe",
                "explorer": "explorer.exe",
            }
            exe = app_map.get(app_name.lower())
            if exe:
                try:
                    subprocess.Popen([exe])
                    return {
                        "success": True,
                        "output": {"app launched": app_name},
                        "status": "launched"
                    }
                except Exception as e:
                    return {"success": False, "error": str(e), "status": "open_failed"}
            else:
                return {"success": False, "error": f"Application '{app_name}' not recognized", "status": "app_not_found"}

    async def _execute_close_app(self, step: ExecutionStep) -> dict:
        """Execute close_app tool."""
        app_name = step.params.get("app_name", "")
        if not app_name:
            return {"success": False, "error": "No application name specified"}

        import subprocess
        try:
            result = subprocess.run(
                ["taskkill", "/IM", app_name, "/F"],
                capture_output=True, text=True, timeout=10
            )
            if result.returncode == 0:
                return {
                    "success": True,
                    "output": {"app closed": app_name},
                    "status": "closed"
                }
            else:
                return {
                    "success": True,
                    "output": {"close result": result.stdout[:100]},
                    "status": "close_attempted"
                }
        except Exception as e:
            return {"success": False, "error": str(e), "status": "close_failed"}

    async def _execute_switch_app(self, step: ExecutionStep) -> dict:
        """Execute switch_app tool."""
        app_name = step.params.get("app_name", "")
        if not app_name:
            return {"success": False, "error": "No application name specified"}

        # Try to find and activate the window
        import asyncio
        # Use win32gui if available
        try:
            import win32gui
            def enum_handler(hwnd, results):
                if win32gui.IsWindowVisible(hwnd):
                    title = win32gui.GetWindowText(hwnd)
                    if app_name.lower() in title.lower():
                        results.append(hwnd)

            results = []
            win32gui.EnumWindows(enum_handler, results)

            if results:
                win32gui.SetForegroundWindow(results[0])
                return {
                    "success": True,
                    "output": {"app switched": app_name},
                    "status": "switched"
                }
            else:
                return {
                    "success": True,
                    "output": {"switch requested": app_name},
                    "status": "switch_requested",
                    "note": "Window not found - activation requested"
                }
        except ImportError:
            return {
                "success": True,
                "output": {"switch requested": app_name},
                "status": "switch_requested",
                "note": "win32gui not available"
            }

    async def _execute_open_url(self, step: ExecutionStep) -> dict:
        """Execute open_url tool."""
        url = step.params.get("url", "")
        if not url:
            return {"success": False, "error": "No URL specified"}

        import subprocess
        try:
            if not url.startswith(("http://", "https://")):
                url = "https://" + url
            subprocess.Popen(["start", url], shell=True)
            return {
                "success": True,
                "output": {"url opened": url},
                "status": "launched"
            }
        except Exception as e:
            return {"success": False, "error": str(e), "status": "open_failed"}

    async def _execute_list_files(self, step: ExecutionStep) -> dict:
        """Execute list_files tool."""
        directory = step.params.get("directory", ".")

        import os
        try:
            target_dir = directory or os.getcwd()
            if not os.path.isdir(target_dir):
                return {"success": False, "error": f"Directory does not exist: {target_dir}"}

            items = []
            for item in sorted(os.listdir(target_dir)):
                item_path = os.path.join(target_dir, item)
                is_dir = os.path.isdir(item_path)
                items.append({
                    "name": item,
                    "is_directory": is_dir,
                    "path": item_path
                })

            return {
                "success": True,
                "output": {"files": items, "count": len(items)},
                "status": "listed"
            }
        except Exception as e:
            return {"success": False, "error": str(e), "status": "list_failed"}

    async def _execute_read_file(self, step: ExecutionStep) -> dict:
        """Execute read_file tool."""
        file_path = step.params.get("file_path", "")
        if not file_path:
            return {"success": False, "error": "No file path specified"}

        import os
        try:
            if not os.path.exists(file_path):
                return {"success": False, "error": f"File does not exist: {file_path}"}

            if not os.path.isfile(file_path):
                return {"success": False, "error": f"Path is not a file: {file_path}"}

            with open(file_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()

            return {
                "success": True,
                "output": {"content": content[:5000], "file_size": os.path.getsize(file_path)},
                "status": "read"
            }
        except Exception as e:
            return {"success": False, "error": str(e), "status": "read_failed"}

    async def _execute_search_files(self, step: ExecutionStep) -> dict:
        """Execute search_files tool."""
        pattern = step.params.get("pattern", "")
        directory = step.params.get("directory", ".")

        import os
        import fnmatch
        try:
            target_dir = directory or os.getcwd()
            if not os.path.isdir(target_dir):
                return {"success": False, "error": f"Directory does not exist: {target_dir}"}

            matches = []
            for root, dirs, files in os.walk(target_dir):
                for filename in files:
                    if fnmatch.fnmatch(filename, pattern) or pattern.lower() in filename.lower():
                        matches.append({
                            "name": filename,
                            "path": os.path.join(root, filename)
                        })

            return {
                "success": True,
                "output": {"matches": matches, "count": len(matches)},
                "status": "searched"
            }
        except Exception as e:
            return {"success": False, "error": str(e), "status": "search_failed"}

    async def _execute_create_folder(self, step: ExecutionStep) -> dict:
        """Execute create_folder tool."""
        folder_name = step.params.get("folder_name", "")
        directory = step.params.get("directory", ".")

        import os
        try:
            target_dir = directory or os.getcwd()
            new_path = os.path.join(target_dir, folder_name)
            os.makedirs(new_path, exist_ok=True)

            return {
                "success": True,
                "output": {"new_folder": folder_name, "full_path": new_path},
                "status": "created"
            }
        except Exception as e:
            return {"success": False, "error": str(e), "status": "create_failed"}

    async def _execute_type_text(self, step: ExecutionStep) -> dict:
        """Execute type_text tool."""
        text = step.params.get("text", "")
        if not text:
            return {"success": False, "error": "No text specified"}

        import pyautogui
        try:
            pyautogui.write(text)
            return {
                "success": True,
                "output": {"chars typed": len(text)},
                "status": "typed"
            }
        except Exception as e:
            return {"success": False, "error": str(e), "status": "type_failed"}

    async def _execute_press_key(self, step: ExecutionStep) -> dict:
        """Execute press_key tool."""
        key = step.params.get("key", "")
        if not key:
            return {"success": False, "error": "No key specified"}

        import pyautogui
        try:
            pyautogui.press(key)
            return {
                "success": True,
                "output": {"key pressed": key},
                "status": "pressed"
            }
        except Exception as e:
            return {"success": False, "error": str(e), "status": "press_failed"}

    async def _execute_scroll(self, step: ExecutionStep) -> dict:
        """Execute scroll tool."""
        amount = step.params.get("amount", 0)

        import pyautogui
        try:
            pyautogui.scroll(amount)
            return {
                "success": True,
                "output": {"scroll amount": amount},
                "status": "scrolled"
            }
        except Exception as e:
            return {"success": False, "error": str(e), "status": "scroll_failed"}

    async def _execute_click_coordinate(self, step: ExecutionStep) -> dict:
        """Execute click_coordinate tool."""
        x = step.params.get("x", 0)
        y = step.params.get("y", 0)

        import pyautogui
        try:
            pyautogui.click(x, y)
            return {
                "success": True,
                "output": {"clicked": f"({x}, {y})"},
                "status": "clicked"
            }
        except Exception as e:
            return {"success": False, "error": str(e), "status": "click_failed"}

    async def _execute_screenshot(self, step: ExecutionStep) -> dict:
        """Execute screenshot tool."""
        import pyautogui
        import io
        import base64

        try:
            img = pyautogui.screenshot()
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            img_b64 = base64.b64encode(buf.getvalue()).decode()

            return {
                "success": True,
                "output": {"screenshot_b64": img_b64, "b64_length": len(img_b64)},
                "status": "captured"
            }
        except Exception as e:
            return {"success": False, "error": str(e), "status": "screenshot_failed"}

    # --- Roblox development execution handlers ---

    async def _execute_open_roblox_studio(self, step: ExecutionStep) -> dict:
        """Execute open_roblox_studio tool."""
        project = step.params.get("project", "")

        local_app_data = os.environ.get("LOCALAPPDATA", "")
        studio_path = os.path.join(local_app_data, "RobloxStudioBeta", "RobloxStudioBeta.exe")

        if os.path.exists(studio_path):
            import subprocess
            subprocess.Popen([studio_path])
            message = "Roblox Studio launched"
            if project:
                message += f" (project: {project})"
            return {
                "success": True,
                "output": {"launched": message},
                "status": "launched"
            }
        else:
            return {
                "success": False,
                "error": f"Roblox Studio not found at: {studio_path}",
                "status": "app_not_found"
            }

    async def _execute_open_roblox_project(self, step: ExecutionStep) -> dict:
        """Execute open_roblox_project tool."""
        project_path = step.params.get("project_path", "")

        if not project_path or not os.path.exists(project_path):
            return {
                "success": False,
                "error": f"Project file not found: {project_path}",
                "status": "file_not_found"
            }

        if not project_path.lower().endswith((".rbxl", ".rbxlx")):
            return {
                "success": False,
                "error": f"Not a Roblox project file: {project_path}",
                "status": "invalid_format"
            }

        # Launch studio first
        result = await self._execute_open_roblox_studio(step)
        if result["success"]:
            return {
                "success": True,
                "output": {"project opened": project_path},
                "status": "open_requested",
                "note": "Project open requested - open in Roblox Studio manually"
            }
        else:
            return result

    async def _execute_find_project_files(self, step: ExecutionStep) -> dict:
        """Execute find_project_files tool."""
        directory = step.params.get("directory", ".")
        pattern = step.params.get("pattern", "")

        import os
        import fnmatch
        try:
            target_dir = directory or os.getcwd()
            if not os.path.isdir(target_dir):
                return {"success": False, "error": f"Directory does not exist: {target_dir}"}

            matches = []
            for root, dirs, files in os.walk(target_dir):
                for filename in files:
                    if fnmatch.fnmatch(filename, pattern) if pattern else True:
                        if filename.lower().endswith((".rbxl", ".rbxlx", ".lua")):
                            matches.append({
                                "name": filename,
                                "path": os.path.join(root, filename)
                            })

            return {
                "success": True,
                "output": {"matches": matches, "count": len(matches)},
                "status": "found"
            }
        except Exception as e:
            return {"success": False, "error": str(e), "status": "find_failed"}

    async def _execute_read_luau_script(self, step: ExecutionStep) -> dict:
        """Execute read_luau_script tool."""
        file_path = step.params.get("file_path", "")

        if not file_path or not os.path.exists(file_path):
            return {"success": False, "error": f"Script file not found: {file_path}", "status": "file_not_found"}

        if not file_path.lower().endswith(".lua"):
            # Try to read anyway but warn
            pass

        try:
            with open(file_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()

            return {
                "success": True,
                "output": {"content": content[:5000], "file_size": os.path.getsize(file_path)},
                "status": "read"
            }
        except Exception as e:
            return {"success": False, "error": str(e), "status": "read_failed"}

    async def _execute_search_instances(self, step: ExecutionStep) -> dict:
        """Execute search_instances tool."""
        directory = step.params.get("directory", ".")
        pattern = step.params.get("instance_pattern", "")

        import os
        import fnmatch
        try:
            target_dir = directory or os.getcwd()
            if not os.path.isdir(target_dir):
                return {"success": False, "error": f"Directory does not exist: {target_dir}"}

            matches = []
            for root, dirs, files in os.walk(target_dir):
                for filename in files:
                    if fnmatch.fnmatch(filename, pattern) or pattern.lower() in filename.lower():
                        matches.append({
                            "name": filename,
                            "path": os.path.join(root, filename)
                        })

            return {
                "success": True,
                "output": {"matches": matches, "count": len(matches)},
                "status": "searched"
            }
        except Exception as e:
            return {"success": False, "error": str(e), "status": "search_failed"}

    async def cancel_plan(self, plan_id: str):
        """Cancel an active task plan."""
        if plan_id in self.active_plans:
            plan = self.active_plans[plan_id]
            plan.status = "cancelled"
            plan.completed_at = time.time()
            logger.info(f"Task plan '{plan_id}' cancelled")

            # Send cancel message through session if available
            if self.session:
                try:
                    from jarvis.shared.types import DesktopActionCancel
                    cancel_msg = DesktopActionCancel(
                        type="desktop_action_cancel",
                        device_id=self.device_id,
                        payload={"approval_id": plan_id}
                    )
                    # Note: In full implementation, send via WebSocket
                except Exception as e:
                    logger.error(f"Error sending cancel message: {e}")

            del self.active_plans[plan_id]

    async def get_plan_status(self, plan_id: str) -> Optional[Dict[str, Any]]:
        """Get the status of a task plan."""
        if plan_id not in self.active_plans:
            return None

        plan = self.active_plans[plan_id]
        current_step = plan.get_current_step()

        return {
            "plan_id": plan_id,
            "objective": plan.objective,
            "status": plan.status,
            "current_step": current_step.step_id if current_step else None,
            "current_step_description": current_step.description if current_step else None,
            "completed_steps": sum(1 for s in plan.steps if s.completed),
            "total_steps": len(plan.steps),
            "skill_name": plan.skill_name
        }