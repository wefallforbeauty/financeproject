"""The ledger for an AI assistant of the user's own (docs/METHOD.md §41).

``finance mcp`` is a server of the Model Context Protocol (MCP): the user's assistant (Claude Code, Claude Desktop or
another program that speaks MCP) starts it on this computer and talks to it over its standard input and output. The
program itself asks no AI service anything and has no key for one.

- ``tools``: what the assistant can ask. The ledger is opened for reading only, by SQLite itself.
- ``statements``: the only thing it can hand in, a statement it has read; it waits as a draft (``ingest.drafts``)
  until the user has looked at it and imports it.
- ``server``: the two as an MCP server, with a few ready requests ("prompts"). Needs the package ``mcp``.
- ``connect``: how an assistant is told about the server.
"""
