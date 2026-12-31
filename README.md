# mer

## Neovim LSP

Requires Neovim 0.11+ and [`uv`](https://docs.astral.sh/uv/). Add the
following to your Neovim configuration (`init.lua`), replacing the path with
the absolute path to this repository:

```lua
-- Associate .mer files with the mer filetype.
vim.filetype.add({
  extension = { mer = "mer" },
})

vim.lsp.config("mer", {
  cmd = {
    "uv", "run", "--directory", "/absolute/path/to/mer-lang",
    "python", "-m", "src.lsp.server",
  },
  filetypes = { "mer" },
  root_markers = { ".git" },
  -- Optional: enable type diagnostics (off by default).
  settings = { mer = { diagnostics = true } },
})

vim.lsp.enable("mer")
```

The server runs over stdio from this checkout. If Neovim cannot find `uv`,
use its absolute path in `cmd`. After changing the server code, restart the
client so a new server process is launched with the updated code.
