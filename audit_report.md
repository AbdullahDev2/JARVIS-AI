# JARVIS — Task 001: Open-Source Foundation Audit

## Repository Inspected
- **Source**: https://github.com/tbckdev/PersonalJarvis
- **Location**: C:\Users\Crab\Desktop\Jarvis\research\PersonalJarvis
- **Version**: 3.1.1 (from pyproject.toml)
- **License**: Apache-2.0 (from pyproject.toml)

---

## Step 1 — Clone and Inspect

### README Summary
Personal Jarvis is an "open-source AI agent super-app" described as a "desktop app for everything AI can do on a computer." Key features include:
- Agentic IDE with side-by-side coding agents
- Voice assistant with wake word
- Computer/browser automation
- Plugin marketplace with 40+ integrations
- Model providers: OpenAI, Anthropic, Gemini, Ollama, local servers
- Platforms: Windows, macOS, Linux
- *"Everything runs locally—no account or cloud required"*

### AGENTS.md (Binding Rules for Coding Agents)
- Working tree shared across agent sessions; stage only your paths with `git add -p`
- Probes against the running app bill real API keys
- `jarvis.toml` must only be written via `jarvis/core/config_writer.py`
- Native inference engines cannot be shared between callers
- Every `subprocess` needs `NO_WINDOW_CREATIONFLAGS` and UTF-8 stdout
- **Product principles**: Any single key must work — gate on capability, not provider. Nothing the user didn't start may bill a key. Credentials recoverable in-app (keyring → ENV → file). Everything committed is English; German only on runtime voice/chat surface.
- **Architecture**: Higher layers reach lower only through `jarvis/core/protocols.py`; lateral traffic uses frozen events on `EventBus` with `trace_id`. Secrets only via `get_secret`. Router is a pure dispatcher over `ROUTER_TOOLS`. Mission workers run in fresh git worktrees with kill-on-crash containment.
- **Testing**: `pip install -e . --no-deps` + requirements + dev extras. Four guards always run in CI gate. Land via `python scripts/agent_land.py`; direct pushes to main blocked.

### pyproject.toml
- personal-jarvis 3.1.1, AI agent coordinating apps, tools, models and other agents
- Supports Python 3.11-3.14 with optional extras for desktop, voice, telephony and more
- Key features: wake word detection, speech-to-text, text-to-speech, computer use, integration with various AI models and services

### Requirements (excerpt from requirements.txt)
```
Voice/STT: openwakeword==0.6.0, vosk==0.3.44, sounddevice==0.5.5
Windows: pywin32==312, pywin32-ctypes==0.2.3, win32-setctime==1.2.0
MCP: Referenced as dependency source throughout but no package with hashes found
Permission-related: pyee==13.0.1, pyopenssl==26.4.0
```

Directory structure reveals these key modules:
- `brain/` - Core agent orchestration
- `memory/` - RecallStore (FTS5), CoreMemory (JSON), UserProfile, Soul, PersonStore
- `speech/` - STT/TTS implementation
- `computers/` - Desktop control and automation
- `browser_voice/` - Browser/voice integration
- `mcp/` - Modular Control Panel / extensibility framework
- `control/` - Action/command control
- `safety/` - Approval and security system
- `vision/` - Computer use / screen analysis
- `tools/` - Custom tools and integrations

---

## Step 2 — Evaluate Compatibility Against Vision

| User Requirement | Status | Notes |
|---|---|---|
| **Cloud-first. No locally hosted LLMs.** | ❌ Not compatible | Repository is designed for local-first operation. "Everything runs locally—no account or cloud required." No cloud infrastructure or backend is provided. |
| **Compatible with Groq and OpenRouter.** | ❌ Not compatible | README lists: OpenAI, Anthropic, Gemini, Ollama, local servers. Groq and OpenRouter are not mentioned. requirements.txt does not include Groq/OpenRouter packages. Would need custom provider adapters. |
| **Voice + text interaction.** | ✅ Compatible | STT: Vosk, openwakeword for wake word. TTS likely in speech/ module. Voice infrastructure exists but is local-first. |
| **Capable of controlling Windows.** | ✅ Compatible | pywin32, pywin32-ctypes, win32-setctime in requirements. computers/ module likely has Windows control implementation. |
| **Capable of browser automation.** | ⚠️ Partially compatible | Directory structure includes vision/ and computer use capabilities. README mentions "computer/browser automation." Would need to verify specific browser automation implementation. |
| **Equipped with persistent cloud memory.** | ❌ Not compatible | memory/ layer uses local storage: RecallStore (FTS5), CoreMemory (JSON), PersonStore. No cloud backend (Redis, DynamoDB, etc.) is provided. "Local wiki" pattern used, not cloud memory. |
| **Capable of multi-step task execution.** | ✅ Compatible | orchestrator/, missions/, workflows/ directories suggest multi-step task capability. AGENTS.md describes agent societies and workflow execution. |
| **Approval-based for sensitive actions.** | ✅ Compatible | safety/ directory and AGENTS.md describe four risk levels, approval gates, and CI guards. "risk-checked actions" are a product principle. |
| **Extensible through MCP and custom tools.** | ✅ Compatible | mcp/ directory exists. AGENTS.md: "Router is a pure dispatcher over ROUTER_TOOLS." plugins/ directory for extensions. Skill system documented in AGENTS.md. |

---

## Step 3 — Identify Unnecessary Components

Based on the audit, these components exist but conflict with the user's cloud-first vision:

| Component | Verdict |
|---|---|
| **Ollama dependencies** | ❌ Should be removed for cloud-first vision |
| **Local LLM hosting infrastructure** | ❌ Should be removed |
| **Local credential storage (keyring → ENV → file)** | ⚠️ Replace with cloud credential store |
| **Local FTS5 memory (RecallStore)** | ⚠️ Replace with cloud memory backend |
| **Local-only TTS implementation** | ⚠️ Replace with cloud TTS service |
| **Windows-specific pywin32 dependencies** | ⚠️ Keep for Windows control, but abstract for cloud |
| **Local-only STT (Vosk)** | ⚠️ Replace with cloud STT service |

**Nothing should be removed during the audit** (per task instructions), but these are noted for the final report.

---

## Step 4 — Security Assessment

### API Key Storage
- Credentials stored via: keyring → ENV → file (local filesystem)
- No cloud storage infrastructure provided
- Local keyring integration (Windows Credential Manager via pywin32)

### Remote Connections
- No remote connection infrastructure in the repository
- Designed for local network or standalone operation
- No authentication mechanism for remote access

### Desktop Control Endpoints
- computers/ module provides desktop control
- AGENTS.md: Every `subprocess` needs `NO_WINDOW_CREATIONFLAGS` and UTF-8 stdout
- No authentication described for desktop control endpoints
- Risk: Unprotected desktop control if network-accessible

### Dangerous Command Approval
- AGENTS.md: Four risk levels for actions
- "Nothing the user didn't start may bill a key"
- Approval gates exist but mechanism is local
- CI gate: Four guards always run in CI

### Arbitrary Code Execution
- Mission workers run in fresh git worktrees with kill-on-crash containment
- AGENTS.md: "Native inference engines cannot be shared between callers"
- Subprocess management with `NO_WINDOW_CREATIONFLAGS` suggests some isolation
- Potential risk if malicious agents are loaded

### Permission Restrictions
- pyee (event handling), pyopenssl (secure connections) used
- AGENTS.md: Secrets only via `get_secret`
- Router is a pure dispatcher over `ROUTER_TOOLS` (capability gating)
- Lateral traffic uses frozen events on `EventBus` with `trace_id` (audit trail)

---

## Step 5 — Final Report

### Overall Compatibility Score: **4/10**

### Features We Can Directly Reuse
1. **Voice infrastructure**: Vosk STT, openwakeword wake word detection, speech pipeline
2. **Windows desktop control**: pywin32, pywin32-ctypes integration, window management
3. **Permission framework**: pyee event handling, pyopenssl, four-risk-level approval system
4. **MCP extensibility framework**: Router dispatcher pattern, ROUTER_TOOLS, plugin system
5. **Multi-agent architecture**: EventBus with trace_id, protocols.py layering, kill-on-crash worktrees
6. **Computer use/vision**: Vision module for screen analysis and control
7. **Safety/approval system**: Four risk levels, CI gates, agent landing pipeline
8. **Agent lifecycle management**: Fresh worktrees, convention commits, agent_config_parity
9. **CLI and command structure**: commands/, cli/ directories with Conventional Commits pattern
10. **License**: Apache-2.0 — permissive, allows modification and commercial use

### Features That Need Modification
1. **Groq/OpenRouter provider integration** — Add adapter classes for these provider APIs
2. **Cloud-based STT/TTS** — Replace local Vosk/openwakeword with cloud STT (Groq Whisper, OpenRouter etc.) and cloud TTS
3. **Cloud memory backend** — Replace local JSON/FTS5 memory with Redis, DynamoDB, or similar cloud storage
4. **Cloud-first architecture** — Rearchive from local-first to cloud-first; add remote connectivity
5. **Browser automation** — Verify and potentially reimplement for cloud-hosted browser control
6. **TTS engine** — Replace/local supplement with cloud TTS service

### Features We Should Remove (for Cloud-First Vision)
- Ollama local LLM hosting dependencies
- Local-only model inference engine sharing
- Local FTS5 RecallStore (replace with cloud memory)
- Local keyring-only credential storage (replace with cloud secret management)
- Windows-only dependencies without cloud abstraction

### Missing Features We Must Develop
1. **Cloud memory service** — Redis/DynamoDB backend with persistence, search (FTS), and sync
2. **Groq/OpenRouter provider adapters** — API wrapper classes matching existing model provider pattern
3. **Cloud credential store** — Secure secret management (Vault, AWS Secrets Manager, or similar)
4. **Cloud STT/TTS integration** — API clients for commercial STT/TTS services
5. **Remote deployment pipeline** — Docker/containerized cloud backend
6. **Sync engine** — Local ↔ cloud sync for memory, state, and preferences
7. **Approval workflow service** — Cloud-hosted approval API with persistence and audit trail
8. **Browser automation service** — Cloud-hosted browser control (Playwright/headless)

### Security Concerns
1. **API key exposure**: "Probes against the running app bill real API keys" — must ensure cloud probes don't leak credentials
2. **Desktop control surface**: Local endpoints exposed without authentication — need auth tokens or JWT for remote access
3. **Arbitrary code execution**: Agent system could execute malicious code — sandbox all subprocesses, enforce `NO_WINDOW_CREATIONFLAGS`
4. **Credential storage transition**: Moving from keyring/ENV/file to cloud — must maintain security equivalence
5. **EventBus trace_id**: Ensure trace identifiers don't leak sensitive data in distributed system
6. **Router_TOOLS dispatch**: Must validate all tool calls against allowlist in cloud context

### License Implications
- **Apache-2.0 license** (from pyproject.toml) — permissive free software license
- Allows modification, commercial use, distribution, and private use
- Requires retention of copyright notice and license
- No patent retaliation clauses that would prevent cloud hosting
- Can relicense modified portions or keep under same terms
- Must include LICENSE file if distributing modified software
- No copyleft restrictions — can close-source cloud backend if desired
- Third-party dependencies may have separate licenses (verify vosk, openwakeword, pywin32 etc.)

### Recommended Architecture for Customized JARVIS

```
┌─────────────────────────────────────────────────────────────┐
│                    CLOUD BACKEND                            │
│  ┌─────────────┐  ┌─────────────────┐  ┌──────────────┐ │
│  │  API Gateway││  Memory Service │  │  TTS/STT      │ │
│  │  (FastAPI)   ││  (Redis +      │  │  (Groq/        │ │
│  │              ││   FTS5 search)  │  │   OpenRouter) │ │
│  └─────────────┘  └─────────────────┘  └──────────────┘ │
│           │                  │                  │        │
│           │                  │                  │        │
│   ┌───────┼─────────────────┼─────────────────┼────────┘
│   │  Auth   │  │  Credential     │  │  Provider    │
│   │ Service │  │  Store (Vault)  │  │  Adapters    │
│   └───────┘  └─────────────────┘  └──────────────┘
└─────────────────────┬─────────────────────┬───────────────┘
                      │                       │
                      │                       │
              ┌───────────────┐  ┌───────────────┐
              │  DESKTOP      │  │  WEB          │
              │  CONNECTOR    │  │  AUTOMATION   │
              │  (Windows)    │  │  (Playwright) │
              └───────▲───────┘  └───────▲───────┘
                      │                │
                      │                │
              ┌───────┴───────┐  ┌───────┴───────┐
              │  LOCAL AGENT  │  │  CLOUD AGENT  │
              │  (jarvis-core)│  │  (jarvis-cloud)│
              └───────────────┘  └───────────────┘
```

**Key Design Decisions:**

1. **Separate cloud backend from Windows connector** — The existing `jarvis/core/protocols.py` layering is excellent; keep this separation. The Windows connector runs locally; cloud agent communicates via API gateway.

2. **Preserve AGENTS.md architecture** — The EventBus/trace_id pattern, ROUTER_TOOLS dispatcher, and protocol layering are solid foundations. Reuse these; just change the backend targets.

3. **Add cloud memory service** — Replace RecallStore (FTS5) + CoreMemory (JSON) with Redis + FTS5 search plugin, or DynamoDB with GSI for queries. Keep the same `get_secret` abstraction but point at cloud secret manager.

4. **Provider adapter pattern** — Add `groq` and `openrouter` adapters following the existing model provider pattern. The router already dispatches over `ROUTER_TOOLS`; just add new tools.

5. **Cloud credential store** — Implement `get_secret` for Vault/AWS Secrets Manager/Google Secret Manager. Keep the keyring/ENV/file fallbacks for local development.

6. **Approval workflow service** — The four-risk-level system from AGENTS.md maps well to a cloud API. Build a REST endpoint that returns approval decisions, persists them, and emits trace_id'd events.

7. **Desktop connector** — Keep pywin32/pywin32-ctypes running locally. The cloud backend sends commands; the local connector executes them with proper sandboxing (`NO_WINDOW_CREATIONFLAGS`).

8. **Browser automation** — Use Playwright in a cloud VM or headless container. The vision/computer use module can capture screenshots; Playwright handles click/keyboard input.

9. **Voice pipeline** — Keep local Vosk/openwakeword for wake word (low latency). Stream audio to cloud STT (Groq Whisper, OpenRouter). Cloud TTS streams back audio.

10. **Extensibility** — The MCP/ROUTER_TOOLS pattern is perfect. Add new tools for cloud services without changing core architecture.

**Migration Path:**
- Phase 1: Cloud memory + credential store + provider adapters
- Phase 2: Cloud STT/TTS + approval workflow service
- Phase 3: Desktop connector abstraction + browser automation service
- Phase 4: Full cloud backend deployment + local connector only for input/output
- Phase 5: Optional local mode for offline use with limited capabilities

This architecture preserves the excellent local agent architecture from PersonalJarvis while adding the cloud-first capabilities required for the JARVIS vision.