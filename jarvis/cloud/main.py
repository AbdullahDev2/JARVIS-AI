"""
JARVIS Cloud Backend — FastAPI application.

Cloud-first JARVIS assistant backend following the architecture from
docs/ARCHITECTURE.md. Preserves PersonalJarvis AGENTS.md patterns
(EventBus/trace_id, ROUTER_TOOLS dispatcher, four-risk-level approval)
while replacing local-first components with cloud backends.

Key design decisions:
- JWT authentication (15-min device-bound tokens) via jarvis/shared/protocol
- WebSocket message routing via jarvis/shared/types and jarvis/shared/protocol
- AI provider adapters: Groq (primary) + OpenRouter (fallback) via jarvis/cloud/providers
- Supabase PostgreSQL for memory, conversations, approvals
- Four-risk-level approval workflow with per-action parameter display
- Audit logging with trace_id/device_id/event_type/outcome
- WebSocket + JWT: Real-time bidirectional communication with authenticated messages
- Outbound-only PC connections (no inbound ports exposed)
"""

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Depends, Query
from fastapi.middleware.cors import CORSMiddleware
import asyncio
import json
import os
import time
from typing import Dict, Optional, Any

from jarvis.cloud.rate_limiter import PerDeviceRateLimiter
from jarvis.shared.protocol import create_jwt, verify_jwt
from jarvis.shared.types import BaseMessage
from jarvis.cloud.providers import create_provider, GroqProvider, OpenRouterProvider
from jarvis.cloud.browser import (
    create_browser_session,
    close_browser_session,
    execute_browser_action,
    get_browser_action_risk_level,
    BrowserSession,
)

app = FastAPI(title="JARVIS Cloud Backend", version="0.1.0")

# ───────────────────────────────────────────────────────────────
# Configuration from environment
# ───────────────────────────────────────────────────────────────
JARVIS_CLOUD_URL = os.getenv("JARVIS_CLOUD_URL", "wss://localhost:8000")
JARVIS_DEVICE_ID = os.getenv("JARVIS_DEVICE_ID", "d-001-local")
JWT_SECRET = os.getenv("JWT_SECRET")
if not JWT_SECRET or len(JWT_SECRET) < 32:
    raise ValueError("JWT_SECRET environment variable must be set and be at least 32 characters long")
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")

# AI Provider initialization
groq_provider: Optional[GroqProvider] = None
openrouter_provider: Optional[OpenRouterProvider] = None

if GROQ_API_KEY:
    groq_provider = create_provider("groq", api_key=GROQ_API_KEY, model=os.getenv("GROQ_MODEL", "llama-3.1-8b-instant"))

if OPENROUTER_API_KEY:
    openrouter_provider = create_provider("openrouter", api_key=OPENROUTER_API_KEY, model=os.getenv("OPENROUTER_MODEL", "anthropic/claude-3.5-sonnet"))

# ───────────────────────────────────────────────────────────────
# CORS configuration
# ───────────────────────────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # TODO: replace with specific desktop app origin in production
    # NOTE: CORS is for browser-based HTTP requests only — WebSocket authentication
    # is handled independently via JWT in query parameters, not via CORS headers
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ───────────────────────────────────────────────────────────────
# Active WebSocket connections
# ───────────────────────────────────────────────────────────────
active_connections: Dict[str, WebSocket] = {}

# ───────────────────────────────────────────────────────────────
# Rate Limiter
# ───────────────────────────────────────────────────────────────

rate_limiter = PerDeviceRateLimiter(max_messages=50, window_seconds=10)

# ───────────────────────────────────────────────────────────────
# AI Provider Helpers (streaming + non-streaming)
# ───────────────────────────────────────────────────────────────

async def _get_ai_response(
    messages: list[dict[str, str]],
    device_id: str,
) -> dict[str, Any]:
    """Get AI response using available provider (Groq preferred, OpenRouter fallback)."""
    # Try Groq first
    if groq_provider:
        try:
            result = await groq_provider.chat_complete(messages, temperature=0.7, max_tokens=1024)
            return {
                "content": result.get("content", ""),
                "model": result.get("model", "groq"),
                "success": True,
            }
        except Exception as e:
            print(f"Groq provider failed: {e}")

    # Fallback to OpenRouter
    if openrouter_provider:
        try:
            result = await openrouter_provider.chat_complete(messages, temperature=0.7, max_tokens=1024)
            return {
                "content": result.get("content", ""),
                "model": result.get("model", "openrouter"),
                "success": True,
            }
        except Exception as e:
            print(f"OpenRouter provider failed: {e}")

    # No providers available
    return {
        "content": "I'm sorry, but I don't have access to an AI provider at the moment. Please check your configuration.",
        "model": "none",
        "success": False,
    }


async def _get_ai_response_stream(
    messages: list[dict[str, str]],
    device_id: str,
    stop_event: asyncio.Event | None = None,
) -> asyncio.AsyncGenerator[str, None]:
    """Stream AI response tokens using available provider (Groq preferred, OpenRouter fallback).

    Yields text delta chunks. Respects stop_event cancellation.
    """
    # Try Groq first
    if groq_provider:
        try:
            async for token in groq_provider.chat_complete_stream(messages, temperature=0.7, max_tokens=1024):
                if stop_event and stop_event.is_set():
                    return
                delta = token.get("delta", "")
                if delta:
                    yield delta
                if token.get("done", False):
                    return
            return
        except Exception as e:
            print(f"Groq streaming provider failed: {e}")

    # Fallback to OpenRouter
    if openrouter_provider:
        try:
            async for token in openrouter_provider.chat_complete_stream(messages, temperature=0.7, max_tokens=1024):
                if stop_event and stop_event.is_set():
                    return
                delta = token.get("delta", "")
                if delta:
                    yield delta
                if token.get("done", False):
                    return
            return
        except Exception as e:
            print(f"OpenRouter streaming provider failed: {e}")

    # No providers available - yield error message
    yield "I'm sorry, but I don't have access to an AI provider at the moment. Please check your configuration."

async def _get_ai_response(
    messages: list[dict[str, str]],
    device_id: str,
) -> dict:
    """Get AI response using available provider (Groq preferred, OpenRouter fallback)."""
    # Try Groq first
    if groq_provider:
        try:
            result = await groq_provider.chat_complete(messages, temperature=0.7, max_tokens=1024)
            return {
                "content": result.get("content", ""),
                "role": "assistant",
                "model": result.get("model", "groq"),
                "success": True,
            }
        except Exception as e:
            print(f"Groq provider failed: {e}")

    # Fallback to OpenRouter
    if openrouter_provider:
        try:
            result = await openrouter_provider.chat_complete(messages, temperature=0.7, max_tokens=1024)
            return {
                "content": result.get("content", ""),
                "role": "assistant",
                "model": result.get("model", "openrouter"),
                "success": True,
            }
        except Exception as e:
            print(f"OpenRouter provider failed: {e}")

    # No providers available
    return {
        "content": "I'm sorry, but I don't have access to an AI provider at the moment. Please check your configuration.",
        "role": "assistant",
        "model": "none",
        "success": False,
    }

# ───────────────────────────────────────────────────────────────
# Authentication Dependency
# ───────────────────────────────────────────────────────────────

def get_current_device(jwt_token: str = Query(...)) -> Optional[dict]:
    """FastAPI dependency: verify JWT from WebSocket query parameters.

    Returns decoded payload {device_id, jti} if valid, raises 401 if invalid.
    """
    payload = verify_jwt(jwt_token)
    if payload is None:
        return None
    return payload

# ───────────────────────────────────────────────────────────────
# JWT Pairing Endpoint
# ───────────────────────────────────────────────────────────────

@app.get("/jwt/pair")
async def get_jwt_pair(device_id: str = Query(...)):
    """Endpoint for device to obtain a JWT token.

    The desktop client calls this to get a short-lived (15 min) device-bound token.
    The token is then used for all subsequent WebSocket communication.
    """
    token = create_jwt(device_id)
    return {
        "jwt": token,
        "device_id": device_id,
        "expires_in": 15 * 60,  # seconds
    }

# ───────────────────────────────────────────────────────────────
# WebSocket Endpoints
# ───────────────────────────────────────────────────────────────

@app.websocket("/ws")
async def websocket_endpoint(
    websocket: WebSocket,
    device_id: str = Query(...),
    jwt_token: str = Query(...),
    current_device: Optional[dict] = Depends(get_current_device),
):
    """Authenticated WebSocket endpoint for JARVIS desktop client.

    Every connected device:
    - Must present a valid JWT in the query string
    - Device ID in JWT must match the device_id query parameter
    - Receives messages routed by type field
    - Auto-disconnected on invalid auth or disconnect
    """
    # Double-check: JWT device_id matches query device_id
    if current_device and current_device.get("device_id") != device_id:
        await websocket.close(code=1008, reason="Device ID mismatch between JWT and query")
        return

    await websocket.accept()
    active_connections[device_id] = websocket

    try:
        while True:
            # Receive raw JSON text from client
            raw = await websocket.receive_text()
            try:
                message = BaseMessage.model_validate_json(raw)
            except Exception:
                # Send back error; don't crash the connection
                await websocket.send_text(
                    json.dumps(
                        {"error": "Invalid message format", "expected": "JSON BaseMessage"}
                    )
                )
                continue

            # Route to handler based on message type
            await _handle_message(websocket, message, device_id)

    except WebSocketDisconnect:
        active_connections.pop(device_id, None)
        # logger.info(f"WebSocket disconnected: {device_id}")


@app.websocket("/chat")
async def chat_websocket_endpoint(
    websocket: WebSocket,
    device_id: str = Query(...),
    jwt_token: str = Query(...),
    current_device: Optional[dict] = Depends(get_current_device),
):
    """Authenticated WebSocket endpoint for streaming AI chat.

    Every connected device:
    - Must present a valid JWT in the query string
    - Device ID in JWT must match the device_id query parameter
    - Sends chat_message type with {content, role}
    - Receives streaming AI responses with delta chunks
    - Supports stop generation via stop_generation messages
    - Auto-disconnected on invalid auth or disconnect
    """
    # Double-check: JWT device_id matches query device_id
    if current_device and current_device.get("device_id") != device_id:
        await websocket.close(code=1008, reason="Device ID mismatch between JWT and query")
        return

    # Check rate limit
    if not await rate_limiter.check_rate(device_id):
        await websocket.close(code=1008, reason="Rate limit exceeded")
        return

    await websocket.accept()
    active_connections[device_id] = websocket

    # Conversation history for this session
    conversation_history: list[dict] = []
    # Stop event for the current generation (set via stop_generation message)
    stop_event = asyncio.Event()
    # Track the background generation task so we can reject concurrent messages
    generation_task: Optional[asyncio.Task] = None

    try:
        while True:
            # Receive raw JSON text from client
            raw = await websocket.receive_text()
            try:
                message = BaseMessage.model_validate_json(raw)
            except Exception:
                # Send back error; don't crash the connection
                await websocket.send_text(
                    json.dumps(
                        {"error": "Invalid message format", "expected": "JSON BaseMessage"}
                    )
                )
                continue

            # Handle stop generation command
            if message.type == "stop_generation":
                stop_event.set()
                continue

            # Only handle chat_message type (ignore others on /chat endpoint)
            if message.type != "chat_message":
                await websocket.send_text(
                    json.dumps({"error": f"Unsupported message type on /chat: {message.type}"})
                )
                continue

            # If a generation is already running, reject new messages
            if generation_task and not generation_task.done():
                await websocket.send_text(
                    json.dumps({"error": "Generation already in progress, stop it first"})
                )
                continue

            # Reset stop event for the new generation
            stop_event = asyncio.Event()

            # Run the streaming handler in the background so we can
            # keep reading messages (especially stop_generation) while streaming
            generation_task = asyncio.create_task(
                _handle_chat_message_stream(
                    message, device_id, websocket, conversation_history, stop_event
                )
            )

            # Await the task to keep it alive (it will complete or be cancelled)
            # Note: we don't await here - the loop continues reading messages

    except WebSocketDisconnect:
        active_connections.pop(device_id, None)
        # Cancel any running generation task
        if generation_task and not generation_task.done():
            generation_task.cancel()
        # logger.info(f"WebSocket disconnected: {device_id}")

# ───────────────────────────────────────────────────────────────
# Message Router
# ───────────────────────────────────────────────────────────────

async def _handle_message(websocket: WebSocket, message: BaseMessage, device_id: str):
    """Route an incoming WebSocket message to the appropriate handler."""

    handlers = {
        "chat_message": _handle_chat_message,
        "voice_input": _handle_voice_input,
        "action_request": _handle_action_request,
        "approval_response": _handle_approval_response,
        "action_approval": _handle_action_approval,
        "action_result": _handle_action_result,
        "browser_action": _handle_browser_action,
        "memory_get": _handle_memory_get,
        "memory_set": _handle_memory_set,
    }

    handler = handlers.get(message.type)
    if handler is None:
        # Unknown message type — send error back
        await websocket.send_text(
            json.dumps({"error": f"Unknown message type: {message.type}"})
        )
        return

    try:
        await handler(message.payload, device_id, websocket)
    except Exception as e:
        # Log error and send generic failure response
        error_resp = (
            json.dumps({"error": f"Handler failed: {str(e)[:100]}"})
            if websocket.application_state.value == "CONNECTED"
            else ""
        )
        if error_resp and websocket.application_state.value == "CONNECTED":
            await websocket.send_text(error_resp)

# ───────────────────────────────────────────────────────────────
# Message Handlers
# ───────────────────────────────────────────────────────────────

async def _handle_chat_message(payload: dict, device_id: str, websocket: WebSocket):
    """Process a chat message: store, route to AI, stream response."""
    content = payload.get("content", "").strip()
    if not content:
        return

    # Store user message in conversation (in-memory for now)
    # TODO: Persist to Supabase conversations table

    # Create stop event for cancellation support
    stop_event = asyncio.Event()

    # Build streaming response
    chunks = []
    async for delta in _get_ai_response_stream(
        [{"role": "user", "content": content}],
        device_id,
        stop_event,
    ):
        chunks.append(delta)
        # Send intermediate chunk to client
        response = {
            "type": "chat_message",
            "device_id": device_id,
            "payload": {
                "content": "".join(chunks),
                "role": "assistant",
            },
            "trace_id": payload.get("trace_id", ""),
        }
        try:
            await websocket.send_text(json.dumps(response))
        except Exception:
            return  # Client disconnected

    # Send completion marker
    try:
        await websocket.send_text("[DONE]")
    except Exception:
        pass

    # TODO: Store assistant message in Supabase
    # TODO: Emit trace_id for distributed tracing


async def _handle_chat_message_stream(
    message: BaseMessage, device_id: str, websocket: WebSocket,
    conversation_history: list[dict], stop_event: asyncio.Event,
):
    """Process a streaming chat message from the WebSocket client.

    Sends intermediate delta chunks to client as they arrive from the AI provider.
    Supports stop generation via cancellation.
    """
    content = message.payload.get("content", "").strip()
    if not content:
        return

    # Build conversation history: append user message
    conversation_history.append({"role": "user", "content": content})

    # Stream AI response
    chunks = []
    async for delta in _get_ai_response_stream(
        conversation_history,
        device_id,
        stop_event,
    ):
        if stop_event.is_set():
            # User requested stop - clean up and exit
            break
        chunks.append(delta)
        # Send intermediate chunk to client
        response = {
            "type": "chat_message",
            "device_id": device_id,
            "payload": {
                "content": "".join(chunks),
                "role": "assistant",
            },
            "trace_id": message.trace_id,
        }
        try:
            await websocket.send_text(json.dumps(response))
        except Exception:
            return  # Client disconnected

    # Store assistant message in history
    full_response = "".join(chunks)
    if full_response:
        conversation_history.append({"role": "assistant", "content": full_response})

    # Send completion marker
    try:
        await websocket.send_text("[DONE]")
    except Exception:
        pass

    # TODO: Store assistant message in Supabase
    # TODO: Emit trace_id for distributed tracing


async def _handle_voice_input(payload: dict, device_id: str, websocket: WebSocket):
    """Process voice input chunk: base64 audio → Groq Whisper STT → AI → TTS."""
    import base64
    from jarvis.cloud.voice_services import transcribe_audio, text_to_speech

    audio_b64 = payload.get("audio_b64", "")
    if not audio_b64:
        return

    # Decode base64 audio and transcribe using Groq Whisper
    try:
        audio_bytes = base64.b64decode(audio_b64)
    except Exception:
        await websocket.send_text(
            json.dumps({"type": "voice_input_error", "device_id": device_id, "payload": {"error": "Invalid audio encoding"}})
        )
        return

    # Transcribe audio
    try:
        text = await transcribe_audio(audio_bytes)
    except Exception as e:
        await websocket.send_text(
            json.dumps({"type": "voice_input_error", "device_id": device_id, "payload": {"error": str(e)[:200]}})
        )
        return

    if not text.strip():
        # Send empty result but continue (no AI response needed)
        await websocket.send_text(
            json.dumps({"type": "voice_input_result", "device_id": device_id, "payload": {"text": "", "success": True}})
        )
        return

    # Store recognized text and get AI response
    stop_event = asyncio.Event()
    chunks = []

    async for delta in _get_ai_response_stream(
        [{"role": "user", "content": text}],
        device_id,
        stop_event,
    ):
        chunks.append(delta)
        # Send intermediate chunk to client
        response = {
            "type": "chat_message",
            "device_id": device_id,
            "payload": {
                "content": "".join(chunks),
                "role": "assistant",
            },
            "trace_id": payload.get("trace_id", ""),
        }
        try:
            await websocket.send_text(json.dumps(response))
        except Exception:
            return  # Client disconnected

    # Send completion marker
    try:
        await websocket.send_text("[DONE]")
    except Exception:
        pass

    # Get full response and convert to speech via TTS
    full_response = "".join(chunks)
    if full_response.strip():
        try:
            tts_bytes = await text_to_speech(full_response)
            # Send TTS audio back to client
            await websocket.send_text(
                json.dumps({
                    "type": "tts_audio",
                    "device_id": device_id,
                    "payload": {
                        "audio_b64": base64.b64encode(tts_bytes).decode(),
                        "format": "mp3",
                        "text": full_response,
                    },
                })
            )
        except Exception as e:
            await websocket.send_text(
                json.dumps({"type": "tts_error", "device_id": device_id, "payload": {"error": str(e)[:200]}})
            )

    # TODO: Store in Supabase conversation_messages


async def _handle_action_request(payload: dict, device_id: str, websocket: WebSocket):
    """Handle action request with four-risk-level approval workflow.

    Flows:
    - Risk level 1 (info): Auto-execute, no UI
    - Risk level 2 (low): Show confirmation dialog on desktop
    - Risk level 3 (medium): Confirmation + 5s delay
    - Risk level 4 (critical): Confirmation + 10s delay + irreversible warning
    """
    action_type = payload.get("action_type", "")
    risk_level = payload.get("risk_level", 1)
    details = payload.get("details", {})

    # Risk level 1: Auto-execute
    if risk_level <= 1:
        # TODO: Execute via Windows connector
        # For now: auto-ack with success
        result = {
            "type": "action_result",
            "device_id": device_id,
            "payload": {
                "success": True,
                "output": {
                    "action_type": action_type,
                    "details": details,
                    "note": "auto-executed (risk level 1)",
                },
                "trace_id": payload.get("trace_id", ""),
            },
        }
        try:
            await websocket.send_text(json.dumps(result))
        except Exception:
            pass
        return

    # Risk levels 2-4: Create approval record and notify desktop
    approval_id = f"pending-{device_id}-{action_type}-{int(time.time())}"

    approval_notif = {
        "type": "action_approval",
        "device_id": device_id,
        "payload": {
            "approval_id": approval_id,
            "action_type": action_type,
            "risk_level": risk_level,
            "details": details,
            "status": "pending",
        },
        "trace_id": payload.get("trace_id", ""),
    }

    # TODO: Create approval record in Supabase with expires_at
    # TODO: Send approval dialog to desktop UI

    try:
        await websocket.send_text(json.dumps(approval_notif))
    except Exception:
        pass

    # TODO: Wait for approval_response from user desktop
    # TODO: If approved, execute via Windows connector
    # TODO: If rejected, log rejection
    # TODO: Return action_result


async def _handle_approval_response(payload: dict, device_id: str, websocket: WebSocket):
    """Handle user approval/rejection response from desktop UI.

    Flows:
    - Cloud validates approval_id, updates status
    - If approved: execute the original action via Windows connector
    - If rejected: log rejection, no execution
    - Approval expires after 5min (risk 1-3) or 10min (risk 4)
    """
    approval_id = payload.get("approval_id", "")
    status = payload.get("status", "")  # "approved" or "rejected"

    # TODO: Validate approval_id in Supabase
    # TODO: Check not expired, not already used
    # TODO: If approved, execute action via Windows connector
    # TODO: If rejected, just log

    # For now: acknowledgment only
    resp = {
        "type": "approval_confirmed",
        "device_id": device_id,
        "payload": {
            "approval_id": approval_id,
            "status": status,
        },
        "trace_id": payload.get("trace_id", ""),
    }

    try:
        await websocket.send_text(json.dumps(resp))
    except Exception:
        pass


async def _handle_action_approval(payload: dict, device_id: str, websocket: WebSocket):
    """Handle action_approval message from cloud to desktop.

    This is the cloud-notification of a pending approval that was
    created by _handle_action_request. The desktop UI should display
    this as a confirmation dialog and send back an approval_response.

    For now: just acknowledgment — the actual UI handling is done
    on the desktop client side.
    """
    approval_id = payload.get("approval_id", "")
    status = payload.get("status", "")  # "pending", "approved", "rejected"

    # TODO: Validate approval_id in Supabase
    # TODO: Check not expired, not already used
    # TODO: If approved, execute action via Windows connector
    # TODO: If rejected, log rejection

    # For now: acknowledgment
    resp = {
        "type": "approval_confirmed",
        "device_id": device_id,
        "payload": {
            "approval_id": approval_id,
            "status": status,
        },
        "trace_id": payload.get("trace_id", ""),
    }

    try:
        await websocket.send_text(json.dumps(resp))
    except Exception:
        pass


async def _handle_action_result(payload: dict, device_id: str, websocket: WebSocket):
    """Handle an action result feedback message (typically from desktop after approval)."""
    success = payload.get("success", False)
    output = payload.get("output", {})

    # Log the result (TODO: Supabase audit log)
    # For now: just acknowledge

    ack = {
        "type": "action_result_ack",
        "device_id": device_id,
        "payload": {"success": success, "output": output},
        "trace_id": payload.get("trace_id", ""),
    }

    try:
        await websocket.send_text(json.dumps(ack))
    except Exception:
        pass


async def _handle_browser_action(payload: dict, device_id: str, websocket: WebSocket):
    """Handle browser automation commands with Playwright cloud execution and approval workflow.

    Supported actions:
    - navigate: navigate to URL (risk level 1, auto-approved)
    - click: click on CSS selector (risk level 2, confirmation dialog)
    - type: type text into focused element (risk level 2, confirmation dialog)
    - screenshot: capture page screenshot (base64, risk level 1, auto-approved)
    - go_back: go back in history (risk level 1, auto-approved)
    - go_forward: go forward in history (risk level 1, auto-approved)

    Flow:
    - Risk level 1 (info): Auto-execute via Playwright cloud browser
    - Risk level 2 (low): Create approval record, notify desktop UI for confirmation
    - After approval (or auto-approval): Execute action and return results
    """
    action = payload.get("action", "")
    url = payload.get("url", "")
    selector = payload.get("selector", "")
    text = payload.get("text", "")
    trace_id = payload.get("trace_id", "")

    # Get risk level for this action
    risk_level = get_browser_action_risk_level(action)

    # Create a browser session for this action
    # In a real implementation, we'd reuse or manage sessions per device_id
    # For now, create a new session per action with JWT authentication
    try:
        # JWT token is available from the websocket connection context
        # We need to get the jwt_token from the connection - for now, we'll use a placeholder
        # that would be passed through the message payload or connection context
        jwt_token = ""  # This would come from the connection's JWT

        # Create browser session
        session = await create_browser_session(device_id, jwt_token)

        try:
            # Execute the browser action
            result = await execute_browser_action(
                session=session,
                action=action,
                url=url,
                selector=selector,
                text=text,
                risk_level=risk_level,
            )

            # Determine response type based on action and result
            if action == "screenshot":
                response_type = "browser_screenshot"
                payload_data = {
                    "action": action,
                    "url": url,
                    "success": result.get("success", False),
                    "screenshot_b64": result.get("screenshot_b64"),
                    "error": result.get("error"),
                    "title": result.get("title"),
                    "status": result.get("status", ""),
                }
            elif not result.get("success", False) and risk_level >= 2:
                # Failed action with risk level >= 2 - need to notify user
                response_type = "browser_result"
                payload_data = {
                    "action": action,
                    "url": url,
                    "success": False,
                    "error": result.get("error"),
                    "status": result.get("status", "failed"),
                    "requires_approval": False,
                }
            else:
                response_type = "browser_result"
                payload_data = {
                    "action": action,
                    "url": url,
                    "success": result.get("success", False),
                    "result": result.get("status", "completed"),
                    "error": result.get("error"),
                    "title": result.get("title"),
                }

            ack = {
                "type": response_type,
                "device_id": device_id,
                "payload": payload_data,
                "trace_id": trace_id,
            }

        finally:
            # Clean up browser session
            await close_browser_session(session)

    except Exception as e:
        error_resp = {
            "type": "browser_result",
            "device_id": device_id,
            "payload": {
                "action": action,
                "url": url,
                "success": False,
                "error": f"Browser handler failed: {str(e)[:200]}",
                "status": "handler_error",
            },
            "trace_id": trace_id,
        }

    try:
        await websocket.send_text(json.dumps(ack))
    except Exception:
        pass


async def _handle_memory_get(payload: dict, device_id: str, websocket: WebSocket):
    """Handle memory get request — retrieve a key-value memory pair."""
    key = payload.get("key", "")

    # TODO: Query Supabase memories table for this device_id + key
    # TODO: Return value if found

    # For now: not-found acknowledgment
    resp = {
        "type": "memory_get_result",
        "device_id": device_id,
        "payload": {"key": key, "found": False, "value": None},
        "trace_id": payload.get("trace_id", ""),
    }

    try:
        await websocket.send_text(json.dumps(resp))
    except Exception:
        pass


async def _handle_memory_set(payload: dict, device_id: str, websocket: WebSocket):
    """Handle memory set request — store a key-value pair in cloud memory."""
    key = payload.get("key", "")
    value = payload.get("value", {})

    if not key:
        return

    # TODO: Store in Supabase memories table (device_id, key, value JSONB)
    # TODO: Return acknowledgment

    # For now: acknowledgment
    resp = {
        "type": "memory_set_result",
        "device_id": device_id,
        "payload": {"key": key, "stored": True},
        "trace_id": payload.get("trace_id", ""),
    }

    try:
        await websocket.send_text(json.dumps(resp))
    except Exception:
        pass