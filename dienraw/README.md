# dienraw

The bottom of the tree: helpers that `moac`, `dienpy`, `hyppy`, `cril` and `fleet` all import, so each exists once. It imports none of them.

- `dienraw.out`: tables, section headers, the y/N prompt, compact markdown tables.
- `dienraw.toml`: TOML values out, TOML in with a loud error, atomic writes.
- `dienraw.query`: a named read that returns its data and a fixed sentence made from it (`Query`, `Answer`), and `show`, which prints the sentence, the data as JSON, or the list of queries; a voice or an agent takes the one it needs.

No personal paths or machine-specific config. The one dependency is `rich`, for terminal tables.
