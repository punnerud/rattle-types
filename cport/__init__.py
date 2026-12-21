"""A C adapter for rattle-types: a small subset of C, read from clang's own AST, lowered to the checking tree
(shared/tree.py). Every piece of undefined behaviour in the subset is an obligation; what the subset cannot say is
refused by name. See cport/README.md."""
