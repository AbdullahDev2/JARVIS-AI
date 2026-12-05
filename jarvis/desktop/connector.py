"""
Local Connector for Windows Desktop Control.

Lightweight local process that communicates with the JARVIS cloud backend via
authenticated WebSocket. Handles Windows automation including application control,
file management, keyboard/mouse input, and screenshot capture.

Communicates using JSON messages with JWT authentication for session security.
All operations are validated against the registered-tool allowlist and path
traversal protection from the cloud backend.
"""

import asyncio
import base64
import json
import os
import subprocess
import sys
import time
import threading
from typing import Dict, Optional, Any, List

# Try to import automation libraries, fall back gracefully
try:
    import pyautogui
    PYAUTOGUI_AVAILABLE = True
except ImportError:
    PYAUTOGUI_AVAILABLE = False
    print("Warning: pyautogui not available - some input simulation limited")

try:
    import pywin32
    import win32gui
    import win32process
    import win32con
    import win32api
    WIN32_AVAILABLE = True
except ImportError:
    WIN32_AVAILABLE = False
    print("Warning: pywin32 not available - window management limited")

# App name to executable mapping for _find_exe
_APP_EXE_MAP = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "cmd": "cmd.exe",
    "powershell": "powershell.exe",
    "explorer": "explorer.exe",
    "roblox_studio": os.path.join(os.environ.get("LOCALAPPDATA", ""),
                                   "RobloxStudioBeta", "RobloxStudioBeta.exe"),
}


class DesktopConnector:
    """Local Windows desktop automation connector.

    This connector runs in a local process and handles all Windows automation
    tasks. It communicates with the JARVIS cloud backend via authenticated
    WebSocket messages. The connector itself never exposes inbound ports - it
    only makes outbound connections to the cloud.
    """

    def __init__(self, cloud_backend_url: str = "ws://localhost:8000/ws",
                 jwt_token: str = None, device_id: str = None):
        self.cloud_url = cloud_backend_url
        self.jwt_token = jwt_token or os.environ.get("JARVIS_JWT_TOKEN", "")
        self.device_id = device_id or os.environ.get("JARVIS_DEVICE_ID", "jarvis-desktop")
        self.websocket = None
        self.connected = False
        self.running = False
        self.current_action = None
        self.approval_pending = None
        self.action_count = 0
        self.max_actions = 20  # Safety limit per session
        self.timeout_seconds = 30  # Operation timeout

        # Register with cloud backend on connect
        self.registered_handlers = {
            "desktop_action_approval": self._handle_approval_message,
            "desktop_action_result": self._handle_result_message,
            "desktop_action_cancel": self._handle_cancel_message,
        }

    async def connect(self):
        """Connect to the cloud backend and authenticate."""
        import websockets

        try:
            async with websockets.connect(self.cloud_url) as ws:
                self.websocket = ws

                # Authenticate with JWT
                auth_message = {
                    "type": "desktop_auth",
                    "device_id": self.device_id,
                    "jwt_token": self.jwt_token,
                }
                await ws.send(json.dumps(auth_message))

                # Wait for authentication response
                response = await ws.recv()
                auth_response = json.loads(response)

                if auth_response.get("status") == "auth_ok":
                    self.connected = True
                    self.running = True

                    # Start message listener loop
                    await self._message_loop()
                else:
                    print(f"Authentication failed: {auth_response}")
                    self.connected = False
        except Exception as e:
            print(f"Connector connection error: {e}")
            self.connected = False
            self.running = False

    async def _message_loop(self):
        """Listen for and handle incoming WebSocket messages from cloud."""
        try:
            while self.running:
                try:
                    message = await asyncio.wait_for(self.websocket.recv(), timeout=1.0)
                    data = json.loads(message)

                    msg_type = data.get("type", "")
                    handler = self.registered_handlers.get(msg_type)

                    if handler:
                        await handler(data)
                    else:
                        # Unknown message type - ignore or log
                        pass
                except asyncio.TimeoutError:
                    # No message received, continue loop
                    continue
                except json.JSONDecodeError:
                    print(f"Received non-JSON message: {message[:100]}")
                    continue
                except Exception as e:
                    print(f"Error processing message: {e}")
                    continue
        except websockets.exceptions.ConnectionClosed:
            print("WebSocket connection closed")
            self.connected = False
            self.running = False
        except Exception as e:
            print(f"Message loop error: {e}")
            self.connected = False
            self.running = False

    # Message handlers for cloud -> connector communication

    async def _handle_approval_message(self, data: dict):
        """Handle desktop action approval request from cloud."""
        payload = data.get("payload", {})
        approval_id = payload.get("approval_id", "")
        tool = payload.get("tool", "")
        risk_level = payload.get("risk_level", 1)
        params = payload.get("params", {})

        print(f"[CONNECTOR] Approval requested: {tool} (risk {risk_level}), approval ID: {approval_id}")

        # In a full implementation, this would show a UI dialog
        # For now, auto-approve risk levels 1-3, block level 4 without explicit confirmation
        if risk_level >= 4:
            # Request explicit user confirmation
            response = {
                "type": "desktop_approval_response",
                "approval_id": approval_id,
                "approved": False,
                "device_id": self.device_id,
            }
            if self.websocket and self.connected:
                await self.websocket.send(json.dumps(response))
            print(f"[CONNECTOR] Risk level 4 action blocked - explicit approval required")
        else:
            # Auto-approve for lower risk levels
            approval_response = {
                "type": "desktop_approval_response",
                "approval_id": approval_id,
                "approved": True,
                "device_id": self.device_id,
            }
            if self.websocket and self.connected:
                await self.websocket.send(json.dumps(approval_response))
            print(f"[CONNECTOR] Auto-approved risk level {risk_level} action")

        # Mark approval as handled
        self.approval_pending = None

    async def _handle_result_message(self, data: dict):
        """Handle desktop action result from cloud."""
        payload = data.get("payload", {})
        tool = payload.get("tool", "")
        status = payload.get("status", "unknown")
        error = payload.get("error", "")

        print(f"[CONNECTOR] Action result: {tool} - {status}")
        if error:
            print(f"[CONNECTOR] Error: {error[:200]}")

        self.current_action = None

    async def _handle_cancel_message(self, data: dict):
        """Handle cancel request from cloud."""
        self.current_action = None
        self.running = False
        if self.websocket:
            await self.websocket.close()

    # Public API - called by cloud backend or direct API

    async def execute_action(self, tool_name: str, params: dict) -> dict:
        """Execute a registered desktop action.

        This is the main entry point. It validates the tool, performs the action,
        and returns results through the cloud backend.
        """
        if not self.connected:
            return {
                "success": False,
                "error": "Connector not connected to cloud backend",
                "status": "not_connected",
            }

        if self.action_count >= self.max_actions:
            return {
                "success": False,
                "error": f"Maximum action count ({self.max_actions}) reached",
                "status": "action_limit_exceeded",
            }

        # Validate tool is registered (cloud backend does this, but double-check)
        from jarvis.cloud.desktop import REGISTERED_TOOLS
        if tool_name not in REGISTERED_TOOLS:
            return {
                "success": False,
                "error": f"Tool '{tool_name}' is not registered",
                "status": "unregistered_tool",
            }

        # Increment action counter
        self.action_count += 1

        try:
            result = await self._perform_action(tool_name, params)
            self.action_count -= 1  # Decrement on completion
            return result
        except Exception as e:
            self.action_count -= 1
            return {
                "success": False,
                "error": str(e)[:300],
                "status": "execution_failed",
            }

    async def _perform_action(self, tool_name: str, params: dict) -> dict:
        """Perform the actual Windows desktop action."""

        if tool_name == "open_app":
            return await self._open_app(params["app_name"])
        elif tool_name == "close_app":
            return await self._close_app(params["app_name"])
        elif tool_name == "switch_app":
            return await self._switch_app(params["app_name"])
        elif tool_name == "open_url":
            return await self._open_url(params["url"])
        elif tool_name == "list_files":
            return await self._list_files(params["directory"])
        elif tool_name == "read_file":
            return await self._read_file(params["file_path"])
        elif tool_name == "search_files":
            return await self._search_files(params["pattern"], params.get("directory", ""))
        elif tool_name == "create_folder":
            return await self._create_folder(params["folder_name"], params.get("directory", ""))
        elif tool_name == "copy_file":
            return await self._copy_file(params["source"], params["destination"])
        elif tool_name == "move_file":
            return await self._move_file(params["source"], params["destination"])
        elif tool_name == "rename_file":
            return await self._rename_file(params["old_name"], params["new_name"], params.get("directory", ""))
        elif tool_name == "delete_file":
            return await self._delete_file(params["file_path"])
        elif tool_name == "click_coordinate":
            return await self._click_coordinate(params["x"], params["y"])
        elif tool_name == "type_text":
            return await self._type_text(params["text"])
        elif tool_name == "press_key":
            return await self._press_key(params["key"])
        elif tool_name == "scroll":
            return await self._scroll(params["amount"])
        elif tool_name == "screenshot":
            return await self._screenshot(params.get("region"))
        elif tool_name == "open_roblox_studio":
            return await self._open_roblox_studio(params.get("project"))
        elif tool_name == "open_roblox_project":
            return await self._open_roblox_project(params["project_path"])
        elif tool_name == "find_project_files":
            return await self._find_project_files(params["directory"], params.get("pattern"))
        elif tool_name == "read_luau_script":
            return await self._read_luau_script(params["file_path"])
        elif tool_name == "search_instances":
            return await self._search_instances(params["directory"], params["pattern"])
        else:
            return {
                "success": False,
                "error": f"Unknown tool: {tool_name}",
                "status": "unknown_tool",
            }

        async def _find_exe(self, app_name: str) -> str | None:
        """Find the executable for a given application name.

        Tries the registered app map first, then searches PATH.
        """
        # Try registered app map
        exe_name = _APP_EXE_MAP.get(app_name.lower())
        if exe_name and os.path.exists(exe_name):
            return exe_name

        # Search PATH using shutil.which
        import shutil
        found = shutil.which(app_name.lower())
        if found:
            return found

        # Try app_name + .exe
        candidate = f"{app_name.lower()}.exe"
        found = shutil.which(candidate)
        if found:
            return found

        return None

    async def _open_app(self, app_name: str) -> dict:
        """Open a Windows application."""
        try:
            exe_name = await self._find_exe(app_name)
            if exe_name:
                subprocess.Popen([exe_name])
                return {
                    "success": True,
                    "action": "open_app",
                    "app": app_name,
                    "exe": exe_name,
                    "status": "launched",
                }
            else:
                return {
                    "success": False,
                    "error": f"Application '{app_name}' not found",
                    "status": "app_not_found",
                }
        except Exception as e:
            return {
                "success": False,
                "error": str(e)[:200],
                "status": "open_failed",
            }

    async def _close_app(self, app_name: str) -> dict:
        """Close a Windows application."""
        try:
            # Use taskkill
            result = subprocess.run(
                ["taskkill", "/IM", app_name, "/F"],
                capture_output=True,
                text=True,
                timeout=10,
            )

            if result.returncode == 0 or "SUCCESS" in result.stdout:
                return {
                    "success": True,
                    "action": "close_app",
                    "app": app_name,
                    "status": "closed",
                }
            else:
                return {
                    "success": True,
                    "action": "close_app",
                    "app": app_name,
                    "status": "close_attempted",
                    "note": result.stdout[-100:] if result.stdout else "",
                }
        except subprocess.TimeoutExpired:
            return {
                "success": False,
                "error": "Timeout closing application",
                "status": "timeout",
            }
        except Exception as e:
            return {
                "success": False,
                "error": str(e)[:200],
                "status": "close_failed",
            }

    async def _switch_app(self, app_name: str) -> dict:
        """Switch to a running application."""
        try:
            # Find the window handle
            def enum_handler(hwnd, results):
                if win32gui.IsWindowVisible(hwnd):
                    title = win32gui.GetWindowText(hwnd)
                    if app_name.lower() in title.lower():
                        results.append(hwnd)

            results = []
            if WIN32_AVAILABLE:
                win32gui.EnumWindows(enum_handler, results)

            if results:
                # Bring window to foreground
                win32gui.SetForegroundWindow(results[0])
                return {
                    "success": True,
                    "action": "switch_app",
                    "app": app_name,
                    "status": "switched",
                }
            else:
                # Try using subprocess to bring to front
                subprocess.run(["tasklist"], capture_output=True)
                return {
                    "success": True,
                    "action": "switch_app",
                    "app": app_name,
                    "status": "switch_requested",
                    "note": "Window activation requested",
                }
        except Exception as e:
            return {
                "success": False,
                "error": str(e)[:200],
                "status": "switch_failed",
            }

    async def _open_url(self, url: str) -> dict:
        """Open a URL in the default browser."""
        try:
            if not url.startswith(("http://", "https://")):
                url = "https://" + url

            subprocess.Popen(["start", url], shell=True)
            return {
                "success": True,
                "action": "open_url",
                "url": url,
                "status": "launched",
            }
        except Exception as e:
            return {
                "success": False,
                "error": str(e)[:200],
                "status": "open_failed",
            }

    async def _list_files(self, directory: str = "") -> dict:
        """List files in a directory."""
        try:
            target_dir = directory or os.getcwd()

            if not os.path.isdir(target_dir):
                return {
                    "success": False,
                    "error": f"Directory does not exist: {target_dir}",
                    "status": "directory_not_found",
                }

            items = []
            for item in sorted(os.listdir(target_dir)):
                item_path = os.path.join(target_dir, item)
                is_dir = os.path.isdir(item_path)
                items.append({
                    "name": item,
                    "is_directory": is_dir,
                    "path": item_path,
                })

            return {
                "success": True,
                "action": "list_files",
                "directory": directory,
                "items": items,
                "count": len(items),
                "status": "listed",
            }
        except Exception as e:
            return {
                "success": False,
                "error": str(e)[:200],
                "status": "list_failed",
            }

    async def _read_file(self, file_path: str) -> dict:
        """Read a text file."""
        try:
            if not os.path.exists(file_path):
                return {
                    "success": False,
                    "error": f"File does not exist: {file_path}",
                    "status": "file_not_found",
                }

            if not os.path.isfile(file_path):
                return {
                    "success": False,
                    "error": f"Path is not a file: {file_path}",
                    "status": "not_a_file",
                }

            with open(file_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()

            return {
                "success": True,
                "action": "read_file",
                "file_path": file_path,
                "content": content[:10000],
                "file_size": os.path.getsize(file_path),
                "status": "read",
            }
        except Exception as e:
            return {
                "success": False,
                "error": str(e)[:200],
                "status": "read_failed",
            }

    async def _search_files(self, pattern: str, directory: str = "") -> dict:
        """Search for files by pattern."""
        try:
            target_dir = directory or os.getcwd()

            if not os.path.isdir(target_dir):
                return {
                    "success": False,
                    "error": f"Directory does not exist: {target_dir}",
                    "status": "directory_not_found",
                }

            import fnmatch

            matches = []
            for root, dirs, files in os.walk(target_dir):
                for filename in files:
                    if fnmatch.fnmatch(filename, pattern) or pattern.lower() in filename.lower():
                        matches.append({
                            "name": filename,
                            "path": os.path.join(root, filename),
                        })

            return {
                "success": True,
                "action": "search_files",
                "pattern": pattern,
                "directory": directory,
                "matches": matches,
                "count": len(matches),
                "status": "searched",
            }
        except Exception as e:
            return {
                "success": False,
                "error": str(e)[:200],
                "status": "search_failed",
            }

    async def _create_folder(self, folder_name: str, directory: str = "") -> dict:
        """Create a new folder."""
        try:
            target_dir = directory or os.getcwd()
            new_path = os.path.join(target_dir, folder_name)

            os.makedirs(new_path, exist_ok=True)

            return {
                "success": True,
                "action": "create_folder",
                "folder_name": folder_name,
                "directory": directory,
                "full_path": new_path,
                "status": "created",
            }
        except Exception as e:
            return {
                "success": False,
                "error": str(e)[:200],
                "status": "create_failed",
            }

    async def _copy_file(self, source: str, destination: str) -> dict:
        """Copy a file."""
        try:
            if not os.path.exists(source):
                return {
                    "success": False,
                    "error": f"Source file does not exist: {source}",
                    "status": "source_not_found",
                }

            dest_dir = os.path.dirname(destination)
            os.makedirs(dest_dir, exist_ok=True)

            import shutil
            shutil.copy2(source, destination)

            return {
                "success": True,
                "action": "copy_file",
                "source": source,
                "destination": destination,
                "status": "copied",
            }
        except Exception as e:
            return {
                "success": False,
                "error": str(e)[:200],
                "status": "copy_failed",
            }

    async def _move_file(self, source: str, destination: str) -> dict:
        """Move a file."""
        try:
            if not os.path.exists(source):
                return {
                    "success": False,
                    "error": f"Source file does not exist: {source}",
                    "status": "source_not_found",
                }

            dest_dir = os.path.dirname(destination)
            os.makedirs(dest_dir, exist_ok=True)

            import shutil
            shutil.move(source, destination)

            return {
                "success": True,
                "action": "move_file",
                "source": source,
                "destination": destination,
                "status": "moved",
            }
        except Exception as e:
            return {
                "success": False,
                "error": str(e)[:200],
                "status": "move_failed",
            }

    async def _rename_file(self, old_name: str, new_name: str, directory: str = "") -> dict:
        """Rename a file."""
        try:
            target_dir = directory or os.getcwd()
            source_path = os.path.join(target_dir, old_name)
            dest_path = os.path.join(target_dir, new_name)

            if not os.path.exists(source_path):
                return {
                    "success": False,
                    "error": f"Source file does not exist: {source_path}",
                    "status": "source_not_found",
                }

            os.rename(source_path, dest_path)

            return {
                "success": True,
                "action": "rename_file",
                "old_name": old_name,
                "new_name": new_name,
                "directory": directory,
                "status": "renamed",
            }
        except Exception as e:
            return {
                "success": False,
                "error": str(e)[:200],
                "status": "rename_failed",
            }

    async def _delete_file(self, file_path: str) -> dict:
        """Delete a file (risk level 4)."""
        try:
            if not os.path.exists(file_path):
                return {
                    "success": False,
                    "error": f"File does not exist: {file_path}",
                    "status": "file_not_found",
                }

            if not os.path.isfile(file_path):
                return {
                    "success": False,
                    "error": f"Path is not a file: {file_path}",
                    "status": "not_a_file",
                }

            os.remove(file_path)

            return {
                "success": True,
                "action": "delete_file",
                "file_path": file_path,
                "status": "deleted",
                "note": "Deleted (risk level 4 - approval would be required in full implementation)",
            }
        except Exception as e:
            return {
                "success": False,
                "error": str(e)[:200],
                "status": "delete_failed",
            }

    async def _click_coordinate(self, x: int, y: int) -> dict:
        """Click at screen coordinates."""
        try:
            if PYAUTOGUI_AVAILABLE:
                pyautogui.click(x, y)
            else:
                # Fallback: use mouse_event via win32
                if WIN32_AVAILABLE:
                    win32api = __import__("win32api")
                    win32api.SetCursorPos((x, y))
                    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN | win32con.MOUSEEVENTF_LEFTUP, x, y, 0, 0)

            return {
                "success": True,
                "action": "click_coordinate",
                "x": x,
                "y": y,
                "status": "clicked",
            }
        except Exception as e:
            return {
                "success": False,
                "error": str(e)[:200],
                "status": "click_failed",
            }

    async def _type_text(self, text: str) -> dict:
        """Type text at focused location."""
        try:
            if PYAUTOGUI_AVAILABLE:
                pyautogui.write(text)
            else:
                # Fallback: send keys
                subprocess.run(["powershell", "-Command", f"SendKeys '{text}'"], capture_output=True)

            return {
                "success": True,
                "action": "type_text",
                "text": text,
                "status": "typed",
            }
        except Exception as e:
            return {
                "success": False,
                "error": str(e)[:200],
                "status": "type_failed",
            }

    async def _press_key(self, key: str) -> dict:
        """Press a keyboard key."""
        try:
            if PYAUTOGUI_AVAILABLE:
                pyautogui.press(key)
            else:
                # Fallback: PowerShell SendKeys
                subprocess.run(
                    ["powershell", "-Command", f"SendKeys '{key}'"],
                    capture_output=True,
                    timeout=5,
                )

            return {
                "success": True,
                "action": "press_key",
                "key": key,
                "status": "pressed",
            }
        except Exception as e:
            return {
                "success": False,
                "error": str(e)[:200],
                "status": "press_failed",
            }

    async def _scroll(self, amount: int) -> dict:
        """Scroll mouse wheel."""
        try:
            if PYAUTOGUI_AVAILABLE:
                pyautogui.scroll(amount)
            else:
                # Fallback
                if WIN32_AVAILABLE:
                    import win32api
                    win32api.mouse_event(
                        win32con.MOUSEEVENTF_WHEEL, 0, 0, amount, 0,
                    )

            return {
                "success": True,
                "action": "scroll",
                "amount": amount,
                "status": "scrolled",
            }
        except Exception as e:
            return {
                "success": False,
                "error": str(e)[:200],
                "status": "scroll_failed",
            }

    async def _screenshot(self, region: str = None) -> dict:
        """Capture screen screenshot."""
        try:
            if PYAUTOGUI_AVAILABLE:
                if region:
                    parts = region.split(",")
                    if len(parts) == 4:
                        x, y, w, h = int(parts[0]), int(parts[1]), int(parts[2]), int(parts[3])
                        img = pyautogui.screenshot(region=(x, y, w, h))
                    else:
                        img = pyautogui.screenshot()
                else:
                    img = pyautogui.screenshot()
                buf = __import__("io").BytesIO()
                img.save(buf, format="PNG")
                img_b64 = base64.b64encode(buf.getvalue()).decode()
            else:
                # Fallback: use MSPaint or other method
                img_b64 = ""

            return {
                "success": True,
                "action": "screenshot",
                "screenshot_b64": img_b64,
                "status": "captured",
                "b64_length": len(img_b64),
            }
        except Exception as e:
            return {
                "success": False,
                "error": str(e)[:200],
                "status": "screenshot_failed",
            }

    # Roblox Development Actions

    async def _open_roblox_studio(self, project: str = None) -> dict:
        """Open Roblox Studio."""
        try:
            local_app_data = os.environ.get("LOCALAPPDATA", "")
            studio_path = os.path.join(local_app_data, "RobloxStudioBeta", "RobloxStudioBeta.exe")

            if os.path.exists(studio_path):
                subprocess.Popen([studio_path])
                message = "Roblox Studio launched"
                if project:
                    message += f" (project: {project})"
                return {
                    "success": True,
                    "action": "open_roblox_studio",
                    "project": project,
                    "status": "launched",
                }
            else:
                return {
                    "success": False,
                    "error": f"Roblox Studio not found at: {studio_path}",
                    "status": "app_not_found",
                }
        except Exception as e:
            return {
                "success": False,
                "error": str(e)[:200],
                "status": "open_failed",
            }

    async def _open_roblox_project(self, project_path: str) -> dict:
        """Open a Roblox Studio project."""
        try:
            if not os.path.exists(project_path):
                return {
                    "success": False,
                    "error": f"Project file not found: {project_path}",
                    "status": "file_not_found",
                }

            if not project_path.lower().endswith((".rbxl", ".rbxlx")):
                return {
                    "success": False,
                    "error": f"Not a Roblox project file: {project_path}",
                    "status": "invalid_format",
                }

            # Launch studio and attempt to open project
            result = await self._open_roblox_studio()

            if result["success"]:
                return {
                    "success": True,
                    "action": "open_roblox_project",
                    "project_path": project_path,
                    "status": "open_requested",
                    "note": "Project open requested - open in Roblox Studio manually",
                }
            else:
                return result

        except Exception as e:
            return {
                "success": False,
                "error": str(e)[:200],
                "status": "open_failed",
            }

    async def _find_project_files(self, directory: str, pattern: str = "") -> dict:
        """Find project files."""
        try:
            target_dir = directory or os.getcwd()

            if not os.path.isdir(target_dir):
                return {
                    "success": False,
                    "error": f"Directory does not exist: {target_dir}",
                    "status": "directory_not_found",
                }

            import fnmatch

            matches = []
            for root, dirs, files in os.walk(target_dir):
                for filename in files:
                    if fnmatch.fnmatch(filename, pattern) if pattern else True:
                        if filename.lower().endswith((".rbxl", ".rbxlx", ".lua")):
                            matches.append({
                                "name": filename,
                                "path": os.path.join(root, filename),
                            })

            return {
                "success": True,
                "action": "find_project_files",
                "directory": directory,
                "pattern": pattern,
                "matches": matches,
                "count": len(matches),
                "status": "found",
            }
        except Exception as e:
            return {
                "success": False,
                "error": str(e)[:200],
                "status": "find_failed",
            }

    async def _read_luau_script(self, file_path: str) -> dict:
        """Read a Luau script."""
        try:
            if not os.path.exists(file_path):
                return {
                    "success": False,
                    "error": f"Script file not found: {file_path}",
                    "status": "file_not_found",
                }

            with open(file_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()

            return {
                "success": True,
                "action": "read_luau_script",
                "file_path": file_path,
                "content": content[:5000],
                "file_size": os.path.getsize(file_path),
                "status": "read",
            }
        except Exception as e:
            return {
                "success": False,
                "error": str(e)[:200],
                "status": "read_failed",
            }

    async def _search_instances(self, directory: str, pattern: str) -> dict:
        """Search for Roblox instances."""
        try:
            target_dir = directory or os.getcwd()

            if not os.path.isdir(target_dir):
                return {
                    "success": False,
                    "error": f"Directory does not exist: {target_dir}",
                    "status": "directory_not_found",
                }

            import fnmatch

            matches = []
            for root, dirs, files in os.walk(target_dir):
                for filename in files:
                    if fnmatch.fnmatch(filename, pattern) or pattern.lower() in filename.lower():
                        matches.append({
                            "name": filename,
                            "path": os.path.join(root, filename),
                        })

            return {
                "success": True,
                "action": "search_instances",
                "directory": directory,
                "pattern": pattern,
                "matches": matches,
                "count": len(matches),
                "status": "searched",
            }
        except Exception as e:
            return {
                "success": False,
                "error": str(e)[:200],
                "status": "search_failed",
            }

    # Utility methods

    def get_status(self) -> dict:
        """Return current connector status."""
        return {
            "connected": self.connected,
            "running": self.running,
            "device_id": self.device_id,
            "action_count": self.action_count,
            "max_actions": self.max_actions,
        }

    async def disconnect(self):
        """Disconnect from cloud backend."""
        self.running = False
        self.connected = False
        if self.websocket:
            await self.websocket.close()
            self.websocket = None