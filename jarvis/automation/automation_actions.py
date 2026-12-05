"""
JARVIS Automation Actions (Task 012).

Executes automations through the existing TaskPlanner pipeline and registered skills.
Integrates with the 4-risk approval workflow from Task 011.
"""

import asyncio
import json
import logging
from typing import Dict, List, Optional, Any

from jarvis.skills.task_planner import TaskPlanner, ContextAwareStep, TaskPlan, ExecutionStep
from jarvis.automation.engine import Automation, AutomationStatus, ScheduleType
from jarvis.automation.scheduler import NaturalLanguageParser, ScheduleType as ScheduleEnum
from jarvis.cloud.desktop import REGISTERED_TOOLS, create_desktop_session, close_desktop_session
from jarvis.shared.protocol import create_jwt, verify_jwt

logger = logging.getLogger(__name__)


class AutomationActions:
    """Handles execution of automations using existing skill infrastructure."""

    def __init__(self, device_id: str = "jarvis-desktop", jwt_token: str = None):
        self.device_id = device_id
        self.jwt_token = jwt_token or ""
        self.planner = TaskPlanner(device_id=device_id, jwt_token=jwt_token)
        self._execution_in_progress: Set[str] = set()

    async def execute_automation(self, automation: Automation) -> Dict[str, Any]:
        """Execute a single automation through the TaskPlanner pipeline.

        Maps automation params to registered tool calls and handles
        the approval workflow based on risk level.
        """
        automation_id = automation.automation_id
        tool_name = automation.tool_name
        params = automation.params.copy()
        risk_level = automation.risk_level

        # Add execution context
        params["_automation_id"] = automation_id
        params["_execution_start"] = datetime.now().isoformat()

        # Check if already executing
        if automation_id in self._execution_in_progress:
            return {
                "success": False,
                "error": f"Automation {automation_id} already in progress"
            }

        self._execution_in_progress.add(automation_id)

        try:
            # Handle approval workflow based on risk level
            if risk_level >= 3:
                # Risk level 3+ requires explicit approval (10s warning + confirmation)
                approved = await self._request_approval_for_automation(automation)
                if not approved:
                    automation.status = AutomationStatus.DISABLED
                    return {
                        "success": False,
                        "error": "Automation creation denied by user approval"
                    }

            elif risk_level == 2:
                # Risk level 2: auto-approve in demo mode, would show dialog in full UI
                # For now, auto-approve (demo mode behavior)
                pass

            # Risk level 1: auto-approved, no UI needed

            # Execute through the task planner
            step = ContextAwareStep(
                step_id=f"auto-{automation_id}",
                description=automation.name,
                tool_name=tool_name,
                params=params,
                risk_level=risk_level,
                skill_name=automation.skill_name,
                depends_on=None,
                result_dependencies=None,
                context_summary=f"Automation execution: {automation.name}",
            )

            plan = TaskPlan(
                plan_id=f"plan-{automation_id}",
                objective=automation.name,
                steps=[step],
                skill_name=automation.skill_name,
            )

            # Execute the plan
            result = await self.planner.execute_plan(plan)

            # Store execution result in automation store
            from jarvis.automation.automation_store import AutomationStore
            store = AutomationStore(device_id=self.device_id, jwt_token=self.jwt_token)
            await store.update_execution_result(
                automation_id=automation_id,
                success=result.status == "completed",
                output=result.results if hasattr(result, 'results') else {},
                error=result.error_message if hasattr(result, 'error_message') else None
            )

            # Mark automation executed
            automation.mark_executed(success=result.status == "completed")

            return {
                "success": result.status == "completed",
                "output": result.results if hasattr(result, 'results') else {},
                "error": result.error_message if hasattr(result, 'error_message') else None,
                "execution_time": result.execution_time if hasattr(result, 'execution_time') else None,
            }

        except Exception as e:
            logger.error(f"Error executing automation {automation_id}: {e}")

            # Store failure result
            try:
                from jarvis.automation.automation_store import AutomationStore
                store = AutomationStore(device_id=self.device_id, jwt_token=self.jwt_token)
                await store.update_execution_result(
                    automation_id=automation_id,
                    success=False,
                    error=str(e)
                )
            except Exception:
                pass

            # Mark as failed
            try:
                automation = await self._get_automation_ref(automation.automation_id)
                if automation:
                    automation.mark_executed(success=False)
            except Exception:
                pass

            return {
                "success": False,
                "error": str(e),
            }
        finally:
            self._execution_in_progress.discard(automation_id)

    async def _request_approval_for_automation(self, automation: Automation) -> bool:
        """Request user approval for risk level 3+ automation."""
        # In a full implementation, this shows a desktop dialog
        # For now, we log and ask for input
        print(f"\n[AUTOMATION APPROVAL REQUIRED - Risk Level {automation.risk_level}]")
        print(f"Name: {automation.name}")
        print(f"Description: {automation.description}")
        print(f"Tool: {automation.tool_name}")
        print(f"Parameters: {json.dumps(automation.params, indent=2)}")
        print("\nApprove? (y/n/auto): ", end="")
        choice = input().strip().lower()
        return choice in ('y', 'yes', 'auto', '')

    async def _get_automation_ref(self, automation_id: str) -> Optional[Automation]:
        """Get automation reference from the engine."""
        from jarvis.automation.engine import get_automation_engine
        engine = get_automation_engine(device_id=self.device_id, jwt_token=self.jwt_token)
        return engine.active_automations.get(automation_id)

    async def create_automation_from_natural_language(
        self,
        request: str,
        name: str,
        description: str,
        skill_name: str,
        risk_level: int = 2,
    ) -> Optional[Automation]:
        """Create an automation from a natural language scheduling request.

        Parses the request, generates the appropriate schedule, and creates
        an Automation object ready for persistence and execution.
        """
        # Parse the natural language request
        parsed = NaturalLanguageParser.parse(request)
        if not parsed:
            logger.error(f"Failed to parse scheduling request: {request}")
            return None

        schedule_type = ScheduleType(parsed["schedule_type"])
        schedule_params = parsed["schedule_params"]

        # Determine tool_name and params based on skill
        tool_name, tool_params = self._map_skill_to_tool(skill_name, schedule_params)

        # Create the automation
        automation_id = f"auto-{int(__import__('time').time() * 1000)}"
        automation = Automation(
            automation_id=automation_id,
            name=name,
            description=description,
            schedule_type=schedule_type,
            schedule_params=schedule_params,
            skill_name=skill_name,
            tool_name=tool_name,
            params=tool_params,
            risk_level=risk_level,
        )

        return automation

    def _map_skill_to_tool(self, skill_name: str, schedule_params: Dict[str, Any]) -> tuple:
        """Map a skill name and schedule params to a tool name and parameters.

        Uses the registered skill tools from the skill registry.
        """
        from jarvis.skills import skill_registry

        skill = skill_registry.get(skill_name)
        if not skill:
            # Default mappings based on skill name
            return self._default_skill_mapping(skill_name, schedule_params)

        tools = skill.tools

        # Map based on common patterns
        if "open_url" in tools and schedule_params.get("url"):
            return "open_url", {"url": schedule_params["url"]}
        elif "find_project_files" in tools and schedule_params.get("pattern"):
            return "find_project_files", {"pattern": schedule_params.get("pattern", "*.rbxl*")}
        elif "read_file" in tools and schedule_params.get("file_path"):
            return "read_file", {"file_path": schedule_params["file_path"]}
        elif "list_files" in tools:
            return "list_files", {"directory": schedule_params.get("directory", ".")}
        elif "search_files" in tools and schedule_params.get("pattern"):
            return "search_files", {"pattern": schedule_params["pattern"], "directory": schedule_params.get("directory", ".")}
        elif "open_app" in tools and schedule_params.get("app_name"):
            return "open_app", {"app_name": schedule_params["app_name"]}
        else:
            # Default: use first available tool with relevant params
            return self._default_skill_mapping(skill_name, schedule_params)

    @staticmethod
    def _default_skill_mapping(skill_name: str, schedule_params: Dict[str, Any]) -> tuple:
        """Default mapping for unknown skill/param combinations."""
        mappings = {
            "web_research": ("open_url", {"url": schedule_params.get("search_query", "Roblox developer documentation")}),
            "file_assistant": ("list_files", {"directory": schedule_params.get("directory", ".")}),
            "windows_assistant": ("open_app", {"app_name": schedule_params.get("app_name", "notepad")}),
            "roblox_development": ("find_project_files", {"pattern": schedule_params.get("pattern", "*.rbxl*")}),
        }
        return mappings.get(skill_name, ("open_url", {"url": "https://example.com"}))


# ── Global automation manager ────────────────────────────────────────────

class AutomationManager:
    """High-level manager for automation lifecycle."""

    def __init__(self, device_id: str = "jarvis-desktop", jwt_token: str = None):
        self.device_id = device_id
        self.jwt_token = jwt_token or ""
        self.engine = None  # Set externally
        self.actions = AutomationActions(device_id=device_id, jwt_token=jwt_token)
        self._initialized = False

    async def initialize(self):
        """Initialize the automation manager."""
        if self._initialized:
            return

        self.engine = get_automation_engine(device_id=self.device_id, jwt_token=self.jwt_token)
        self._initialized = True
        logger.info("Automation manager initialized")

    async def create_from_request(
        self,
        request: str,
        name: str,
        description: str,
        skill_name: str,
        risk_level: int = 2,
        require_approval: bool = True,
    ) -> Optional[Automation]:
        """Create an automation from a natural language scheduling request.

        Full workflow: parse → create → approve → persist → ready for execution.
        """
        # Step 1: Parse the natural language request
        automation = await self.actions.create_automation_from_natural_language(
            request, name, description, skill_name, risk_level
        )
        if not automation:
            return None

        # Step 2: Check for global pause
        if self.engine and self.engine.global_pause:
            logger.warning("Automation creation blocked: global pause is active")
            return None

        # Step 3: Require approval for risk level 3+
        if require_approval and self.actions.risk_needs_approval(risk_level, automation.tool_name):
            approved = await self.actions._request_approval_for_automation(automation)
            if not approved:
                logger.info(f"Automation denied by user: {name}")
                return None

        # Step 4: Persist to store
        if self.engine:
            from jarvis.automation.automation_store import AutomationStore
            store = AutomationStore(device_id=self.device_id, jwt_token=self.jwt_token)
            await store.create_automation(automation)

        logger.info(f"Created automation from request: {name}")
        return automation