# AI Voice Assistant Agent

## 1. Research Goal

Design and implement a unified, low-latency architecture that combines **full-duplex real-time conversation** with **asynchronous, approval-gated agentic execution**, enabling a developer to talk through problems naturally while the assistant actively codes, searches, and manages system/cloud resources in the background.

---

## 2. System Architecture

![Dual-LLM Real-Time Video AI Agent Architecture (Talker-Reasoner)](./assets/architecture.jpg)

The system separates real-time conversational streaming from tool execution so the assistant never "freezes" while running background tasks.

```text
+-----------------------------------------------------------------------+
|  LAYER 1: Real-Time Presence (Browser UI / LiveKit / WebSocket)       |
|  - Full-duplex voice streaming (interruptible)                        |
|  - Phase 1: Animated Voice Orb (Listening / Thinking / Tool / Speak)  |
|  - Phase 2: Real-Time Video Avatar (Tavus CVI / HeyGen / Simli)       |
+----------------------------------+------------------------------------+
                                   | Bidirectional Audio / Events
                                   v
+-----------------------------------------------------------------------+
|  LAYER 2: Agentic Brain & Orchestrator (FastAPI + Gemini Live API)    |
|  - Duplex LLM session with native function/tool calling               |
|  - Non-blocking (async) execution for READ & research tools           |
|  - Blocking Human-in-the-Loop (HITL) gate for WRITE / DELETE tools    |
+----------------------------------+------------------------------------+
                                   | MCP (Model Context Protocol) / REST
                                   v
+-----------------------------------------------------------------------+
|  LAYER 3: Execution & Safety Plane (Tools & Sandboxed Workers)        |
|  - Coding & Repo Tools: read_file, search_code, git_status, tests     |
|  - Windows / System Control: Allowlisted PowerShell diagnostics/CRUD  |
|  - Cloud / Drive & Web: File sync, web search (Tavily/Jina), RAG      |
|  - Security: Sandbox root, destructive-command blocklist, audit log   |
+-----------------------------------------------------------------------+
```

---

## 3. Core Capabilities

| Capability | Behavior | Execution Mode |
| :--- | :--- | :--- |
| **Full-Duplex Conversation** | Natural voice dialogue with interruption support and live transcript | Real-time streaming |
| **Background Code & Research** | Reads files, searches repositories, queries local RAG docs and web search while talking | Non-Blocking (Auto-Run) |
| **Windows & System Control** | Runs PowerShell diagnostics (`Get-Process`, `Get-Service`, `Get-PSDrive`, network checks) | Read-Only Auto-Run |
| **File, Code & Cloud CRUD** | Creates/edits files, runs terminal commands, or modifies cloud/drive resources | Blocking (Requires Approve/Deny) |
| **Audit & Traceability** | Logs every tool call, arguments, approval decision, and execution output in the UI | Persistent trace |

---

## 4. Safety & Security Model (Human-in-the-Loop)

Because an agent with system and file access introduces real operational risk, the architecture enforces a strict two-tier permission model:

- **Tier 1 — Auto-Run (Read-Only):** File reads, directory listings, web searches, RAG lookups, and allowlisted read-only PowerShell diagnostics run asynchronously without interrupting the conversation.
- **Tier 2 — Approval-Gated (Mutating):** Any file write, delete, `git push`, or state-changing PowerShell command pauses execution, surfaces an **Approve / Deny** card in the UI (showing exact command/diff preview), and executes only after explicit confirmation.
- **Hard Blocklist:** Destructive system commands (e.g., `Format-Volume`, `Stop-Computer`, `Invoke-Expression`, registry deletions) are rejected at the tool layer regardless of LLM output.

---

## 5. Tech Stack

- **Backend & Streaming:** Python 3.12+, FastAPI, WebSockets
- **LLM & Voice Engine:** Gemini Live API (`google-genai`, free tier) with OpenRouter / Ollama fallback
- **Tool Protocol:** Model Context Protocol (`fastmcp`) + modular Python tool registry
- **Web & RAG Tools:** Local Markdown RAG, Tavily / Jina Reader (free tiers)
- **Frontend:** Light-glassmorphism HTML/CSS/JS with voice-state orb, live transcript, and approval modal
- **Deployment:** Docker, Azure Container Apps (cloud API/UI) + local Windows worker for native PowerShell execution

---

## 6. Research & Build Roadmap

- **Phase 1 — Voice + Agentic Coding MVP (Current):** FastAPI + Gemini Live API duplex voice, non-blocking read/search tools, approval-gated write/PowerShell tools, and light-glassmorphism UI.
- **Phase 2 — MCP & Cloud Drive Integration:** Expose all tools over `fastmcp` (usable in VS Code / Claude Code) and add cloud/drive file workflows.
- **Phase 3 — Nora-Style Real-Time Video Avatar:** Integrate LiveKit Agents with a real-time avatar renderer (Tavus CVI / HeyGen LiveAvatar / Simli) for synchronized facial expressions and lip-sync.

---

## 7. Quick Start

```bash
# 1. Clone and enter project
git clone https://github.com/YASIR-web-hack-ese/AI-voice-assistant-agent...git
cd AI-voice-assistant-agent..

# 2. Configure environment
cp .env.example .env
# Add GEMINI_API_KEY (or OPENROUTER_API_KEY) to .env

# 3. Install dependencies & run
pip install -r requirements.txt
uvicorn app:app --reload
```

Open `http://127.0.0.1:8000` to launch the voice interface, live tool trace, and approval controls.

---

## Author

**Yasir Ali Khan** — Forward Deployed Engineer (FDE) Trainee | BS IT | Certified Ethical Hacker (CEH)
