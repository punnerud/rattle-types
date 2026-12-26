# Translate between languages

```
rattle-types translate shop.py --to go --out shop.go
```

The functions of a file are written in Python, JavaScript, TypeScript, Java, C or Go, from a file in any language below, COBOL
and SQL too. A list that SQL counts from 1 is counted from 0 where it arrives. Names and comments follow,
and so does the `rattle:` line. An `int` without bounds is the new language's `int`; a range that does not fit in it is refused. **Only what is safe to translate is written:**

- the function must be proved: no division by 0, no index outside a list, no number that leaves its range;
- how a quotient and a rest round is written out where the two languages differ (`-7 // 2` is -4 in Python, `-7 / 2` is -3 in Go);
- what is written is checked again as code of the new language, and is left out if it is not proved there too.

There is often more than one right way to write a function. The tool picks the cheapest of those it knows, as an optimizer does:
the proof is what must hold, and the cost is what is made small. By default that is fewest imports, then fewest functions, lines and
characters; `--cost lines,characters` changes what counts first. The shorter forms are `if`/`else` as one value and a loop over the
items instead of over their places. A form is used only if every function is still proved. What a language lacks (`min` in C, division
that rounds down in Go) becomes a small function of its own above the others, with a rattle line, and is proved like them.

A function that cannot be translated is named, with its line and the reason, and the command ends with 1. Today that is whole numbers,
true and false, lists of them, `if`, loops and calls within one file. Text, records, objects, maps, errors that are thrown and lists
that grow are not translated, and neither is a class, a `package` or an `import`: the result is the functions, not the program.

[src/cli/tests_translate.py](../src/cli/tests_translate.py) translates random functions, and translates them back, and compares the
answers with each language's own compiler.
