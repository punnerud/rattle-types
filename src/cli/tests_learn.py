"""anyport/learn.py on fitted scikit-learn models: prove() must agree with predicting every input, and program() with predict.
Needs scikit-learn."""
import itertools
import sys
import warnings
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
import numpy as np                                                             # noqa: E402
from sklearn import ensemble, linear_model, neural_network, tree              # noqa: E402

from anyport import learn                                                      # noqa: E402


def main():
    warnings.filterwarnings("ignore")
    failed, rng = [], np.random.default_rng(1)
    makers = {"tree": lambda s: tree.DecisionTreeRegressor(max_depth=5, random_state=s),
              "forest": lambda s: ensemble.RandomForestRegressor(n_estimators=8, max_depth=4, random_state=s),
              "extra trees": lambda s: ensemble.ExtraTreesRegressor(n_estimators=8, max_depth=4, random_state=s),
              "boosting": lambda s: ensemble.GradientBoostingRegressor(n_estimators=20, max_depth=3, random_state=s),
              "linear": lambda s: linear_model.LinearRegression(),
              "mlp": lambda s: neural_network.MLPRegressor(hidden_layer_sizes=(16, 16), max_iter=400, random_state=s)}
    ranges = [(-6, 9), (0, 12), (1, 7)]
    every = np.array(list(itertools.product(*(range(a, b + 1) for a, b in ranges))), float)
    for name, make in makers.items():
        agree, asked, said_of = 0, 0, {}
        for seed in range(8):
            x = np.column_stack([rng.integers(a, b + 1, 200) for a, b in ranges]).astype(float)
            y = x[:, 0] * 3 + x[:, 1] * x[:, 2] + rng.normal(0, 3, 200)
            model = make(seed).fit(x, y)
            got = model.predict(every)
            low, high = got.min(), got.max()
            wide = (high - low) * 0.05
            for promise in ((low - wide, high + wide), (low, high), (low + wide, high), (low, high - wide), (low - 100, high + 100)):
                truth = "proved" if promise[0] - 1e-6 <= low and high <= promise[1] + 1e-6 else "wrong"
                said, more = learn.prove(model, ranges, promise)
                asked += 1
                said_of[said] = said_of.get(said, 0) + 1
                if said == truth:
                    agree += 1
                elif said != "not proved":
                    failed.append(f"{name} {seed} {promise}: {said}, and every input says {truth}")
                if said == "wrong" and abs(model.predict(np.array([more[0]], float))[0] - more[1]) > 1e-6:
                    failed.append(f"{name} {seed}: the counterexample {more} is not the model's answer")
            space = {}
            exec(learn.program(model, "m"), space)
            some = every[rng.choice(len(every), 200, replace=False)]
            mine = np.array([space["m"](*(int(v) for v in row)) for row in some])
            if not np.allclose(mine, model.predict(some), rtol=1e-9, atol=1e-8):
                failed.append(f"{name} {seed}: the program does not answer as the model")
        print(f"{'FAIL' if any(f.startswith(name) for f in failed) else 'ok  '} {name}: {agree} of {asked} as every input says ({said_of}), programs answer as predict")
    refused = 0
    x, y = every[:100], every[:100, 0]
    for model, r in ((tree.DecisionTreeClassifier().fit(x, y), ranges), (tree.DecisionTreeRegressor().fit(x, np.column_stack([y, y])), ranges),
                     (neural_network.MLPRegressor(hidden_layer_sizes=(4,), activation="tanh", max_iter=5).fit(x, y), ranges), (tree.DecisionTreeRegressor().fit(x, y), ranges[:2])):
        try:
            learn.prove(model, r, (0, 1))
        except ValueError:
            refused += 1
    if refused != 4:
        failed.append(f"only {refused} of 4 that are not to be answered were refused")
    print(f"{'ok  ' if refused == 4 else 'FAIL'} refused: a classifier, two answers, tanh, and a range too few")
    for f in failed[:8]:
        print("FAIL", f[:300])
    print(f"{len(failed)} failure(s)")
    return bool(failed)


if __name__ == "__main__":
    sys.exit(main())
