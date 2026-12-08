# Lynx agent: new context generation for agents

Exploration of a new way to build and manage the context given to an LLM in an agentic loop.

The context is continuously refactored and modified by hints the LLM returns together with each response, encoded in a short form.

Tooling: `./context.py` prints the project overview for agents (see `CLAUDE.md`). The `Lynx_Search_Agents` MCP server can search over open-source agent implementations for implementation details.
