# mer

[mer-lang.dev](https://mer-lang.dev) · [GitHub](https://github.com/aidencompsci/mer-lang)

mer is an experimental programming language, targeting Python for the time
being, with a likewise basic LSP.

> **Status:** mer is under active development. The language, compiler, and
> tooling are still evolving. AI coding tools were used in this language's
> development.

## Quick start

You need Python 3.14+ and [uv](https://docs.astral.sh/uv/). From the repository
root:

```sh
make test
make run tests/examples/036_semantics_smoke.mer
```

No separate install step is needed; the Makefile runs commands through `uv` in
the project environment.

### Common commands

| Command | Description |
| --- | --- |
| `make run <file.mer>` | Compile and execute a mer program |
| `make compile <file.mer>` | Print the generated Python |
| `make parse <file.mer>` | Pretty-print the parse tree |
| `make grammar-print` | Print the generated Lark grammar |
| `make test` | Parse every numbered example |

## A taste of mer

```mer
type Point {
    x: int,
    y: int,
}

fn length_squared(self: Point): self.x * self.x + self.y * self.y

fn main() {
    let points = list[Point{x: 3, y: 4}, Point{x: 1, y: 2}]
    for points let p {
        print(p.length_squared())
    }
}
```

## How it works

The AST dataclasses in [`src/ast_models.py`](src/ast_models.py) define both the
language grammar and the Python emission for each node.
[`src/grammar.py`](src/grammar.py) reflects over those dataclasses to generate
the Lark grammar. The compiler pipeline is:

```text
parse → resolve → desugar → emit Python
```

The LSP reuses the parse, resolve, and inference passes, rebuilding the whole
document on each change for simple, consistent results.

## Language server

Start the server over stdio with:

```sh
uv run --directory /path/to/mer-lang python -m src.lsp.server
```

Current LSP features include hover, member completion after `.`,
go-to-definition, find references, signature help, full document sync, and
optional type diagnostics. See
[`dev-notes/lsp-features.md`](dev-notes/lsp-features.md) for the support
matrix.

### Neovim

Requires Neovim 0.11+ and `uv`. Add the following to your Neovim configuration
(`init.lua`), replacing the path with the absolute path to this repository:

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

The server runs over stdio from this checkout. If Neovim cannot find `uv`, use
its absolute path in `cmd`. After changing the server code, restart the client
so a new server process is launched with the updated code.

## Testing

The numbered files in [`tests/examples/`](tests/examples/) form the language
corpus. Use `make test` to parse the corpus.

## Repository layout

- `src/ast_models.py` — AST nodes, grammar source, and Python emission
- `src/grammar.py` — reflects AST dataclasses into the Lark grammar
- `src/parsing.py` — parse entry points
- `src/codegen/` — resolver, type inference, desugaring, and Python backend
- `src/lsp/` — LSP server and query implementation
- `tests/examples/` — numbered language corpus and golden outputs
- `games/ninjaboard2.mer` — a small raylib game written in mer
- `everything.mer` — language design whiteboard and feature ideas
- `docs/` — source for [mer-lang.dev](https://mer-lang.dev)
- `dev-notes/` — internal plans and design notes
