# Atelier library over MCP

`atelier_mcp.py` is a dependency-free MCP server (stdio, JSON-RPC 2.0, one message per line, protocol
`2025-06-18`) that gives Claude Desktop, Claude Code or any MCP client read-only access to the library.

| Tool | Arguments | Returns |
|---|---|---|
| `search_library` | `query`, `k` (8), `domain` | hybrid-search passages: chunk_id, paper_id, title, page, text |
| `read_chunk` | `chunk_id` | full passage text |
| `get_paper` | `paper_id` | paper metadata, abstract, links, tags |
| `list_papers` | `domain`, `limit` (50) | papers in roadmap order; the domain list when no domain is given |
| `ask_library` | `question`, `k` (6) | cited answer from the configured Atelier brain, or the top passages when no model is reachable |

Nothing writes to the library. Logs go to stderr; stdout carries only protocol messages.

## Modes

Local, on the machine with the library (needs the repo and `requirements.txt`):

```
python atelier_mcp.py                      # the app's papers_db.sqlite
python atelier_mcp.py --db D:\lib\papers_db.sqlite
```

Remote, against a running Atelier (stdlib only, so the single file can be copied to a laptop):

```
python atelier_mcp.py --hub http://192.168.1.20:8765 --token <hub token>
```

Prefer `ATELIER_HUB_TOKEN` over `--token` so the token stays out of process listings. The token comes from
`/api/hub/info` on the desktop (see `docs/HUB.md`); `--hub http://127.0.0.1:8765` needs no token. Remote mode uses
`/api/rag/search`, `/api/rag/chunk/<id>`, `/api/papers`, `/api/papers/<id>`, `/api/stats` and `/api/rag/ask`.

## Claude Desktop

`%APPDATA%\Claude\claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "atelier": {
      "command": "python",
      "args": ["C:\\Users\\you\\atelier-of-inquiry\\atelier_mcp.py"]
    }
  }
}
```

From a laptop, through the desktop hub:

```json
{
  "mcpServers": {
    "atelier": {
      "command": "python",
      "args": ["C:\\Users\\you\\atelier_mcp.py", "--hub", "http://192.168.1.20:8765"],
      "env": { "ATELIER_HUB_TOKEN": "paste-token-here" }
    }
  }
}
```

Restart Claude Desktop after editing.

## Claude Code

```
claude mcp add atelier -- python C:\Users\you\atelier-of-inquiry\atelier_mcp.py
claude mcp add atelier -e ATELIER_HUB_TOKEN=paste-token-here -- python C:\Users\you\atelier_mcp.py --hub http://192.168.1.20:8765
```

## Testing by hand

```
echo {"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"search_library","arguments":{"query":"tokamak"}}} | python atelier_mcp.py
```
