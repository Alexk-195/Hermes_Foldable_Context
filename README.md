# Lynx Blocks: persistent context trees for Hermes agents

Lynx Blocks is a Hermes Agent `ContextEngine` plugin that keeps conversation knowledge in a persistent, traceable tree. The active context is the tree frontier: `FLD` folds blocks into stubs, `SUM` creates summaries, `LOD` restores blocks, and `DRP` removes them from active context without deleting them.

The main model applies operations immediately through the `context_ops` tool. Block content is stored in read-only Markdown files; SQLite stores IDs, metadata, references, and the operation log.

Tooling: `./context.py` prints the project overview for agents (see `CLAUDE.md`). The `Lynx_Search_Agents` MCP server can search open-source agent implementations for implementation details.
