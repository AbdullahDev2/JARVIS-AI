from pydantic import BaseModel, Field
from typing import Optional, Dict, Any, Literal
import uuid
import time

# Message type literals — used in type hints for all WebSocket messages
MessageType = Literal[
    "chat_message",
    "voice_input",
    "action_request",
    "approval_response",
    "action_approval",   # cloud→desktop: notify pending approval
    "action_result",
    "system_status",
    "browser_action",
    "desktop_action_approval",  # cloud→desktop: notify pending desktop approval
    "desktop_action_result",      # cloud→desktop: deliver action result
    "desktop_action_cancel",      # cloud→desktop: cancel active action
    "memory_get",
    "memory_set",
    "stop_generation",   # desktop→cloud: stop the current AI generation
]


# ═══════════════════════════════════════════════════════════════
# Base Message Schema
# ═══════════════════════════════════════════════════════════════

class BaseMessage(BaseModel):
    """Base schema for all WebSocket messages.

    Every message sent between desktop and cloud includes:
    - type: which handler to invoke
    - trace_id: unique correlation ID for distributed tracing
    - timestamp: ISO 8601 UTC timestamp
    - device_id: connecting device identifier (from JWT)
    - payload: type-specific data payload
    """

    type: MessageType
    trace_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    timestamp: str = Field(
        default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    )
    device_id: str
    payload: Dict[str, Any] = Field(default_factory=dict)


# ═══════════════════════════════════════════════════════════════
# Chat / Conversation Messages
# ═══════════════════════════════════════════════════════════════

class ChatMessage(BaseMessage):
    """Text message in a conversation.

    Payload fields:
    - content: the message text
    - role: "user" | "assistant" | "system"
    """

    type: Literal["chat_message"] = "chat_message"
    payload: Dict[str, Any] = Field(
        default_factory=lambda: {"content": "", "role": "user"}
    )

    model_config = {"validate_by_name": True, "use_enum_values": True}


# ═══════════════════════════════════════════════════════════════
# Voice I/O Messages
# ═══════════════════════════════════════════════════════════════

class VoiceInput(BaseMessage):
    """Voice input chunk sent from desktop to cloud.

    Payload fields:
    - audio_b64: base64-encoded audio chunk (16kHz mono preferred)
    """

    type: Literal["voice_input"] = "voice_input"
    payload: Dict[str, Any] = Field(default_factory=lambda: {"audio_b64": ""})

    model_config = {"validate_by_name": True, "use_enum_values": True}


# ╕══════════════════════════════════════════════════════════════
# PC Control / Action Messages
# ════════════════════════════════════════════════════════════════

class ActionRequest(BaseMessage):
    """Request to perform a Windows desktop action.

    Risk levels (from AGENTS.md / Task 002):
    - 1 = Info (auto-approve, no UI)
    - 2 = Low (confirmation dialog)
    - 3 = Medium (confirmation + delay)
    - 4 = Critical (confirmation + 10s delay + warning)

    Payload fields:
    - action_type: e.g., "keyboard_typing", "open_app", "file_read", "browser_navigate"
    - risk_level: integer 1-4
    - details: dict with action-specific parameters (text, target_app, url, path, etc.)
    """

    type: Literal["action_request"] = "action_request"
    payload: Dict[str, Any] = Field(
        default_factory=lambda: {
            "action_type": "keyboard_typing",
            "risk_level": 1,
            "details": {"text": "", "target_app": ""},
        }
    )

    model_config = {"validate_by_name": True, "use_enum_values": True}


class ApprovalResponse(BaseMessage):
    """User approval/rejection of a pending action.

    Payload fields:
    - approval_id: identifier of the approval record in the cloud
    - status: "approved" or "rejected"
    """

    type: Literal["approval_response"] = "approval_response"
    payload: Dict[str, Any] = Field(
        default_factory=lambda: {"approval_id": "", "status": "pending"}
    )

    model_config = {"validate_by_name": True, "use_enum_values": True}


class ActionResult(BaseMessage):
    """Result of an executed action.

    Payload fields:
    - success: True/False
    - output: dict with execution results (e.g., {"notepad_launched": True, "chars_typed": 12})
    - error: optional error message if failed
    """

    type: Literal["action_result"] = "action_result"
    payload: Dict[str, Any] = Field(
        default_factory=lambda: {"success": False, "output": {}, "error": None}
    )

    model_config = {"validate_by_name": True, "use_enum_values": True}


# ═══════════════════════════════════════════════════════════════
# Approval Notification Messages
# ═══════════════════════════════════════════════════════════════

class ActionApproval(BaseMessage):
    """Cloud→desktop notification of a pending action approval.

    Sent from cloud after an action_request with risk_level > 1.
    The desktop UI shows this as a confirmation dialog and returns
    an approval_response message back to the cloud.

    Payload fields:
    - approval_id: identifier of the pending approval record
    - action_type: the action being requested
    - risk_level: integer 2-4 (info=1 is auto-approved)
    - details: dict with action-specific parameters
    - status: "pending", "approved", or "rejected"
    """

    type: Literal["action_approval"] = "action_approval"
    payload: Dict[str, Any] = Field(
        default_factory=lambda: {
            "approval_id": "",
            "action_type": "",
            "risk_level": 2,
            "details": {},
            "status": "pending",
        }
    )

    model_config = {"validate_by_name": True, "use_enum_values": True}


# ╕══════════════════════════════════════════════════════════════
# Browser Automation Messages
# ═══════════════════════════════════════════════════════════════

class BrowserAction(BaseMessage):
    """Browser automation command.

    Payload fields:
    - action: "navigate", "click", "type", "screenshot", "go_back", "go_forward"
    - url: (navigate) target URL
    - selector: (click/type) CSS selector
    - text: (type) text to input
    """

    type: Literal["browser_action"] = "browser_action"
    payload: Dict[str, Any] = Field(
        default_factory=lambda: {"action": "navigate", "url": ""}
    )

    model_config = {"validate_by_name": True, "use_enum_values": True}


# ╕══════════════════════════════════════════════════════════════
# Desktop Control Messages
# ═══════════════════════════════════════════════════════════════

class DesktopActionApproval(BaseMessage):
    """Cloud→desktop notification of a pending desktop action approval.

    Sent from cloud after an action_request with risk_level > 1.
    The desktop UI shows this as a confirmation dialog and returns
    an desktop_action_approval_response message back to the cloud.

    Payload fields:
    - approval_id: identifier of the pending approval record
    - tool: the registered tool being executed
    - risk_level: integer 2-4 (info=1 is auto-approved)
    - params: dict with tool-specific parameters
    - status: "pending", "approved", or "rejected"
    """

    type: Literal["desktop_action_approval"] = "desktop_action_approval"
    payload: Dict[str, Any] = Field(
        default_factory=lambda: {
            "approval_id": "",
            "tool": "",
            "risk_level": 2,
            "params": {},
            "status": "pending",
        }
    )

    model_config = {"validate_by_name": True, "use_enum_values": True}


class DesktopActionResult(BaseMessage):
    """Result of an executed desktop action.

    Sent from desktop to cloud after action execution.
    The cloud then relays this to the user via the UI.

    Payload fields:
    - success: True/False
    - tool: the registered tool that was executed
    - output: dict with execution results
    - error: optional error message if failed
    - trace_id: correlation ID from original request
    """

    type: Literal["desktop_action_result"] = "desktop_action_result"
    payload: Dict[str, Any] = Field(
        default_factory=lambda: {
            "success": False,
            "tool": "",
            "output": {},
            "error": None,
            "trace_id": "",
        }
    )

    model_config = {"validate_by_name": True, "use_enum_values": True}


# ╕══════════════════════════════════════════════════════════════
# Memory Messages
# ═══════════════════════════════════════════════════════════════

class MemoryGet(BaseMessage):
    """Request to retrieve a memory value.

    Payload fields:
    - key: memory key (e.g., "favorite_color", "user_preference_theme")
    """

    type: Literal["memory_get"] = "memory_get"
    payload: Dict[str, Any] = Field(default_factory=lambda: {"key": ""})

    model_config = {"validate_by_name": True, "use_enum_values": True}


class MemorySet(BaseMessage):
    """Store a key-value memory pair in the cloud.

    Payload fields:
    - key: memory key
    - value: JSON-serializable value
    """

    type: Literal["memory_set"] = "memory_set"
    payload: Dict[str, Any] = Field(
        default_factory=lambda: {"key": "", "value": {}}
    )

    model_config = {"validate_by_name": True, "use_enum_values": True}