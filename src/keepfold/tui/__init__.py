"""The Keepfold terminal shell: the app bare `keepfold` opens when `gate` allows it. Its start-up
work (boot), the facts its Home page shows (data) and, later, its pages. An interface layer like
`keepfold.cli` and `keepfold.app`: stdlib at import, everything heavy loaded inside a function, so
the first frame does not wait on an import."""
