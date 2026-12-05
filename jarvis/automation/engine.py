"""
JARVIS Proactive Automation Engine (Task 012).

Implements scheduled and recurring tasks with natural language scheduling,
timezone-aware execution, persistence, and integration with existing skills.
"""

import asyncio
import json
import logging
import os
import re
import hashlib
from datetime import datetime, timedelta, date
from typing import Dict, List, Optional, Any, Callable, Set, Tuple
from enum import Enum, auto

from jarvis.cloud.memory_store import CloudMemoryStore
from jarvis.skills import skill_registry, get_skill, list_skills
from jarvis.skills.task_planner import TaskPlanner, TaskPlan, ContextAwareStep, ExecutionStep
from jarvis.cloud.desktop import REGISTERED_TOOLS, create_desktop_session, close_desktop_session
from jarvis.shared.protocol import create_jwt, verify_jwt

logger = logging.getLogger(__name__)


class ScheduleType(Enum):
    """Types of schedules for automations."""
    ONCE = "once"
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"


class AutomationStatus(Enum):
    """Status of an automation."""
    ENABLED = "enabled"
    DISABLED = "disabled"
    PAUSED = "paused"


class ExecutionResult(Enum):
    """Result of automation execution."""
    SUCCESS = "success"
    FAILED = "failed"
    CANCELLED = "cancelled"


class Automation:
    """Represents a single automation/scheduled task."""

    def __init__(
        self,
        automation_id: str,
        name: str,
        description: str,
        schedule_type: ScheduleType,
        schedule_params: Dict[str, Any],
        skill_name: str,
        tool_name: str,
        params: Dict[str, Any],
        risk_level: int,
        created_by: str = "user",
        status: AutomationStatus = AutomationStatus.ENABLED,
    ):
        self.automation_id = automation_id
        self.name = name
        self.description = description
        self.schedule_type = schedule_type
        self.schedule_params = schedule_params
        self.skill_name = skill_name
        self.tool_name = tool_name
        self.params = params
        self.risk_level = risk_level
        self.created_by = created_by
        self.status = status
        self.created_at = datetime.now()
        self.last_executed: Optional[datetime] = None
        self.next_execution: Optional[datetime] = self._calculate_next_execution()
        self.execution_count = 0
        self.failure_count = 0
        max_failures = schedule_params.get("max_failures", 3)
        self.max_failures = max_failures if max_failures else 3
        self.enabled_since = datetime.now()
        # Unique hash for duplicate prevention
        self._execution_hash = self._compute_execution_hash()

    def _compute_execution_hash(self) -> str:
        """Compute a hash for duplicate prevention based on schedule + params."""
        content = f"{self.schedule_type.value}:{json.dumps(self.schedule_params)}:{self.tool_name}:{json.dumps(self.params)}"
        return hashlib.sha256(content.encode()).hexdigest()[:16]

    def _calculate_next_execution(self) -> Optional[datetime]:
        """Calculate the next execution time based on schedule type."""
        now = datetime.now()

        if self.schedule_type == ScheduleType.ONCE:
            exec_time = self.schedule_params.get("execute_at")
            if exec_time and exec_time > now:
                return exec_time
            return None

        elif self.schedule_type == ScheduleType.DAILY:
            # Next execution at the same time tomorrow (or today if not yet passed)
            next_time = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
            schedule_time = self.schedule_params.get("time", "09:00")
            hour, minute = map(int, schedule_time.split(":"))
            next_time = next_time.replace(hour=hour, minute=minute, second=0, microsecond=0)
            # If today's schedule already passed, use tomorrow
            if next_time <= now:
                next_time += timedelta(days=1)
            return next_time

        elif self.schedule_type == ScheduleType.WEEKLY:
            # Next execution on the same day of week at the same time
            day_map = {
                0: "monday", 1: "tuesday", 2: "wednesday", 3: "thursday",
                4: "friday", 5: "saturday", 6: "sunday"
            }
            dow = now.weekday()
            target_dow = self.schedule_params.get("day_of_week", dow)
            if isinstance(target_dow, int):
                target_dow = day_map.get(target_dow, "monday")
            elif isinstance(target_dow, str):
                target_dow = target_dow.lower()
                if target_dow not in day_map.values():
                    target_dow = "monday"

            # Find next occurrence of the target day
            days_ahead = (target_dow_value := next((k for k, v in day_map.items() if v == target_dow), 0) - dow) % 7
            if days_ahead == 0 and now.time().hour > self._get_schedule_hour() :
                days_ahead = 7
            next_time = now + timedelta(days=days_ahead)
            next_time = next_time.replace(hour=self._get_schedule_hour(), minute=self._get_schedule_minute(), second=0, microsecond=0)
            return next_time

        elif self.schedule_type == ScheduleType.MONTHLY:
            # Next execution on the same day number next month
            day = self.schedule_params.get("day", 1)
            try:
                next_month = now.replace(day=1) + timedelta(days=32)
                next_month = next_month.replace(day=1)
                next_exec = next_month.replace(day=day, hour=self._get_schedule_hour(), minute=self._get_schedule_minute(), second=0, microsecond=0)
                if next_exec <= now:
                    # Try next month
                    if next_month.month == 12:
                        next_month = next_month.replace(year=next_month.year + 1, month=1)
                    else:
                        next_month = next_month.replace(month=next_month.month + 1)
                    next_exec = next_month.replace(day=day, hour=self._get_schedule_hour(), minute=self._get_schedule_minute(), second=0, microsecond=0)
                return next_exec
            except ValueError:
                # Day doesn't exist in this month (e.g., Feb 31)
                return self._calculate_next_execution()

        return None

    def _get_schedule_hour(self) -> int:
        """Get the hour from schedule params."""
        time_str = self.schedule_params.get("time", "09:00")
        return int(time_str.split(":")[0])

    def _get_schedule_minute(self) -> int:
        """Get the minute from schedule params."""
        time_str = self.schedule_params.get("time", "09:00")
        return int(time_str.split(":")[1])

    def should_execute(self, current_time: datetime = None) -> bool:
        """Check if the automation should execute at the given time."""
        if self.status != AutomationStatus.ENABLED:
            return False

        if self.next_execution is None:
            return False

        now = current_time or datetime.now()
        return now >= self.next_execution

    def mark_executed(self, success: bool = True):
        """Mark automation as executed and calculate next run."""
        self.execution_count += 1
        self.last_executed = datetime.now()

        if success:
            self.failure_count = 0
        else:
            self.failure_count += 1
            if self.failure_count >= self.max_failures:
                self.status = AutomationStatus.DISABLED
                logger.warning(f"Automation {self.automation_id} disabled due to {self.failure_count} consecutive failures")

        # Calculate next execution
        self.next_execution = self._calculate_next_execution()

    def to_dict(self) -> Dict[str, Any]:
        """Serialize automation to dictionary for storage."""
        return {
            "automation_id": self.automation_id,
            "name": self.name,
            "description": self.description,
            "schedule_type": self.schedule_type.value,
            "schedule_params": self.schedule_params,
            "skill_name": self.skill_name,
            "tool_name": self.tool_name,
            "params": self.params,
            "risk_level": self.risk_level,
            "created_by": self.created_by,
            "status": self.status.value,
            "created_at": self.created_at.isoformat(),
            "last_executed": self.last_executed.isoformat() if self.last_executed else None,
            "next_execution": self.next_execution.isoformat() if self.next_execution else None,
            "execution_count": self.execution_count,
            "failure_count": self.failure_count,
            "max_failures": self.max_failures,
            "enabled_since": self.enabled_since.isoformat(),
            "_execution_hash": self._execution_hash,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Automation":
        """Deserialize automation from dictionary."""
        schedule_map = {
            "once": ScheduleType.ONCE,
            "daily": ScheduleType.DAILY,
            "weekly": ScheduleType.WEEKLY,
            "monthly": ScheduleType.MONTHLY,
        }
        schedule_type = schedule_map.get(data.get("schedule_type", "daily"), ScheduleType.DAILY)

        auto = cls(
            automation_id=data["automation_id"],
            name=data["name"],
            description=data["description"],
            schedule_type=schedule_type,
            schedule_params=data["schedule_params"],
            skill_name=data["skill_name"],
            tool_name=data["tool_name"],
            params=data["params"],
            risk_level=data["risk_level"],
            created_by=data.get("created_by", "user"),
            status=AutomationStatus(data.get("status", "enabled")),
        )
        auto.created_at = datetime.fromisoformat(data["created_at"]) if data.get("created_at") else datetime.now()
        auto.last_executed = datetime.fromisoformat(data["last_executed"]) if data.get("last_executed") else None
        auto.execution_count = data.get("execution_count", 0)
        auto.failure_count = data.get("failure_count", 0)
        auto.max_failures = data.get("max_failures", 3)
        auto.enabled_since = datetime.fromisoformat(data["enabled_since"]) if data.get("enabled_since") else datetime.now()
        auto._execution_hash = data.get("_execution_hash", auto._compute_execution_hash())
        auto.next_execution = datetime.fromisoformat(data["next_execution"]) if data.get("next_execution") else None
        return auto


class AutomationEngine:
    """Core engine for managing scheduled and recurring automations."""

    def __init__(self, device_id: str = "jarvis-desktop", jwt_token: str = None):
        self.device_id = device_id
        self.jwt_token = jwt_token or ""
        self.memory_store = CloudMemoryStore()
        self.active_automations: Dict[str, Automation] = {}
        self.automation_history: List[Dict[str, Any]] = []
        self.global_pause = False
        self._execution_lock: Set[str] = set()  # For duplicate prevention
        self._handlers: Dict[str, Callable] = self._register_default_handlers()

        # Load existing automations from memory store
        self._load_existing_automations()

    def _register_default_handlers(self) -> Dict[str, Callable]:
        """Register default action handlers using existing skills."""
        handlers = {}

        # File management handlers
        handlers["list_files"] = self._handle_list_files
        handlers["read_file"] = self._handle_read_file
        handlers["create_folder"] = self._handle_create_folder
        handlers["search_files"] = self._handle_search_files

        # Roblox development handlers
        handlers["find_project_files"] = self._handle_find_project_files
        handlers["read_luau_script"] = self._handle_read_luau_script

        # Web research handlers
        handlers["open_url"] = self._handle_open_url

        # Windows/desktop handlers
        handlers["open_app"] = self._handle_open_app

        # Desktop action result (no-op for presentation)
        handlers["desktop_action_result"] = self._handle_desktop_action_result

        return handlers

    def _load_existing_automations(self):
        """Load existing automations from cloud memory store."""
        try:
            automations_data = self.memory_store.get_memory(
                device_id=self.device_id,
                memory_key="automations_store"
            )
            if automations_data and "automations" in automations_data:
                for auto_data in automations_data["automations"]:
                    try:
                        automation = Automation.from_dict(auto_data)
                        self.active_automations[automation.automation_id] = automation
                        logger.info(f"Loaded automation: {automation.name}")
                    except Exception as e:
                        logger.error(f"Failed to load automation: {e}")
            else:
                # Initialize empty store structure
                self.memory_store.set_memory(
                    device_id=self.device_id,
                    memory_key="automations_store",
                    data={"automations": []}
                )
        except Exception as e:
            logger.error(f"Error loading automations: {e}")
            # Initialize empty store
            try:
                self.memory_store.set_memory(
                    device_id=self.device_id,
                    memory_key="automations_store",
                    data={"automations": []}
                )
            except Exception:
                pass

    async def create_automation(
        self,
        name: str,
        description: str,
        schedule_type: ScheduleType,
        schedule_params: Dict[str, Any],
        skill_name: str,
        tool_name: str,
        params: Dict[str, Any],
        risk_level: int,
        user_id: str = "current_user",
        require_approval: bool = True,
    ) -> Optional[Automation]:
        """Create a new automation with optional approval workflow."""
        # Check for global pause
        if self.global_pause:
            logger.warning("Automation creation blocked: global pause is active")
            return None

        # Validate schedule parameters
        if not self._validate_schedule_params(schedule_type, schedule_params):
            logger.error(f"Invalid schedule parameters for {name}")
            return None

        # Check for duplicate execution hash
        test_auto = Automation(
            automation_id=f"temp-{int(time.time()*1000)}",
            name=name,
            description=description,
            schedule_type=schedule_type,
            schedule_params=schedule_params,
            skill_name=skill_name,
            tool_name=tool_name,
            params=params,
            risk_level=risk_level,
        )
        if test_auto._execution_hash in self._execution_lock:
            logger.warning(f"Duplicate automation detected: {name}")
            return None

        # Require approval for risk level 3+ or destructive operations
        if require_approval and self.risk_needs_approval(risk_level, tool_name):
            approval = await self._request_approval(name, description, schedule_params, tool_name, params)
            if not approval:
                logger.info(f"Automation creation denied by user: {name}")
                return None

        # Create the automation
        automation_id = f"auto-{int(time.time()*1000)}"
        automation = Automation(
            automation_id=automation_id,
            name=name,
            description=description,
            schedule_type=schedule_type,
            schedule_params=schedule_params,
            skill_name=skill_name,
            tool_name=tool_name,
            params=params,
            risk_level=risk_level,
        )

        # Store the automation
        self.active_automations[automation_id] = automation
        self._execution_lock.add(automation._execution_hash)

        # Persist to cloud memory store
        await self._persist_automations()

        logger.info(f"Created automation: {name} (ID: {automation_id})")
        return automation

    def risk_needs_approval(self, risk_level: int, tool_name: str) -> bool:
        """Check if a tool/action requires approval based on risk level."""
        # Risk level 3 and 4 always need approval
        if risk_level >= 3:
            return True
        # Certain high-impact tools at lower risk also need approval
        destructive_tools = ["delete_file", "remove_folder", "terminate_process"]
        if tool_name in destructive_tools:
            return True
        return False

    async def _request_approval(
        self,
        name: str,
        description: str,
        schedule_params: Dict[str, Any],
        tool_name: str,
        params: Dict[str, Any],
    ) -> bool:
        """Request user approval for automation creation."""
        # In a full implementation, this would show a desktop dialog
        # For now, we'll log and ask for input
        print(f"\n[AUTOMATION APPROVAL REQUIRED]")
        print(f"Name: {name}")
        print(f"Description: {description}")
        print(f"Schedule: {schedule_params}")
        print(f"Tool: {tool_name}(risk level {self._get_risk_description(risk_level)})")
        print(f"Parameters: {json.dumps(params, indent=2)}")
        print("\nApprove? (y/n): ", end="")
        choice = input().strip().lower()
        return choice in ('y', 'yes', '')

    def _get_risk_description(self, risk_level: int) -> str:
        """Get human-readable risk description."""
        descriptions = {
            1: "Info (auto-approved)",
            2: "Low (confirm)",
            3: "Medium (delayed)",
            4: "Critical (10s warning)",
        }
        return descriptions.get(risk_level, f"Unknown ({risk_level})")

    def _validate_schedule_params(self, schedule_type: ScheduleType, schedule_params: Dict[str, Any]) -> bool:
        """Validate schedule parameters based on schedule type."""
        if schedule_type == ScheduleType.ONCE:
            return "execute_at" in schedule_params and schedule_params["execute_at"] is not None

        elif schedule_type == ScheduleType.DAILY:
            return "time" in schedule_params and isinstance(schedule_params["time"], str)

        elif schedule_type == ScheduleType.WEEKLY:
            return "day_of_week" in schedule_params and "time" in schedule_params

        elif schedule_type == ScheduleType.MONTHLY:
            return "day" in schedule_params and "time" in schedule_params

        return False

    async def _persist_automations(self):
        """Persist all automations to cloud memory store."""
        try:
            automations_list = [auto.to_dict() for auto in self.active_automations.values()]
            self.memory_store.set_memory(
                device_id=self.device_id,
                memory_key="automations_store",
                data={"automations": automations_list}
            )
            logger.debug(f"Persisted {len(automations_list)} automations")
        except Exception as e:
            logger.error(f"Failed to persist automations: {e}")

    async def execute_next_automations(self, current_time: datetime = None) -> List[Dict[str, Any]]:
        """Execute all automations that should run at the current time."""
        if self.global_pause:
            return []

        results = []
        now = current_time or datetime.now()

        # Get automations that should execute
        to_execute = []
        for auto in self.active_automations.values():
            if auto.should_execute(now):
                to_execute.append(auto)

        # Sort by execution priority (earliest next execution first)
        to_execute.sort(key=lambda a: a.next_execution or datetime.max)

        for automation in to_execute:
            try:
                result = await self._execute_automation(automation, now)
                results.append({
                    "automation_id": automation.automation_id,
                    "name": automation.name,
                    "status": "success" if result["success"] else "failed",
                    "output": result.get("output"),
                    "error": result.get("error"),
                    "executed_at": now.isoformat(),
                })

                # Mark as executed (calculates next run)
                automation.mark_executed(success=result["success"])

                # Update in storage
                await self._persist_automations()

                # Add to history
                self.automation_history.append(results[-1])
                # Keep history manageable (keep last 100)
                if len(self.automation_history) > 100:
                    self.automation_history = self.automation_history[-100:]

            except Exception as e:
                logger.error(f"Error executing automation {automation.automation_id}: {e}")
                results.append({
                    "automation_id": automation.automation_id,
                    "name": automation.name,
                    "status": "failed",
                    "error": str(e),
                    "executed_at": now.isoformat(),
                })
                automation.mark_executed(success=False)

        return results

    async def _execute_automation(self, automation: Automation, current_time: datetime) -> Dict[str, Any]:
        """Execute a single automation using the appropriate skill handler."""
        tool_name = automation.tool_name
        params = automation.params.copy()

        # Add execution timestamp
        params["_execution_time"] = current_time.isoformat()
        params["_automation_id"] = automation.automation_id

        # Get the handler for this tool
        handler = self._handlers.get(tool_name)

        if handler:
            try:
                result = await handler(automation, params)
                return result
            except Exception as e:
                logger.error(f"Handler error for {tool_name}: {e}")
                return {"success": False, "error": str(e)}
        else:
            # Try to use the task planner's step handlers
            # Fallback: execute through the skill system
            return await self._execute_via_skill_system(automation, params)

    async def _execute_via_skill_system(self, automation: Automation, params: Dict[str, Any]) -> Dict[str, Any]:
        """Execute automation through the skill system as a fallback."""
        try:
            # Use the task planner to execute the step
            planner = TaskPlanner(device_id=self.device_id, jwt_token=self.jwt_token)

            # Create a simple plan with one step
            step = ContextAwareStep(
                step_id="auto-1",
                description=automation.name,
                tool_name=automation.tool_name,
                params=params,
                risk_level=automation.risk_level,
                skill_name=automation.skill_name,
            )

            plan = TaskPlan(
                plan_id=f"plan-{int(time.time()*1000)}",
                objective=automation.name,
                steps=[step],
                skill_name=automation.skill_name,
            )

            # Execute the plan
            result = await planner.execute_plan(plan)
            return {"success": result.status == "completed", "output": {}}

        except Exception as e:
            logger.error(f"Skill system execution error: {e}")
            return {"success": False, "error": str(e)}

    # ── Default action handlers ──────────────────────────────────────────

    async def _handle_list_files(self, automation: Automation, params: Dict[str, Any]) -> Dict[str, Any]:
        """Handle list_files automation action."""
        directory = params.get("directory", ".")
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
            return {"success": False, "error": str(e)}

    async def _handle_read_file(self, automation: Automation, params: Dict[str, Any]) -> Dict[str, Any]:
        """Handle read_file automation action."""
        file_path = params.get("file_path", "")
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
            return {"success": False, "error": str(e)}

    async def _handle_create_folder(self, automation: Automation, params: Dict[str, Any]) -> Dict[str, Any]:
        """Handle create_folder automation action."""
        folder_name = params.get("folder_name", "")
        directory = params.get("directory", ".")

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
            return {"success": False, "error": str(e)}

    async def _handle_search_files(self, automation: Automation, params: Dict[str, Any]) -> Dict[str, Any]:
        """Handle search_files automation action."""
        pattern = params.get("pattern", "")
        directory = params.get("directory", ".")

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
            return {"success": False, "error": str(e)}

    async def _handle_find_project_files(self, automation: Automation, params: Dict[str, Any]) -> Dict[str, Any]:
        """Handle find_project_files automation action."""
        directory = params.get("directory", ".")
        pattern = params.get("pattern", "*.rbxl*")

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
            return {"success": False, "error": str(e)}

    async def _handle_read_luau_script(self, automation: Automation, params: Dict[str, Any]) -> Dict[str, Any]:
        """Handle read_luau_script automation action."""
        file_path = params.get("file_path", "")

        if not file_path or not os.path.exists(file_path):
            return {"success": False, "error": f"Script file not found: {file_path}"}

        try:
            with open(file_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()

            return {
                "success": True,
                "output": {"content": content[:5000], "file_size": os.path.getsize(file_path)},
                "status": "read"
            }
        except Exception as e:
            return {"success": False, "error": str(e)}

    async def _handle_open_url(self, automation: Automation, params: Dict[str, Any]) -> Dict[str, Any]:
        """Handle open_url automation action."""
        url = params.get("url", "")
        if not url:
            return {"success": False, "error": "No URL specified"}

        import subprocess
        try:
            if not url.startswith(("http://", "https://")):
                url = "https://" + url
            subprocess.Popen(["start", url], shell=True)
            return {
                "success": True,
                "output": {"url_opened": url},
                "status": "launched"
            }
        except Exception as e:
            return {"success": False, "error": str(e)}

    async def _handle_open_app(self, automation: Automation, params: Dict[str, Any]) -> Dict[str, Any]:
        """Handle open_app automation action."""
        app_name = params.get("app_name", "")
        if not app_name:
            return {"success": False, "error": "No application name specified"}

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
                    "output": {"app_launched": app_name},
                    "status": "launched"
                }
            except Exception as e:
                return {"success": False, "error": str(e)}
        else:
            return {"success": False, "error": f"Application '{app_name}' not recognized"}

    async def _handle_desktop_action_result(self, automation: Automation, params: Dict[str, Any]) -> Dict[str, Any]:
        """Handle desktop_action_result - just mark as complete, result presented to user."""
        return {
            "success": True,
            "output": {"message": "Automation step completed"},
            "status": "completed"
        }

    # ── Automation management methods ────────────────────────────────────

    async def list_automations(self) -> List[Dict[str, Any]]:
        """List all automations with their current status."""
        return [auto.to_dict() for auto in self.active_automations.values()]

    async def get_automation(self, automation_id: str) -> Optional[Automation]:
        """Get a specific automation by ID."""
        return self.active_automations.get(automation_id)

    async def update_automation(
        self,
        automation_id: str,
        name: str = None,
        description: str = None,
        schedule_type: ScheduleType = None,
        schedule_params: Dict[str, Any] = None,
        skill_name: str = None,
        tool_name: str = None,
        params: Dict[str, Any] = None,
        risk_level: int = None,
        status: AutomationStatus = None,
    ) -> bool:
        """Update an existing automation."""
        automation = self.active_automations.get(automation_id)
        if not automation:
            logger.warning(f"Automation not found: {automation_id}")
            return False

        if name is not None:
            automation.name = name
        if description is not None:
            automation.description = description
        if schedule_type is not None:
            automation.schedule_type = schedule_type
        if schedule_params is not None:
            if not self._validate_schedule_params(schedule_type or automation.schedule_type, schedule_params):
                logger.error(f"Invalid schedule parameters")
                return False
            automation.schedule_params = schedule_params
        if skill_name is not None:
            automation.skill_name = skill_name
        if tool_name is not None:
            automation.tool_name = tool_name
        if params is not None:
            automation.params = params
        if risk_level is not None:
            automation.risk_level = risk_level
        if status is not None:
            automation.status = status

        # Recalculate next execution if schedule changed
        automation.next_execution = automation._calculate_next_execution()

        # Persist changes
        await self._persist_automations()

        logger.info(f"Updated automation: {automation.name} (ID: {automation_id})")
        return True

    async def delete_automation(self, automation_id: str) -> bool:
        """Delete an automation."""
        automation = self.active_automations.pop(automation_id, None)
        if automation:
            # Persist changes
            await self._persist_automations()
            logger.info(f"Deleted automation: {automation.name} (ID: {automation_id})")
            return True
        logger.warning(f"Automation not found for deletion: {automation_id}")
        return False

    async def pause_automation(self, automation_id: str) -> bool:
        """Pause an automation."""
        automation = self.active_automations.get(automation_id)
        if automation:
            automation.status = AutomationStatus.PAUSED
            await self._persist_automations()
            logger.info(f"Paused automation: {automation.name}")
            return True
        return False

    async def resume_automation(self, automation_id: str) -> bool:
        """Resume a paused automation."""
        automation = self.active_automations.get(automation_id)
        if automation:
            automation.status = AutomationStatus.ENABLED
            automation.next_execution = automation._calculate_next_execution()
            await self._persist_automations()
            logger.info(f"Resumed automation: {automation.name}")
            return True
        return False

    async def cancel_execution(self, automation_id: str) -> bool:
        """Cancel a currently running automation execution."""
        # Mark as cancelled and prevent further executions until resumed
        automation = self.active_automations.get(automation_id)
        if automation:
            automation.status = AutomationStatus.DISABLED
            await self._persist_automations()
            logger.info(f"Cancelled automation: {automation.name}")
            return True
        return False

    def set_global_pause(self, paused: bool):
        """Set global pause switch for all automations."""
        self.global_pause = paused
        logger.info(f"Global pause {'enabled' if paused else 'disabled'}")

    async def get_automation_status(self, automation_id: str) -> Optional[Dict[str, Any]]:
        """Get status of a specific automation."""
        automation = self.active_automations.get(automation_id)
        if not automation:
            return None

        return {
            "automation_id": automation.automation_id,
            "name": automation.name,
            "status": automation.status.value,
            "schedule_type": automation.schedule_type.value,
            "next_execution": automation.next_execution.isoformat() if automation.next_execution else None,
            "last_executed": automation.last_executed.isoformat() if automation.last_executed else None,
            "execution_count": automation.execution_count,
            "failure_count": automation.failure_count,
            "skill_name": automation.skill_name,
            "tool_name": automation.tool_name,
        }

    async def get_execution_history(self, automation_id: str = None, limit: int = 50) -> List[Dict[str, Any]]:
        """Get execution history for an automation or all automations."""
        if automation_id:
            # Filter history for specific automation
            filtered = [h for h in self.automation_history if h.get("automation_id") == automation_id]
            return filtered[-limit:] if limit else filtered
        return self.automation_history[-limit:] if limit else self.automation_history


# ── Natural Language Scheduling Parser ──────────────────────────────────

class SchedulingParser:
    """Parses natural language scheduling requests into structured schedules."""

    # Day mappings
    DAY_MAP = {
        "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
        "friday": 4, "saturday": 5, "sunday": 6,
        "mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6
    }

    # Month mappings for "every X months"
    MONTH_MAP = {
        "january": 1, "february": 2, "march": 3, "april": 4,
        "may": 5, "june": 6, "july": 7, "august": 8,
        "september": 9, "october": 10, "november": 11, "december": 12
    }

    @classmethod
    def parse(cls, request: str) -> Optional[Dict[str, Any]]:
        """Parse a natural language scheduling request.

        Returns a dict with schedule_type, schedule_params, or None if unparseable.
        """
        request_lower = request.lower().strip()

        # Pattern: "Every morning, summarize my important tasks"
        if any(kw in request_lower for kw in ["every morning", "each morning"]):
            return cls._parse_daily_morning()

        # Pattern: "Every evening, check my project folder"
        if any(kw in request_lower for kw in ["every evening", "each evening"]):
            return cls._parse_daily_evening()

        # Pattern: "Every Sunday, give me a weekly development summary"
        if any(kw in request_lower for kw in ["every sunday", "every saturday", "every friday"]):
            day_kw = next((kw for kw in ["sunday", "saturday", "friday", "thursday", "wednesday", "tuesday", "monday"] if kw in request_lower), None)
            if day_kw:
                return cls._parse_weekly(day_kw)

        # Pattern: "Remind me tomorrow at 9 AM to work on Roblox"
        if "tomorrow" in request_lower and "at" in request_lower:
            return cls._parse_once_with_time(request_lower)

        # Pattern: "Check my project folder every evening for new files"
        if "every evening" in request_lower or "each evening" in request_lower:
            return cls._parse_daily_evening()

        # Pattern: "Every day at 7 AM, prepare a summary"
        if any(kw in request_lower for kw in ["every day", "daily"]):
            return cls._parse_daily_generic(request_lower)

        # Pattern: "Remind me at [time] on [date] to [task]"
        if "at" in request_lower:
            return cls._parse_specific_date_time(request_lower)

        # Default: try to parse as "every [interval]"
        return cls._parse_every_pattern(request_lower)

    @classmethod
    def _parse_daily_morning(cls) -> Dict[str, Any]:
        """Parse 'every morning' type requests."""
        return {
            "schedule_type": "daily",
            "schedule_params": {
                "time": "09:00",
                "interval": "daily"
            }
        }

    @classmethod
    def _parse_daily_evening(cls) -> Dict[str, Any]:
        """Parse 'every evening' type requests."""
        return {
            "schedule_type": "daily",
            "schedule_params": {
                "time": "18:00",
                "interval": "daily"
            }
        }

    @classmethod
    def _parse_weekly(cls, day: str) -> Dict[str, Any]:
        """Parse 'every Sunday/Saturday' type requests."""
        day_lower = day.lower()
        day_num = cls.DAY_MAP.get(day_lower, 0)
        # Default time to 10:00 AM
        return {
            "schedule_type": "weekly",
            "schedule_params": {
                "day_of_week": day_num,
                "time": "10:00",
                "interval": "weekly"
            }
        }

    @classmethod
    def _parse_once_with_time(cls, request: str) -> Dict[str, Any]:
        """Parse 'remind me tomorrow at 9 AM' type requests."""
        # Extract time
        time_match = re.search(r'at\s+(\d+:\d+)(?:\s*(am|pm))?', request, re.IGNORECASE)
        if not time_match:
            return None

        time_str = time_match.group(1)
        ampm = time_match.group(2)

        # Parse to 24-hour format
        if ":" in time_str:
            hour, minute = map(int, time_str.split(":"))
        else:
            hour = int(time_str)
            minute = 0

        if ampm and ampm.lower() == "pm" and hour != 12:
            hour += 12
        elif ampm and ampm.lower() == "am" and hour == 12:
            hour = 0

        # Tomorrow's date
        from datetime import datetime, timedelta
        execute_at = datetime.now() + timedelta(days=1)
        execute_at = execute_at.replace(hour=hour, minute=minute, second=0, microsecond=0)

        return {
            "schedule_type": "once",
            "schedule_params": {
                "execute_at": execute_at
            }
        }

    @classmethod
    def _parse_daily_generic(cls, request: str) -> Dict[str, Any]:
        """Parse generic 'every day' requests with time."""
        # Try to extract time
        time_match = re.search(r'at\s+(\d+:\d+)(?:\s*(am|pm))?', request, re.IGNORECASE)
        if time_match:
            time_str = time_match.group(1)
        else:
            time_str = "09:00"

        return {
            "schedule_type": "daily",
            "schedule_params": {
                "time": time_str
            }
        }

    @classmethod
    def _parse_specific_date_time(cls, request: str) -> Dict[str, Any]:
        """Parse specific date/time requests like 'at 3 PM on Friday'."""
        # Extract time
        time_match = re.search(r'at\s+(\d+:\d+)(?:\s*(am|pm))?', request, re.IGNORECASE)
        # Extract day
        day_match = re.search(r'on\s+(monday|tuesday|wednesday|thursday|friday|saturday|sunday)(?:day)?', request, re.IGNORECASE)

        if not time_match:
            return None

        time_str = time_match.group(1)
        ampm = time_match.group(2)

        # Parse time to 24-hour
        if ":" in time_str:
            hour, minute = map(int, time_str.split(":"))
        else:
            hour = int(time_str)
            minute = 0

        if ampm and ampm.lower() == "pm" and hour != 12:
            hour += 12
        elif ampm and ampm.lower() == "am" and hour == 12:
            hour = 0

        # Determine the date
        from datetime import datetime, timedelta
        today = datetime.now()

        day_num = cls.DAY_MAP.get(day_match.group(1).lower() if day_match else None, today.weekday())

        # Calculate days until target day
        days_ahead = (day_num - today.weekday()) % 7
        if days_ahead == 0 and (hour < today.hour or (hour == today.hour and minute < today.minute)):
            days_ahead = 7  # Next week

        execute_at = today + timedelta(days=days_ahead)
        execute_at = execute_at.replace(hour=hour, minute=minute, second=0, microsecond=0)

        return {
            "schedule_type": "once",
            "schedule_params": {
                "execute_at": execute_at
            }
        }

    @classmethod
    def _parse_every_pattern(cls, request: str) -> Optional[Dict[str, Any]]:
        """Parse 'every X [interval]' patterns."""
        # "every 2 hours"
        match = re.search(r'every\s+(\d+)\s+(hour|hours|day|days|week|weeks|month|months)', request, re.IGNORECASE)
        if match:
            quantity = int(match.group(1))
            interval = match.group(2).lower()

            interval_map = {
                "hour": "hourly",
                "hours": "hourly",
                "day": "daily",
                "days": "daily",
                "week": "weekly",
                "weeks": "weekly",
                "month": "monthly",
                "months": "monthly",
            }

            return {
                "schedule_type": interval_map.get(interval, "daily"),
                "schedule_params": {
                    "interval": interval,
                    "frequency": quantity
                }
            }

        # "every day at 9 AM"
        match = re.search(r'every\s+day\s+at\s+(\d+:\d+)(?:\s*(am|pm))?', request, re.IGNORECASE)
        if match:
            time_str = match.group(1)
            ampm = match.group(2)
            return {
                "schedule_type": "daily",
                "schedule_params": {
                    "time": time_str
                }
            }

        return None


# ── Notification System ────────────────────────────────────────────────

class NotificationCenter:
    """Simple notification center for automation events."""

    def __init__(self):
        self.notification_history: List[Dict[str, Any]] = []
        self.max_history = 100

    async def send_notification(
        self,
        title: str,
        message: str,
        automation_id: str = None,
        priority: str = "normal",
        sound: bool = True,
    ) -> Dict[str, Any]:
        """Send a notification."""
        notification = {
            "id": f"notif-{int(time.time()*1000)}",
            "title": title,
            "message": message,
            "timestamp": datetime.now().isoformat(),
            "automation_id": automation_id,
            "priority": priority,
            "sound": sound,
        }

        self.notification_history.append(notification)
        if len(self.notification_history) > self.max_history:
            self.notification_history = self.notification_history[-self.max_history:]

        # In a full implementation, this would send to the desktop notification system
        # For now, we'll just log it
        logger.info(f"Notification sent: [{priority}] {title}: {message}")

        return notification

    async def send_automation_started(self, automation: Automation) -> Dict[str, Any]:
        """Send notification when automation starts."""
        return await self.send_notification(
            title="Automation Starting",
            message=f"Starting: {automation.name}",
            automation_id=automation.automation_id,
            priority="normal",
        )

    async def send_automation_completed(self, automation: Automation, success: bool, output: dict = None, error: str = None) -> Dict[str, Any]:
        """Send notification when automation completes."""
        if success:
            title = "Automation Completed"
            message = f"Completed: {automation.name}"
            if output:
                message += f"\nResult: {str(output)[:200]}"
        else:
            title = "Automation Failed"
            message = f"Failed: {automation.name}"
            if error:
                message += f"\nError: {error[:200]}"

        return await self.send_notification(
            title=title,
            message=message,
            automation_id=automation.automation_id,
            priority="high" if not success else "normal",
        )

    async def send_upcoming_reminder(self, automation: Automation) -> Dict[str, Any]:
        """Send reminder about upcoming automation execution."""
        return await self.send_notification(
            title="Upcoming Automation",
            message=f"Starting soon: {automation.name}\nat {automation.next_execution.strftime('%Y-%m-%d %H:%M') if automation.next_execution else 'unknown time'}",
            automation_id=automation.automation_id,
            priority="low",
        )

    def get_notification_history(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Get notification history."""
        return self.notification_history[-limit:] if limit else self.notification_history


# Singleton instances
_engine_instance = None
_notification_center = None


def get_automation_engine(device_id: str = "jarvis-desktop", jwt_token: str = None) -> AutomationEngine:
    """Get the global automation engine instance."""
    global _engine_instance
    if _engine_instance is None:
        _engine_instance = AutomationEngine(device_id=device_id, jwt_token=jwt_token)
    return _engine_instance


def get_notification_center() -> NotificationCenter:
    """Get the global notification center instance."""
    global _notification_center
    if _notification_center is None:
        _notification_center = NotificationCenter()
    return _notification_center