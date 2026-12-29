"""The Keepfold terminal shell: a stdlib-only engine for full-screen text interfaces.

`cells` measures and cleans text, `canvas` is the styled grid and the screen that draws it,
`term` owns the terminal modes, `keys` turns keyboard input into key names. This is an
interface layer like `keepfold.cli`: the core never imports it. Nothing here imports another
keepfold module or a third-party package, so the first frame can be drawn within a few
tens of milliseconds of the command being typed.
"""
