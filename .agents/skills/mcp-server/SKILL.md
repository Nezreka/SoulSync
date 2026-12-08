---
name: mcp-server
description: Use when working on SoulSync's Model Context Protocol server, tools, transport, authentication, or AI-client documentation.
---

# MCP server

SoulSync exposes MCP at `/mcp`. Implementation: `core/mcp/protocol.py` and `core/mcp/tools.py`; HTTP wiring: `api/mcp.py`. Check `web_server.py`, `Support/API.md`, and the README for enablement and client setup. MCP is disabled until enabled in Settings → System → API.

Keep tools narrowly scoped. Validate arguments, reuse existing service logic, and enforce profile permissions in code. Read-only keys must stay read-only; descriptions are not a security boundary. A lookup must not cause side effects. For actions such as requests or downloads, make intent and effect clear, honor existing permissions/approval, and return structured errors without secrets.

Test protocol separately from tools: malformed messages, unknown tools, invalid args, auth and read-only restrictions, and successful calls using fakes. Update `Support/API.md` when schemas, tools, or capabilities change.
