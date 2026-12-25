# Neural networks

A "language" that is written to: a proved function becomes a network that computes it exactly, and a network with whole weights can be
written back as a program. As SQL has PostgreSQL, MySQL and SQLite, neural networks have environments.

| environment | |
|---|---|
| PyTorch | `Linear` and `ReLU` layers in `float64`. Tested: [src/cli/tests_neural.py](../../src/cli/tests_neural.py) |

No other environment is written yet.

## Install and run

```
brew install punnerud/rattle-types/rattle-types     # or: pipx install git+https://github.com/punnerud/rattle-types
pip install torch                                   # for the written file
rattle-types translate examples/fare.py --to neural --out fare_net.py
```

```python
import fare_net as f
net = f.net_fare()
f.prove(net, f.RANGES_fare, f.PROMISE_fare)      # the answer stays within what the line promises: ("proved", boxes)
f.verify(net, f.fare, f.RANGES_fare)             # every input tried against the function: ("proved", None)
print(f.program(net, "fare"))                    # the network as Python, one function per neuron
```

## What holds

- The network is exact for every whole number within the ranges of the `rattle:` line, and means nothing outside them.
- After training, only what `prove()` or `verify()` says again holds. `prove()` bounds the answer; it does not say the answer is right,
  and it gives up on networks with many inputs.
- `+`, `-`, `*` by a constant, comparisons, `min`, `max`, `abs`, `if`, loops of a known length, calls and division by a constant.
  Two values multiplied, records, lists and text are not made into a network.
