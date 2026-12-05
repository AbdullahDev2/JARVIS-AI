# Audit Compatibility Summary

**Score: 4/10** — PersonalJarvis is local-first; cloud-first requires significant adaptation.

**Reusable:** Voice infra, Windows control, permission framework, MCP pattern, multi-agent architecture, computer use, safety approvals, Apache-2.0 license.

**Needs Modification:** Groq/OpenRouter adapters, cloud STT/TTS, cloud memory, cloud credential store, browser automation.

**Must Remove/Rework:** Ollama local LLM hosting, local-only memory (FTS5/JSON), local keyring credential storage, local-firstonly assumptions.

**Must Develop:** Cloud memory service, provider adapters, cloud credential store, cloud STT/TTS, remote deployment, sync engine, approval workflow service, browser automation service.

**Architecture:** Preserve EventBus/trace_id, ROUTER_TOOLS, protocols.py layering. Add cloud backend services on top of existing local agent structure.