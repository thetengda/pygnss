# Repository instructions

## Algorithm docstrings

- When adding or changing a function or method that implements a scientific
  or numerical algorithm, include the governing equations in its Python
  docstring, including for private helpers that implement a mathematical step.
- Define the symbols and units. State relevant sign, time-system, and
  coordinate-frame conventions, as well as approximations and convergence
  or rejection criteria when they affect the result.
- Keep the equations consistent with the implemented variant and update them
  whenever that algorithm changes. A citation can supplement the equations,
  but does not replace them.
- Do not add formulas to I/O-only functions or straightforward wrappers that
  do not perform a mathematical step.
