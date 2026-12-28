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

## A cloud model (opt-in)

Unless you set a cloud model up, every answer comes from a model on this
machine and no question leaves it. With one set up, the page shows a box under
the question, "Answer with the cloud model (<model> at <host>)". Ticked, the
question and the messages the search found for it go to that address, in one
request, or in two when the engine has to ask the model once again, and the
answer comes back; the search itself, and every read, stay here. The box is
off at every load, and the page keeps its tick in its own memory: nothing is
stored, and no question goes to the cloud without a tick on it. The tool of
`moy-mcp` never sends to the cloud.

The cloud stays off until two settings and a key file are in place. The
settings go in the environment of `just serve`:

```
MOY_CLOUD_LLM_BASE_URL=https://api.example-provider.com/v1
MOY_CLOUD_LLM_MODEL=the-name-the-provider-gives-its-model
```

The base URL is `https://` (`http://` only on this machine), a host with a port
and a path optional, and no user information, query or fragment. A provider
that does not take `json_schema` output also needs
`MOY_CLOUD_LLM_OUTPUT=json_object`.

The key is read from `data/cloud-llm-key` each time the server needs it, and
from nowhere else. Make the file empty, at mode `0600`, then write the key
into it with `cat`, which takes what you paste as text and not as a command,
so the key stays out of the shell's history:

```
install -m 600 /dev/null data/cloud-llm-key
cat > data/cloud-llm-key
```

Paste the key, press Enter, then Ctrl-D. It shows on your screen as you paste
it and may stay in the terminal's scrollback; the shell's history is what it
stays out of. It is one line of 1 to 512 ASCII characters, with no space and
no control character in it. It is never in a backup, and the log holds
neither the key nor what the provider answered. With a setting or the key
file missing, the server starts all the same and says once in its log what is
missing.

What a provider keeps of what it is sent was not read here. Read its terms
before a key goes in.
