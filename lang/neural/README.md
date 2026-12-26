# Neural networks

A "language" that is written to: a proved function becomes a network that computes it exactly, and a network with whole weights can be
written back as a program. As SQL has PostgreSQL, MySQL and SQLite, neural networks have environments.

| environment | |
|---|---|
| PyTorch | a proved function written as `Linear` and `ReLU` layers in `float64`. Tested: [src/cli/tests_neural.py](../../src/cli/tests_neural.py) |
| [scikit-learn](#scikit-learn) | fitted models are read: `prove()` and `program()`. Tested: [src/cli/tests_learn.py](../../src/cli/tests_learn.py) |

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

## scikit-learn

A model that has been fitted, checked without running all inputs. No file of yours is needed besides the model:

```python
from rattle_types import learn

learn.prove(model, ranges=[(0, 1000), (0, 100)], promise=(0, 1000))   # ("proved", boxes), ("wrong", (input, answer)) or "not proved"
print(learn.program(model, "price"))                                  # the model as Python
```

Run it with the Python that has your model: `pip install git+https://github.com/punnerud/rattle-types`.

- Read: decision trees, random and extra trees, gradient boosting, linear models and `MLPRegressor` with `relu`.
- Not read: classifiers, several answers at once, pipelines and other activations. They are refused, not passed over.
- Features are whole numbers within their range. A single tree and a linear model are bounded exactly. Forests, boosting and networks
  are cut into parts until the promise is settled, and large ones end in "not proved".
- Sums of floats differ in their last digits, so a promise is held to within one part in a thousand million.

## Kept between runs

With `cache=True` (or a folder), `prove()` answers at once for a network it has proved: its name is a fingerprint of the weights, ranges and
promise. After more training it starts from the way the ranges were cut before and computes every bound anew. The folder is local and is
believed; the shared cache server does not take networks.

## What holds

- The network is exact for every whole number within the ranges of the `rattle:` line, and means nothing outside them.
- After training, only what `prove()` or `verify()` says again holds. `prove()` bounds the answer; it does not say the answer is right,
  and it gives up on networks with many inputs.
- `+`, `-`, `*` by a constant, comparisons, `min`, `max`, `abs`, `if`, loops of a known length, calls and division by a constant.
  Two values multiplied, records, lists and text are not made into a network.
