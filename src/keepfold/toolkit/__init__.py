"""The toolkit: the owner's skills, MCP servers and design taste, served to every AI agent.

`scan` reads the skill folders and MCP config names of the AI apps on this machine; `store` keeps
the snapshot in the vault; `kinds` (rules) and `vectors` (an embedding model, when installed) tag
and rank it; `match` picks the skills for a task; `taste` reads the owner's preference lines
and the questions still open; `serve` builds the block prime and the other tools show. See
docs/tools.md ("The toolkit") for what an AI app sees.
"""
