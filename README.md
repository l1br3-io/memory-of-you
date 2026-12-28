# memory-of-you

## Using moy-mcp with an MCP client

`moy-mcp` is an MCP server on stdio with one read-only tool, `ask`. `just sync`
installs it into the project's virtual environment, and it needs the server
running on this machine (`just serve`). Add an entry to the file your client
reads, with your own absolute paths in place of the ones shown:

```json
{
  "mcpServers": {
    "memory-of-you": {
      "command": "/home/you/src/memory-of-you/.venv/bin/moy-mcp",
      "env": {"MOY_DATA_DIR": "/home/you/src/memory-of-you/data"}
    }
  }
}
```

For a host that runs `uv`: `"command": "/home/you/.local/bin/uv"`,
`"args": ["run", "--no-sync", "--directory", "/home/you/src/memory-of-you", "moy-mcp"]`,
with no `env`. A server on another port adds `MOY_MCP_SERVER_URL` to `env`
(for example `http://127.0.0.1:8001`). The SDK's page on hosts has Claude
Desktop and Cursor read a file keyed by `mcpServers` and VS Code one keyed by
`servers`; which file your client reads is for its own documentation to say.

The result is your own history, and it goes to wherever your client's model runs.
