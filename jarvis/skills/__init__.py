"""
JARVIS Skills System.

Modular skill architecture that allows JARVIS to complete multi-step tasks
using existing capabilities. Each skill encapsulates a set of related tools
and provides a schema for task planning and execution.

Skills are registered against the registered-tool allowlist from cloud/desktop.py
and execute through the DesktopSession infrastructure with proper approval workflows.
"""

from typing import Dict, List, Optional, Any, Callable
from dataclasses import dataclass, field

# Skill metadata and registration
@dataclass
class SkillSchema:
    """Schema describing a registered skill."""
    name: str
    description: str
    tools: List[str]  # Registered tool names this skill uses
    risk_level: int  # Highest risk level among its tools
    parameters: Dict[str, Any] = field(default_factory=dict)
    handler: Optional[Callable] = None  # Optional custom handler function

# Skill registry - maps skill names to schemas
skill_registry: Dict[str, SkillSchema] = {}

def register_skill(skill_name: str, description: str, tools: List[str], risk_level: int, parameters: Dict[str, Any] = None) -> SkillSchema:
    """Register a new skill in the system."""
    schema = SkillSchema(
        name=skill_name,
        description=description,
        tools=tools,
        risk_level=risk_level,
        parameters=parameters or {}
    )
    skill_registry[skill_name] = schema
    return schema

def get_skill(name: str) -> Optional[SkillSchema]:
    """Retrieve a skill by name from the registry."""
    return skill_registry.get(name)

def list_skills() -> List[SkillSchema]:
    """List all registered skills."""
    return list(skill_registry.values())

# Pre-register the four initial skills for Task 010
# Web Research skill uses browser automation and URL tools
register_skill(
    name="web_research",
    description="Research web information using browser automation",
    tools=["open_url", "screenshot", "browser_action"],
    risk_level=1,
    parameters={
        "search_query": {"type": "string", "description": "Search query or URL to navigate to"},
        "max_results": {"type": "integer", "description": "Maximum number of results to return", "default": 5}
    }
)

# File Assistant skill uses file management tools
register_skill(
    name="file_assistant",
    description="File management operations (read, search, create, organize files)",
    tools=["list_files", "read_file", "search_files", "create_folder", "find_project_files"],
    risk_level=2,
    parameters={
        "directory": {"type": "string", "description": "Working directory path", "default": "."},
        "pattern": {"type": "string", "description": "File pattern or search query"},
        "folder_name": {"type": "string", "description": "Name of folder to create"}
    }
)

# Windows Assistant skill uses desktop control tools
register_skill(
    name="windows_assistant",
    description="Windows desktop operations (open apps, type, control UI)",
    tools=["open_app", "close_app", "switch_app", "type_text", "press_key", "scroll", "click_coordinate"],
    risk_level=2,
    parameters={
        "action_type": {"type": "string", "description": "Specific desktop action to perform"},
        "target": {"type": "string", "description": "Target application, file, or URL"},
        "details": {"type": "dict", "description": "Additional action-specific parameters"}
    }
)

# Roblox Development Assistant skill uses Roblox development tools
register_skill(
    name="roblox_development",
    description="Roblox Studio operations (open projects, read scripts, search instances)",
    tools=["open_roblox_studio", "open_roblox_project", "find_project_files", "read_luau_script", "search_instances"],
    risk_level=2,
    parameters={
        "action": {"type": "string", "description": "Roblox action to perform"},
        "project_path": {"type": "string", "description": "Path to .rbxl(x) project"},
        "script_path": {"type": "string", "description": "Path to .lua script file"},
        "instance_pattern": {"type": "string", "description": "Instance name pattern to search for"}
    }
)

print(f"Skills system initialized with {len(skill_registry)} registered skills")
for name, schema in skill_registry.items():
    print(f"  - {name}: {schema.description} (risk {schema.risk_level}, tools: {', '.join(schema.tools)})")