"""One front end for many languages: tree-sitter's syntax trees, one table for each language, and the shared checker behind it.

    syntax.py     a syntax tree of any language -> one small tree of statements and expressions. What it does not know is refused
    lower.py      that tree + the `rattle:` line above the function -> shared/tree.py, with types and every obligation
    profiles.py   the tables: how a language writes things, and what its numbers, divisions and indexes do
    check.py      files -> problems, by the rule of cover (shared/cover.py)
"""
