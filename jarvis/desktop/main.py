import asyncio
import json
import base64
import os
import sys
from pathlib import Path

try:
    import win32cred
    CREDENTIAL_MANAGER_AVAILABLE = True
except ImportError:
    CREDENTIAL_MANAGER_AVAILABLE = False

from PySide6.QtWidgets import QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QTextEdit, QProgressBar
from PySide6.QtCore import Qt, QObject, Signal, QUrl, QTimer, QStandardItemModel, QStandardItem
from PySide6.QtWebSockets import QWebSocket
from PySide6.QtGui import QIcon

from jarvis.shared.types import (
    BaseMessage,
    ChatMessage,
    VoiceInput,
    ActionRequest,
    ApprovalResponse,
    ActionResult,
    BrowserAction,
    DesktopActionApproval,
    DesktopActionResult,
    DesktopActionCancel,
    MemoryGet,
    MemorySet,
)
from jarvis.shared.protocol import create_jwt, verify_jwt
from jarvis.cloud.voice_services import transcribe_audio, text_to_speech
from jarvis.automation.permissions import get_global_pause_manager, get_permission_reviewer
from jarvis.automation.notifications import get_notification_center


# ══════════════════════════════════════════════════════════════
# Main Desktop Window
# ══════════════════════════════════════════════════════════════

class JarvisDesktop(QMainWindow):
    """PySide6 desktop client for JARVIS cloud assistant."""

    # Signal for thread-safe UI updates from async context
    update_chat_signal = Signal(str)

    def __init__(self):
        super().__init__()

        # ── Configuration ──────────────────────────────────────
        self.device_id = os.getenv("JARVIS_DEVICE_ID", "d-001-local")
        self.jwt_token = self._load_or_create_jwt()
        self.cloud_url = os.getenv("JARVIS_CLOUD_URL", "wss://localhost:8000")

        # ── WebSocket connection ──────────────────────────────
        self.ws: QWebSocket | None = None
        self.pending_approvals: dict = {}  # approval_id -> action_details

        # ── Chat / conversation state ──────────────────────────
        self.chat_history: list[dict] = []  # list of {role, content}
        self.current_approval_id: str | None = None
        self.is_generating: bool = False
        self.stop_generation_requested: bool = False

        # ── UI timers ──────────────────────────────────────────
        self.reconnect_timer = QTimer()
        self.reconnect_timer.timeout.connect(self._try_reconnect)
        self.reconnect_attempts = 0
        self.max_reconnect_attempts = 5

        # ── Initialize UI ──────────────────────────────────────
        self.setWindowTitle(f"JARVIS • Device: {self.device_id}")
        self.resize(900, 700)

        self._setup_ui()
        self._connect_ws()

        # Connect signal to slot
        self.update_chat_signal.connect(self._append_chat_text)

    def _save_jwt_securely(self, token: str, device_id: str):
        """Save JWT token to Windows Credential Manager only.

        Raises ValueError if Credential Manager is unavailable.
        No fallback to weak encryption.
        """
        if not CREDENTIAL_MANAGER_AVAILABLE:
            raise ValueError(
                "Windows Credential Manager is unavailable. "
                "Cannot store JWT token securely. "
                "Set up Credential Manager or use a Windows system."
            )

        try:
            # Remove old credential if exists
            win32cred.CredentialDelete(None, "JARVIS JWT Token", None)
            # Save new credential
            win32cred.CredentialSave(None, win32cred.Credential(
                attribute=win32cred.CREDENTIAL_ATTRIBUTE(
                    type=win32cred.CRED_TYPE_GENERIC,
                    comment=device_id
                ),
                target_name="JARVIS JWT Token",
                credential_binary=token.encode(),
            ))
        except Exception as e:
            # Fail loudly — no silent fallback
            raise ValueError(f"Failed to save JWT to Credential Manager: {e}")

def _load_jwt_securely(self) -> str | None:
        """Load JWT token from Windows Credential Manager.

        Returns None if unavailable — no silent fallback to weak encryption.
        """
        if not CREDENTIAL_MANAGER_AVAILABLE:
            return None

        try:
            cred = win32cred.CredentialGet(None, "JARVIS JWT Token", None)
            if cred:
                return cred.credential_binary.decode()
        except Exception:
            pass
        return None

    def _load_or_create_jwt(self) -> str:
        """Load existing JWT from secure storage, or generate a new one."""
        # Try to load from secure storage first
        token = self._load_jwt_securely()
        if token:
            return token

        # Generate new JWT and save securely
        token = create_jwt(self.device_id)
        self._save_jwt_securely(token, self.device_id)
        return token

    def _setup_ui(self):
        """Set up the PySide6 user interface."""
        central_widget = QWidget()
        self.setCentralWidget(central_widget)

        # Main layout
        main_layout = QVBoxLayout(central_widget)

        # ── Header / Status Bar ────────────────────────────────
        self.status_label = QLabel(f"Device: {self.device_id} • Connecting...")
        self.status_label.setAlignment(Qt.AlignCenter)
        self.status_label.setStyleSheet("font-weight: bold; padding: 4px; background: #2b2b2b; color: #ff9900;")
        main_layout.addWidget(self.status_label)

        # ── Chat Display Area ──────────────────────────────────
        self.chat_area = QTextEdit()
        self.chat_area.setReadOnly(True)
        self.chat_area.setStyleSheet(
            "QTextEdit { background: #1e1e1e; color: #d4d4d4; font-family: Consolas; font-size: 13px; }"
        )
        main_layout.addWidget(self.chat_area, stretch=1)

        # ── Input Area ─────────────────────────────────────────
        input_layout = QHBoxLayout()

        # Voice Input Button
        self.mic_btn = QPushButton("🎤")
        self.mic_btn.setCheckable(True)
        self.mic_btn.setEnabled(False)
        self.mic_btn.clicked.connect(self._toggle_voice_input)
        input_layout.addWidget(self.mic_btn, maxWidth=40)

        self.input_field = QTextEdit()
        self.input_field.setMaximumHeight(50)
        self.input_field.setPlaceholderText("Type a message...")
        self.input_field.returnPressed.connect(self._on_enter_key)
        input_layout.addWidget(self.input_field, stretch=1)

        self.send_btn = QPushButton("Send")
        self.send_btn.clicked.connect(self._send_message)
        input_layout.addWidget(self.send_btn, maxWidth=80)

        self.stop_gen_btn = QPushButton("■ Stop")
        self.stop_gen_btn.setEnabled(False)
        self.stop_gen_btn.clicked.connect(self._stop_ai_generation)
        input_layout.addWidget(self.stop_gen_btn, maxWidth=100)

        main_layout.addLayout(input_layout)

        # ── Voice Controls ─────────────────────────────────────
        voice_layout = QHBoxLayout()

        self.mic_indicator = QLabel("")
        self.mic_indicator.setStyleSheet(
            "color: #4CAF50; font-weight: bold;"
        )
        voice_layout.addWidget(self.mic_indicator)

        self.tts_indicator = QLabel("")
        self.tts_indicator.setStyleSheet(
            "color: #2196F3; font-weight: bold;"
        )
        voice_layout.addWidget(self.tts_indicator)

        self.stop_tts_btn = QPushButton("■ Stop Speech")
        self.stop_tts_btn.setEnabled(False)
        self.stop_tts_btn.clicked.connect(self._stop_tts)
        voice_layout.addWidget(self.stop_tts_btn)

        main_layout.addLayout(voice_layout)

        # ── Approvals / Pending Actions ────────────────────────
        self.approvals_label = QLabel("Pending actions: none")
        self.approvals_label.setStyleSheet("color: #888; font-style: italic;")
        main_layout.addWidget(self.approvals_label)

        # ── Desktop Activity Panel ────────────────────────────
        self.desktop_panel = QWidget()
        self.desktop_panel.setStyleSheet(
            "QWidget { background: #252526; border: 1px solid #505050; border-radius: 4px; }"
        )
        panel_layout = QVBoxLayout(self.desktop_panel)

        self.desktop_status = QLabel("Desktop: idle")
        self.desktop_status.setStyleSheet("color: #888; font-weight: bold; padding: 4px;")
        panel_layout.addWidget(self.desktop_status)

        self.desktop_action = QLabel("Current action: none")
        self.desktop_action.setStyleSheet("color: #d4d4d4; font-size: 12px; padding: 2px;")
        panel_layout.addWidget(self.desktop_action)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self._request_cancel)
        panel_layout.addWidget(self.cancel_btn)

        main_layout.addWidget(self.desktop_panel, stretch=0)

        # ── Automation Management Panel ──────────────────────
        self.automation_panel = QWidget()
        self.automation_panel.setStyleSheet(
            "QWidget { background: #252526; border: 1px solid #505050; border-radius: 4px; }"
        )
        auto_panel_layout = QVBoxLayout(self.automation_panel)

        # Global pause control
        auto_header = QLabel("Automation Management")
        auto_header.setStyleSheet("font-weight: bold; color: #d4d4d4; padding: 4px;")
        auto_panel_layout.addWidget(auto_header)

        self.global_pause_btn = QPushButton("Global Pause: ON" if False else "Global Pause: OFF")
        self.global_pause_btn.setStyleSheet(
            "QPushButton { background: #e81123; color: white; padding: 4px; border-radius: 3px; margin: 4px; }"
            "QPushButton:checked { background: #10c94e; }"
        )
        self.global_pause_btn.setCheckable(True)
        self.global_pause_btn.clicked.connect(self._toggle_global_pause)
        auto_panel_layout.addWidget(self.global_pause_btn)

        self.automation_status = QLabel("Automations: monitoring")
        self.automation_status.setStyleSheet("color: #888; font-style: italic; padding: 4px;")
        auto_panel_layout.addWidget(self.automation_status)

        # Automations list
        self.automations_list = QTextEdit()
        self.automations_list.setReadOnly(True)
        self.automations_list.setMaximumHeight(120)
        self.automations_list.setStyleSheet(
            "QTextEdit { background: #1e1e1e; color: #d4d4d4; font-family: Consolas; font-size: 11px; }"
        )
        auto_panel_layout.addWidget(self.automations_list)

        # Control buttons
        auto_buttons = QHBoxLayout()
        self.list_autos_btn = QPushButton("List Automations")
        self.list_autos_btn.clicked.connect(self._list_automations)
        auto_buttons.addWidget(self.list_autos_btn)

        self.create_auto_btn = QPushButton("Create Automation")
        self.create_auto_btn.clicked.connect(self._create_automation_ui)
        auto_buttons.addWidget(self.create_auto_btn)

        self.delete_auto_btn = QPushButton("Delete Selected")
        self.delete_auto_btn.clicked.connect(self._delete_automation_ui)
        auto_buttons.addWidget(self.delete_auto_btn)

        auto_panel_layout.addLayout(auto_buttons)

        main_layout.addWidget(self.automation_panel, stretch=0)

        # Audio setup
        self.audio_format = None
        self.audio_input = None
        self.audio_buffer = bytearray()
        self.is_recording = False
        self.tts_task: Optional[asyncio.Task] = None
        self.stt_task: Optional[asyncio.Task] = None

    # ══════════════════════════════════════════════════════════════
    # WebSocket Connection
    # ══════════════════════════════════════════════════════════════

    def _connect_ws(self):
        """Connect to the JARVIS cloud WebSocket."""
        try:
            ws_url = f"{self.cloud_url}/chat?device_id={self.device_id}&jwt={self.jwt_token}"
            self.ws = QWebSocket()
            self.ws.textMessageReceived.connect(self._on_ws_message)
            self.ws.open(QUrl(ws_url))

            # Setup close/reconnect handling
            self.ws.disconnected.connect(self._on_ws_disconnected)

        except Exception as e:
            self._set_status(f"WebSocket error: {str(e)[:60]}")
            self._start_reconnect()

    def _on_ws_disconnected(self):
        """Handle WebSocket disconnection."""
        self._set_status("Disconnected from cloud")
        self.reconnect_attempts += 1
        self._start_reconnect()

    def _start_reconnect(self):
        """Start exponential backoff reconnection."""
        if self.reconnect_attempts >= self.max_reconnect_attempts:
            self._set_status("Max reconnection attempts reached")
            return

        # Exponential backoff: 2s, 4s, 8s, 15s, 30s
        delays = [2, 4, 8, 15, 30]
        delay = delays[min(self.reconnect_attempts - 1, len(delays) - 1)]

        self.reconnect_timer.start(delay * 1000)  # milliseconds
        self._set_status(f"Reconnecting in {delay}s... (attempt {self.reconnect_attempts}/{self.max_reconnect_attempts})")

    def _try_reconnect(self):
        """Attempt to reconnect to WebSocket."""
        self.reconnect_timer.stop()
        self.reconnect_attempts += 1

        if self.ws is None:
            self._connect_ws()
        else:
            # QWebSocket may already be in process of reconnecting
            pass

    # ══════════════════════════════════════════════════════════════
    # WebSocket Message Handling
    # ══════════════════════════════════════════════════════════════

    def _on_ws_message(self, message: str):
        """Handle incoming WebSocket text message."""
        try:
            # Handle [DONE] marker for streaming
            if message == "[DONE]":
                self.is_generating = False
                self.stop_gen_btn.setEnabled(False)
                self._append_chat_text("\n")
                return

            msg = BaseMessage.model_validate_json(message)
        except Exception as e:
            # Maybe it's just a raw text delta?
            if not message.startswith("{"):
                self._update_current_message(message)
                return
            self._append_chat_text(f"⚠️ Message parse error: {str(e)[:80]}")
            return

        # Route by type
        if msg.type == "chat_message":
            self._handle_ws_chat(msg)
        elif msg.type == "action_result":
            self._handle_ws_action_result(msg)
        elif msg.type == "approval_confirmed":
            self._handle_ws_approval_confirmed(msg)
        elif msg.type == "browser_result":
            self._handle_ws_browser_result(msg)
        elif msg.type == "browser_screenshot":
            self._handle_ws_browser_screenshot(msg)
        elif msg.type == "memory_get_result":
            self._handle_ws_memory_get(msg)
        elif msg.type == "memory_set_result":
            self._handle_ws_memory_set(msg)
        elif msg.type == "desktop_action_approval":
            self._handle_ws_desktop_approval(msg)
        elif msg.type == "desktop_action_result":
            self._handle_ws_desktop_result(msg)
        elif msg.type == "desktop_action_cancel":
            self._handle_ws_desktop_cancel(msg)
        elif msg.type == "voice_input_result":
            # Voice recognition result - text recognized from audio
            payload = msg.payload or {}
            text = payload.get("text", "")
            if text.strip():
                # Add to chat and send to AI
                self.chat_history.append({"role": "user", "content": text})
                self._append_chat_text(f"User: {text}")
                # Send as chat message to continue the flow
                msg = ChatMessage(
                    type="chat_message",
                    device_id=self.device_id,
                    payload={"content": text, "role": "user"},
                )
                asyncio.create_task(self._send_ws_message(msg))
        elif msg.type == "tts_audio":
            # TTS audio received - play the speech
            payload = msg.payload or {}
            audio_b64 = payload.get("audio_b64", "")
            tts_text = payload.get("text", "")
            if audio_b64:
                # Decode and play audio
                try:
                    audio_bytes = base64.b64decode(audio_b64)
                    # Create a simple TTS player or queue for playback
                    self._on_tts_started()
                    # For now, just display the text and mark as done
                    self._append_chat_text(f"🗣 JARVIS: {tts_text}")
                    self._on_tts_finished()
                except Exception as e:
                    self._append_chat_text(f"⚠️ TTS playback error: {str(e)[:80]}")
                    self._on_tts_finished()
            elif tts_text:
                self._append_chat_text(f"🗣 JARVIS: {tts_text}")
                self._on_tts_finished()
        elif msg.type == "tts_error":
            # TTS error occurred
            payload = msg.payload or {}
            error = payload.get("error", "Unknown TTS error")
            self._append_chat_text(f"⚠️ TTS error: {error[:100]}")
            self._on_tts_finished()
        else:
            self._append_chat_text(f"📨 Unknown message type: {msg.type}")

    def _handle_ws_chat(self, msg: BaseMessage):
        """Process incoming chat message from cloud."""
        payload = msg.payload or {}
        content = payload.get("content", "")
        role = payload.get("role", "assistant")

        # If it's a full message, add to history and display
        if role == "assistant" and content:
            # Check if this is a delta update or a full message
            # For streaming, we might receive multiple chat_message types
            # with cumulative content.

            # Simple implementation: replace last line if it starts with "Assistant: "
            # but for real streaming we need something better.

            self._update_current_message(content, role)

    def _update_current_message(self, content: str, role: str = "assistant"):
        """Update the last message in the chat area (for streaming)."""
        # Check if last message is an assistant message. If so, update it.
        # Otherwise, append a new message.
        text = self.chat_area.toPlainText()
        lines = text.split('\n')

        last_line = lines[-1] if lines else ""

        if last_line.startswith("Assistant: "):
            # Update existing assistant message
            self._append_chat_text(f"Assistant: {content}", replace_last=True)
        else:
            # New assistant message
            self._append_chat_text(f"Assistant: {content}")

    def _handle_ws_action_result(self, msg: BaseMessage):
        """Process action result from cloud."""
        payload = msg.payload or {}
        success = payload.get("success", False)
        output = payload.get("output", {})

        status = "✅ Completed" if success else "❌ Failed"
        self._append_chat_text(f"Action: {status} {str(output)[:100]}")

    def _handle_ws_approval_confirmed(self, msg: BaseMessage):
        """Process approval confirmation from cloud."""
        payload = msg.payload or {}
        approval_id = payload.get("approval_id", "")
        status = payload.get("status", "")

        # Remove from pending
        self.pending_approvals.pop(approval_id, None)
        self.current_approval_id = None

        self.approvals_label.setText(f"Pending actions: none")
        self._append_chat_text(f"Approval: {status} (ID: {approval_id[:8]}...)")

    def _handle_ws_browser_result(self, msg: BaseMessage):
        """Process browser automation result."""
        payload = msg.payload or {}
        action = payload.get("action", "")
        result = payload.get("result", "")
        success = payload.get("success", False)
        error = payload.get("error")

        status = "✅" if success else "❌"
        error_str = f" — {error[:100]}" if error else ""
        self._append_chat_text(f"Browser {status} [{action}]: {result}{error_str}")

    def _handle_ws_browser_screenshot(self, msg: BaseMessage):
        """Process browser screenshot result — display as base64 image in chat."""
        import base64
        payload = msg.payload or {}
        action = payload.get("action", "")
        success = payload.get("success", False)
        screenshot_b64 = payload.get("screenshot_b64", "")
        error = payload.get("error")

        if success and screenshot_b64:
            # For now, display the base64 length and note it was captured
            # In a full implementation, we'd render the image in the chat area
            self._append_chat_text(f"Browser 📸 [{action}]: Screenshot captured ({len(screenshot_b64)} chars base64)")
        else:
            error_str = f" — {error[:100]}" if error else ""
            self._append_chat_text(f"Browser ❌ [{action}]: Screenshot failed{error_str}")

    # ── Desktop Action Message Handlers ─────────────────────
    def _handle_ws_desktop_approval(self, msg: BaseMessage):
        """Process desktop action approval notification from cloud."""
        payload = msg.payload or {}
        approval_id = payload.get("approval_id", "")
        tool = payload.get("tool", "")
        risk_level = payload.get("risk_level", 2)
        params = payload.get("params", {})
        status = payload.get("status", "pending")

        self.pending_approvals[approval_id] = {
            "tool": tool,
            "risk_level": risk_level,
            "params": params,
            "status": status,
        }

        # Update UI
        risk_names = {1: "Info", 2: "Low", 3: "Medium", 4: "Critical"}
        risk_name = risk_names.get(risk_level, "Unknown")
        self.approvals_label.setText(f"Pending actions: {risk_name} - {tool}")
        self._append_chat_text(f"Desktop approval: {risk_name} risk - {tool} (ID: {approval_id[:8]}...)")

        # If risk level 4, show warning and wait for user confirmation
        if risk_level >= 4:
            self._show_approval_dialog(approval_id, tool, params)

    def _show_approval_dialog(self, approval_id: str, tool: str, params: dict):
        """Show a confirmation dialog for high-risk desktop actions."""
        details = params.get("details", {})
        action_type = details.get("action_type", tool)
        self._append_chat_text(f"⚠️ High-risk action detected: {action_type} (risk level 4)")
        self._append_chat_text("This action requires your confirmation:")
        self._append_chat_text(f"  • Tool: {tool}")
        for key, val in details.items():
            self._append_chat_text(f"  • {key}: {val}")

    def _handle_ws_desktop_result(self, msg: BaseMessage):
        """Process desktop action result from cloud."""
        payload = msg.payload or {}
        success = payload.get("success", False)
        tool = payload.get("tool", "")
        output = payload.get("output", {})
        error = payload.get("error")
        trace_id = payload.get("trace_id", "")

        # Remove from pending approvals
        self.pending_approvals.pop(trace_id, None)
        self.current_approval_id = None

        # Update desktop panel
        if success:
            self.desktop_status.setText("Desktop: last action completed")
            self.desktop_action.setText(f"Completed: {tool}")
            self.cancel_btn.setEnabled(False)
        else:
            self.desktop_status.setText("Desktop: action failed")
            self.desktop_action.setText(f"Failed: {tool[:30]}")
            self.cancel_btn.setEnabled(False)

        status_str = "✅" if success else "❌"
        error_str = f" — {error[:80]}" if error else ""
        self._append_chat_text(f"Desktop {status_str} [{tool}]{error_str}")

    def _handle_ws_desktop_cancel(self, msg: BaseMessage):
        """Process desktop action cancel notification from cloud."""
        payload = msg.payload or {}
        approval_id = payload.get("approval_id", "")
        self._append_chat_text(f"Desktop action cancelled: {approval_id[:8]}...")

        # Update UI
        self.desktop_status.setText("Desktop: idle")
        self.desktop_action.setText("Current action: none")
        self.cancel_btn.setEnabled(False)
        self.approvals_label.setText("Pending actions: none")

        # Remove from pending
        self.pending_approvals.pop(approval_id, None)
        self.current_approval_id = None

    def _handle_ws_memory_get(self, msg: BaseMessage):
        """Process memory get result."""
        payload = msg.payload or {}
        key = payload.get("key", "")
        found = payload.get("found", False)
        value = payload.get("value")

        if found:
            self._append_chat_text(f"💾 Memory [{key}]: {str(value)[:100]}")
        else:
            self._append_chat_text(f"💾 Memory [{key}]: not found")

    def _handle_ws_memory_set(self, msg: BaseMessage):
        """Process memory set result."""
        payload = msg.payload or {}
        key = payload.get("key", "")
        stored = payload.get("stored", False)
        self._append_chat_text(f"💾 Memory set [{key}]: {'✅ Stored' if stored else '❌ Failed'}")

    # ══════════════════════════════════════════════════════════════
    # User Input Handlers
    # ═══════════════════════════════════════════════════════════════

    def _on_enter_key(self):
        """Send message when Enter is pressed in input field."""
        self._send_message()

    def _send_message(self):
        """Send the current input field content via WebSocket."""
        content = self.input_field.toPlainText().strip()
        if not content:
            return

        # Add locally immediately (optimistic UI)
        self.chat_history.append({"role": "user", "content": content})
        self._append_chat_text(f"User: {content}")

        # Clear input
        self.input_field.clear()

        # Enable stop generation
        self.is_generating = True
        self.stop_generation_requested = False
        self.stop_gen_btn.setEnabled(True)

        # Create and send WebSocket message
        msg = ChatMessage(
            type="chat_message",
            device_id=self.device_id,
            payload={"content": content, "role": "user"},
        )

        asyncio.create_task(self._send_ws_message(msg))

    def _stop_ai_generation(self):
        """Request stop generation from AI."""
        self.stop_generation_requested = True
        self.is_generating = False
        self.stop_gen_btn.setEnabled(False)
        self._append_chat_text("\n[Generation stopped by user]")

        # Send stop message to cloud
        msg = BaseMessage(
            type="stop_generation",
            device_id=self.device_id,
            payload={},
        )
        asyncio.create_task(self._send_ws_message(msg))

    async def _send_ws_message(self, msg: BaseMessage):
        """Send a BaseMessage via WebSocket (async)."""
        if self.ws is None or self.ws.applicationState().name != "CONNECTED":
            self._append_chat_text("❌ Not connected to cloud — message not sent")
            return

        try:
            payload = msg.model_dump_json()
            self.ws.sendTextMessage(payload)
        except Exception as e:
            self._append_chat_text(f"❌ WebSocket send error: {str(e)[:80]}")

    def _toggle_voice_input(self):
        """Toggle voice input recording."""
        if self.mic_btn.isChecked():
            # Start recording
            self.mic_btn.setText("🎤 Recording...")
            self.mic_indicator.setText("🎙 Mic On")
            self._start_recording()
        else:
            # Stop recording
            self.mic_btn.setText("🎤")
            self.mic_indicator.setText("")
            self._stop_recording()

    def _start_recording(self):
        """Start audio capture."""
        # Placeholder for actual audio capture implementation
        self.is_recording = True
        self.audio_buffer = bytearray()
        # In a real implementation, start capturing audio chunks here

    def _stop_recording(self):
        """Stop audio capture and process."""
        self.is_recording = False
        # Send captured audio to cloud for STT
        if self.audio_buffer:
            asyncio.create_task(self._process_audio(self.audio_buffer))
        self.audio_buffer = bytearray()

    async def _process_audio(self, audio_bytes: bytes):
        """Send audio to cloud for STT and handle response."""
        try:
            # Show processing indicator
            self.mic_indicator.setText("📡 Processing...")
            # Transcribe audio
            text = await transcribe_audio(audio_bytes)
            if text.strip():
                # Add to chat and send to cloud
                self.chat_history.append({"role": "user", "content": text})
                self._append_chat_text(f"User: {text}")
                # Send as chat message
                msg = ChatMessage(
                    type="chat_message",
                    device_id=self.device_id,
                    payload={"content": text, "role": "user"},
                )
                await self._send_ws_message(msg)
        except Exception as e:
            self._append_chat_text(f"⚠️ Voice input error: {str(e)[:80]}")
        finally:
            self.mic_indicator.setText("")
            self.mic_btn.setChecked(False)

    def _on_tts_started(self):
        """Handle TTS playback start."""
        self.tts_indicator.setText("🗣 Speaking...")
        self.stop_tts_btn.setEnabled(True)

    def _on_tts_finished(self):
        """Handle TTS playback completion."""
        self.tts_indicator.setText("")
        self.stop_tts_btn.setEnabled(False)

    def _stop_tts(self):
        """Stop ongoing TTS playback."""
        # Placeholder for actual TTS cancellation logic
        self._on_tts_finished()

    def _toggle_global_pause(self):
        """Toggle the global pause switch for all automations."""
        from jarvis.automation.permissions import get_global_pause_manager
        pause_mgr = get_global_pause_manager()
        current = pause_mgr.is_paused
        new_state = not current
        pause_mgr.set_paused(new_state, reason="User toggle from main panel")
        self.global_pause_btn.setText(f"Global Pause: {'ON' if new_state else 'OFF'}")
        self.global_pause_btn.setChecked(new_state)
        self.automation_status.setText(f"Automations: {'paused' if new_state else 'monitoring'}")
        # Notify notification center
        from jarvis.automation.notifications import get_notification_center
        nc = get_notification_center()
        asyncio.create_task(nc.send_global_pause_toggle(new_state))

    def _list_automations(self):
        """List all stored automations."""
        from jarvis.automation.automation_store import AutomationStore
        import asyncio
        try:
            store = AutomationStore(device_id=self.device_id, jwt_token=self.jwt_token)
            asyncio.create_task(self._list_automations_async(store))
        except Exception as e:
            self._append_chat_text(f"⚠️ Error listing automations: {str(e)[:80]}")

    async def _list_automations_async(self, store: AutomationStore):
        """Async helper to list automations."""
        automations = await store.list_automations()
        if automations:
            lines = [f"Auto ID: {a.get('automation_id', 'N/A')}, Name: {a.get('name', 'N/A')}, "
                     f"Schedule: {a.get('schedule_type', 'N/A')}, Risk: {a.get('risk_level', 'N/A')}"
                     for a in automations]
            self.automations_list.setText("\n".join(lines))
        else:
            self.automations_list.setText("No automations found.")

    def _create_automation_ui(self):
        """Open UI for creating a new automation."""
        # Simple input dialog for automation creation
        from PySide6.QtWidgets import QInputDialog, QLineEdit, QDialog, QVBoxLayout, QLabel, QTextEdit, QPushButton
        dialog = QDialog(self)
        dialog.setWindowTitle("Create Automation")
        dialog.resize(400, 300)
        layout = QVBoxLayout(dialog)

        name_label = QLabel("Automation Name:")
        layout.addWidget(name_label)
        name_input = QLineEdit()
        name_input.setPlaceholderText("e.g., 'Morning Roblox Project Summary'")
        layout.addWidget(name_input)

        desc_label = QLabel("Description:")
        layout.addWidget(desc_label)
        desc_input = QTextEdit()
        desc_input.setMaximumHeight(80)
        desc_input.setPlaceholderText("Describe what this automation should do")
        layout.addWidget(desc_input)

        skill_label = QLabel("Skill Name:")
        layout.addWidget(skill_label)
        skill_input = QLineEdit()
        skill_input.setPlaceholderText("e.g., roblox_development, file_assistant")
        layout.addWidget(skill_input)

        # Risk level selection
        risk_label = QLabel("Risk Level (1=auto, 2=demo, 3=10s+confirm, 4=critical):")
        layout.addWidget(risk_label)
        risk_input = QLineEdit()
        risk_input.setPlaceholderText("1-4")
        risk_input.setText("2")
        layout.addWidget(risk_input)

        def create():
            name = name_input.text().strip()
            description = desc_input.toPlainText().strip()
            skill = skill_input.text().strip()
            risk = int(risk_input.text().strip()) if risk_input.text().strip().isdigit() else 2
            if not name:
                return
            # Create the automation via the automation manager
            import asyncio
            try:
                from jarvis.automation.automation_actions import AutomationActions
                from jarvis.automation.engine import get_automation_engine

                actions = AutomationActions(device_id=self.device_id, jwt_token=self.jwt_token)
                engine = get_automation_engine(device_id=self.device_id, jwt_token=self.jwt_token)

                # Use natural language parsing for the request
                request = f"every morning at 7 AM prepare a summary of my active Roblox projects and remind me what I should work on"
                autom = asyncio.run(actions.create_automation_from_natural_language(
                    request, name, description, skill, risk
                ))
                if autom:
                    # Persist to store
                    import asyncio
                    store = AutomationStore(device_id=self.device_id, jwt_token=self.jwt_token)
                    asyncio.create_task(store.create_automation(autom))
                    self._append_chat_text(f"✅ Automation created: {name}")
                else:
                    self._append_chat_text("❌ Failed to create automation")
            except Exception as e:
                self._append_chat_text(f"⚠️ Error creating automation: {str(e)[:80]}")
            dialog.accept()

        btn = QPushButton("Create")
        btn.clicked.connect(create)
        layout.addWidget(btn)

        dialog.accepted.connect(create)
        dialog.rejected.connect(dialog.reject)
        dialog.exec()

    def _delete_automation_ui(self):
        """Delete a selected automation."""
        from jarvis.automation.automation_store import AutomationStore
        import asyncio
        text = self.automations_list.toPlainText()
        if not text or text == "No automations found.":
            self._append_chat_text("No automations to delete.")
            return
        # Get the first line or selected automation ID
        lines = text.split("\n")
        first_line = lines[0] if lines else ""
        auto_id = first_line.split(",")[0].split(":")[1].strip() if ":" in first_line else ""
        if not auto_id:
            self._append_chat_text("Please select an automation to delete.")
            return
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Delete Automation")
        dialog.setText(f"Delete automation ID: {auto_id}?")
        dialog.setInformativeText("This will remove the automation from storage and prevent future execution.")
        dialog.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        reply = dialog.exec()
        if reply == QMessageBox.Yes:
            try:
                store = AutomationStore(device_id=self.device_id, jwt_token=self.jwt_token)
                asyncio.create_task(self._delete_automation_async(store, auto_id))
                self._append_chat_text(f"🗑️ Deleting automation {auto_id}...")
            except Exception as e:
                self._append_chat_text(f"⚠️ Error scheduling deletion: {str(e)[:80]}")

    async def _delete_automation_async(self, store: AutomationStore, automation_id: str):
        """Async helper to delete automation."""
        result = await store.delete_automation(automation_id)
        if result:
            self._append_chat_text(f"✅ Automation {automation_id} deleted.")
        else:
            self._append_chat_text(f"❌ Automation {automation_id} not found.")

    # ══════════════════════════════════════════════════════════════
    # Utility Methods
    # ═══════════════════════════════════════════════════════════════

    def _append_chat_text(self, text: str, replace_last: bool = False):
        """Thread-safe chat text appender (via queued signal)."""
        if replace_last:
            # Simple way to "replace" for streaming:
            # move cursor to start of last block and replace
            cursor = self.chat_area.textCursor()
            cursor.movePosition(cursor.End)
            cursor.select(cursor.BlockUnderCursor)
            cursor.removeSelectedText()
            # If cursor is at the very beginning, don't insert extra newline
            if not cursor.atStart():
                cursor.insertBlock()
            cursor.insertText(text)
        else:
            self.chat_area.append(text)

    def _set_status(self, text: str):
        """Update the status bar text."""
        self.status_label.setText(text)


# ══════════════════════════════════════════════════════════════
# Entry Point
# ═══════════════════════════════════════════════════════════════

def main():
    """Run the JARVIS desktop application."""
    # Ensure QApplication instance exists (important for PySide6)
    app = QApplication.instance() or QApplication(sys.argv)

    # Set application properties
    app.setApplicationName("JARVIS")
    app.setOrganizationName("JarvisProject")

    # Create and show main window
    window = JarvisDesktop()
    window.show()

    # Start event loop
    return app.exec()


if __name__ == "__main__":
    main()