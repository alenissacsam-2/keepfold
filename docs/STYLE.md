# How Keepfold code is written

Anyone should be able to open a file in this repository and understand what it does and why. These rules keep it that way. The tools in the last section check every rule a tool can check; review catches the rest.

## Modules: one reason to change

- **A module has one job**, and you can say it in one sentence without "and". If a change to the search ranking and a change to the CLI output would both touch the same module, it does two jobs and should be two modules.
- **Size:** aim for under 800 lines; 1,200 is the hard limit (data tables and generated files excepted). A module that outgrows the limit becomes a package whose modules are named for their jobs. The package keeps the old import names, so code that imports it does not change.
- **Start with a short docstring** (3 to 10 lines, plain words): what the module does, who calls it, and the one or two rules it must keep, for example "every write goes through `keepfold.vault`".
- **Order:** docstring, imports, constants (each with a one-line meaning), public functions and classes, then private helpers. A module over 300 lines gets short section headers.

## Layers: keep the concerns apart

Keepfold has one import rule, checked by import-linter (`[tool.importlinter]` in `pyproject.toml`): the core never imports an interface. Interface modules may import anything. The table groups the modules by job; it is not enforced.

| Layer | What it does | Examples |
|---|---|---|
| Interfaces | Turn a request into calls on the core and format the answer | `cli`, `entry`, `app`, `mcp_server`, `mcp_text`, `mcp_resources`, `mcp_web_tools`, `brain_mcp`, `mcp_proxy`, `mcp_adapter`, `agent_eval`, `agent_text`, `loop_eval`, `redteam` |
| Core | The learner model, search, chat and the rules about them, including the 15 tool implementations (`tools`) and the dashboard (`dashboard`, `home`) | `prime`, `semantic`, `levels`, `review`, `chat`, `tools`, `dashboard` |
| Storage | Read and write the vault, the event log and the index | `vault`, `events`, `index_store`, `vecstore` |

- **The core never imports an interface.** If the core needs a constant or a helper that lives in `cli/` or `app/`, move it down into the core and let the interface import it from there.
- **Input and output stay at the edges.** A function that ranks pages takes pages and returns a ranking; it does not open files, print, or read config. The caller does the I/O and passes the values in, which also makes the function easy to test.
- **One place per decision.** Each rule (who may see a private page, how a level is folded, which path a client config lives at) is written once, in the lowest layer that needs it.

`lint-imports` checks the layer rule on every run.

## Functions: one task, shallow, short

- **One function, one task.** If its docstring needs "and then", split it into helpers named for each step.
- **Short:** aim for under 50 lines; 80 is the hard limit.
- **Shallow:** at most 4 nested blocks; 3 reads better. Flatten with:
  - a guard clause that returns, raises or `continue`s early, instead of wrapping the rest in `if`;
  - a helper for a loop body that does real work, named for what it does to one item;
  - a lookup table instead of a long `if`/`elif` chain on one value.
- **Simple:** cognitive complexity at most 15 per function (each branch costs more the deeper it sits), cyclomatic complexity at most 10, at most 6 `return` statements.
- **Few positional arguments:** at most 5; anything more is keyword-only (after `*`). Several values that always travel together become a dataclass.
- **Public functions have a docstring:** a one-line summary, then the arguments and the return value only where the names do not already say it.
- **Type every public signature.** A function that returns several fields returns a dataclass or a NamedTuple, not a bare tuple.

## Don't repeat yourself

- **Search before you write.** `rg` for the job's key words; a helper for it probably exists.
- **The second copy is the signal.** When a block of about five lines or more appears twice with the same meaning, move it into one helper and call it from both places.
- **Same meaning, not same text.** Two blocks that look alike but change for different reasons (say, two connectors that happen to parse dates the same way today) may stay apart. Merge code because it is one piece of knowledge, not because the characters match.
- **Shared behaviour goes in a base or a helper module named for its job,** for example `connectors/http.py` for the paging and retry loop every connector uses. Never in `utils.py`.

## Names

- **A name says what the thing is:** `page_id`, `conn`, `vectors`, `cutoff_day`, not `p`, `c`, `v`, `d`.
- One-letter names are fine only for a loop index, a one-line comprehension, a maths formula, `e` for a caught exception and `f` for a file in a short `with` block.
- **Functions are verbs** (`load_pages`, `rank_hits`); **booleans read as yes/no questions** (`is_private`, `has_vector`).
- **Use the same word for the same thing everywhere.**

## Lines

- **One statement per line.** No `if x: return y` on one line, no `;`.
- **Use a walrus (`:=`) only when it removes a repeated call** and still reads at a glance.

## Comments

- **Say why, not what.** A comment explains a reason the code cannot show: a trap, a measured number (with the benchmark that measured it), or a rule from [CLAUDE.md](../CLAUDE.md).
- **Write for a reader who has only this repository.** Do not cite internal ticket or plan ids; write the reason itself.
- No comments that repeat the code, and no commented-out code. Git keeps the history.

## Things we do not write

- A wrapper that only passes its arguments through.
- A grab-bag module named `utils`, `helpers`, `common` or `manager`.
- A second copy of a helper that already exists.
- A check for a state that cannot happen.
- A docstring that only repeats the function's name.
- `except Exception: pass` without a comment that says why ignoring the error is safe.
- An option, parameter or class "for later" that nothing uses yet.

## Tests

- **The test name states the behaviour:** `test_a_private_page_never_reaches_the_index`.
- **Shared setup lives in fixtures.** A test file over 1,200 lines is split by feature.
- Tests use only the made-up data in `tests/fixtures/`.

## Web code (TypeScript, TSX, the dashboard's JavaScript)

- **One component per file, with typed props.**
- **Logic outside the markup:** data fetching and state live in hooks; a component mostly renders.
- **Named constants instead of magic numbers.**
- The same naming, nesting and comment rules as above.

## Tools and limits

| Tool | What it checks | Run it |
|---|---|---|
| `ruff format` | One layout for every Python file | `uv run ruff format` |
| `ruff check` | Bugs, imports, simplifications, needless code | `uv run ruff check` |
| `complexipy` | Cognitive complexity per function | through `check_style.py` |
| `lint-imports` | The layer rule above | `uv run lint-imports` |
| `jscpd` | Copied blocks (Python and TypeScript) | through `check_style.py --dup` |
| `scripts/check_style.py` | File and function length, nesting, complexity, private ids; prints the metrics table | `uv run python scripts/check_style.py` |

| Limit | Value |
|---|---|
| Module length | 800 target, 1,200 hard |
| Function length | 50 target, 80 hard |
| Nested blocks | 4 |
| Cognitive complexity | 15 |
| Cyclomatic complexity | 10 |
| `return` statements | 6 |
| Positional arguments | 5 |

**How the limits apply to old code.** `scripts/style_baseline.json` records every place that broke a limit when the limits arrived. `check_style.py` fails when a file gets a new violation or an old count rises, and also when a count falls without the baseline being updated (`--update`), so every cleanup is kept and the baseline only shrinks.

## Refactoring

- **A refactor changes no behaviour.** Moving code and changing logic never share a commit; a bug found on the way gets its own fix.
- **Commands, flags, MCP tool names and schemas, config keys, file formats and HTTP routes stay as they are.**
- **A move commit only moves code**, so `git diff --color-moved` shows it. Large refactor commits are listed in `.git-blame-ignore-revs`, so `git blame` still points at the commit that wrote each line's logic. To use it: `git config blame.ignoreRevsFile .git-blame-ignore-revs`.
