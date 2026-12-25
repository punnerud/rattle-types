"""scikit-learn models: does the answer stay within a range, for every whole input within the ranges? And the model as a program.

    from rattle_types import learn
    learn.prove(model, ranges=[(0, 1000), (0, 100)], promise=(0, 1200))
    print(learn.program(model, "price"))

Read from the fitted model, nothing is run on all inputs. Decision trees, random and extra trees, gradient boosting, linear models and
MLPRegressor with relu. Regression only: the classes of a classifier are not a range. Needs numpy, which scikit-learn brings.
"""
import math

import numpy as np

SLACK = 1e-9                                                    # sums of floats differ in their last digits from one order to another


class Unread(ValueError):
    pass


def parts(model):
    """(kind, data) of a fitted model: "trees" with (start, [(weight, tree)]), "linear" or "relu"."""
    kind = type(model).__name__
    if getattr(model, "n_outputs_", 1) != 1 or kind.endswith("Classifier") or kind == "LogisticRegression":
        raise Unread(f"{kind}: a model with one number as its answer is what is read")
    if kind in ("DecisionTreeRegressor", "ExtraTreeRegressor"):
        return "trees", (0.0, [(1.0, model.tree_)])
    if kind in ("RandomForestRegressor", "ExtraTreesRegressor"):
        return "trees", (0.0, [(1.0 / len(model.estimators_), t.tree_) for t in model.estimators_])
    if kind == "GradientBoostingRegressor":
        if type(model.init_).__name__ != "DummyRegressor":
            raise Unread("gradient boosting that starts from another model is not read")
        return "trees", (float(np.ravel(model.init_.constant_)[0]), [(model.learning_rate, t.tree_) for t in model.estimators_[:, 0]])
    if kind in ("LinearRegression", "Ridge", "Lasso", "ElasticNet"):
        if np.ndim(model.coef_) != 1:
            raise Unread(f"{kind}: a model with one number as its answer is what is read")
        return "linear", (np.asarray(model.coef_, float), float(np.ravel(model.intercept_)[0]))
    if kind == "MLPRegressor":
        if model.activation != "relu" or model.n_outputs_ != 1:
            raise Unread("an MLPRegressor is read with activation='relu' and one answer")
        return "relu", [(np.asarray(w, float), np.asarray(b, float)) for w, b in zip(model.coefs_, model.intercepts_)]
    raise Unread(f"{kind} is not read")


def reach(tree, low, high):
    """(least leaf, an input that reaches it, greatest leaf, an input that reaches it) of the whole inputs in the box."""
    best = [math.inf, None, -math.inf, None]
    todo = [(0, low, high)]
    while todo:
        node, low, high = todo.pop()
        left, right = tree.children_left[node], tree.children_right[node]
        if left < 0:
            v = float(tree.value[node][0][0])
            if v < best[0]:
                best[0], best[1] = v, low
            if v > best[2]:
                best[2], best[3] = v, low
            continue
        i, cut = tree.feature[node], math.floor(tree.threshold[node])         # a whole x: x <= 4.5 is x <= 4
        if low[i] <= cut:
            todo.append((left, low, high[:i] + (min(high[i], cut),) + high[i + 1:]))
        if high[i] > cut:
            todo.append((right, low[:i] + (max(low[i], cut + 1),) + low[i + 1:], high))
    return best


def bounds(kind, data, low, high):
    """(least, greatest) answer in the box, never narrower than the truth."""
    if kind == "trees":
        start, trees = data
        least = greatest = start
        for weight, tree in trees:
            a, _, b, _ = reach(tree, low, high)
            least, greatest = least + min(weight * a, weight * b), greatest + max(weight * a, weight * b)
        return least, greatest
    low, high = np.array(low, float), np.array(high, float)
    if kind == "linear":
        coef, start = data
        return (float(start + np.minimum(coef * low, coef * high).sum()), float(start + np.maximum(coef * low, coef * high).sum()))
    for k, (weights, bias) in enumerate(data):
        up, down = np.maximum(weights, 0), np.minimum(weights, 0)
        low, high = low @ up + high @ down + bias, high @ up + low @ down + bias
        if k < len(data) - 1:
            low, high = np.maximum(low, 0), np.maximum(high, 0)
    return float(low[0]), float(high[0])


def prove(model, ranges, promise, limit=200_000):
    """("proved", boxes looked at), ("wrong", (inputs, answer)) or ("not proved", boxes looked at), for every whole input within
    ranges = [(low, high) per feature] and promise = (least, greatest) of model.predict. "not proved" is not "right"."""
    kind, data = parts(model)
    size = getattr(model, "n_features_in_", None)
    if size != len(ranges) or any(int(a) != a or int(b) != b or a > b or max(abs(a), abs(b)) > 2 ** 24 for a, b in ranges):
        raise ValueError(f"a range (low, high) of whole numbers within 2**24 is needed for each of the {size} features")
    least, greatest = (p + s * SLACK * max(1.0, abs(p)) for p, s in zip(promise, (-1, 1)))
    todo, seen = [(tuple(int(a) for a, _ in ranges), tuple(int(b) for _, b in ranges))], 0
    while todo:
        low, high = todo.pop()
        seen += 1
        if seen > limit:
            return "not proved", seen
        middle = tuple((a + b) // 2 for a, b in zip(low, high))
        got = float(np.ravel(model.predict(np.array([middle], float)))[0])
        if not least <= got <= greatest:
            return "wrong", (middle, got)
        if low == high:
            continue
        a, b = bounds(kind, data, low, high)
        if least <= a and b <= greatest:
            continue
        if kind == "trees" and len(data[1]) == 1 or kind == "linear":          # these bounds are reached: show by which input
            if kind == "linear":
                corner = tuple(int(h if (c < 0) == (a < least) else l) for c, l, h in zip(data[0], low, high))
            else:
                r = reach(data[1][0][1], low, high)
                corner = r[1] if a < least else r[3]
            return "wrong", (corner, float(np.ravel(model.predict(np.array([corner], float)))[0]))
        widest = max(range(len(low)), key=lambda i: (high[i] - low[i]) / max(1, ranges[i][1] - ranges[i][0]))
        cut = (low[widest] + high[widest]) // 2
        todo.append((low, high[:widest] + (cut,) + high[widest + 1:]))
        todo.append((low[:widest] + (cut + 1,) + low[widest + 1:], high))
    return "proved", seen


def program(model, name="model"):
    """The model as Python. It takes whole numbers; sums of floats may differ from predict in their last digits."""
    kind, data = parts(model)
    args = [f"x{i}" for i in range(model.n_features_in_)]
    head = f"def {name}({', '.join(args)}):"
    if kind == "linear":
        return f"{head}\n    return " + " + ".join([repr(data[1]), *(f"{float(c)!r} * {x}" for c, x in zip(data[0], args) if c)]) + "\n"
    if kind == "relu":
        out, names = [head], args
        for k, (weights, bias) in enumerate(data):
            made = []
            for n in range(weights.shape[1]):
                total = " + ".join([repr(float(bias[n])), *(f"{float(w)!r} * {x}" for w, x in zip(weights[:, n], names) if w)])
                out.append(f"    v{k}_{n} = " + (f"max({total}, 0.0)" if k < len(data) - 1 else total))
                made.append(f"v{k}_{n}")
            names = made
        return "\n".join([*out, f"    return {names[0]}"]) + "\n"
    start, trees = data

    def lines(tree, node, pad):
        left, right = tree.children_left[node], tree.children_right[node]
        if left < 0:
            return [f"{pad}return {float(tree.value[node][0][0])!r}"]
        return [f"{pad}if x{tree.feature[node]} <= {math.floor(tree.threshold[node])}:", *lines(tree, left, pad + "    "), *lines(tree, right, pad)]

    if len(trees) == 1 and trees[0][0] == 1.0 and not start:
        return "\n".join([head, *lines(trees[0][1], 0, "    ")]) + "\n"
    made = ["\n".join([f"def {name}_{k}({', '.join(args)}):", *lines(tree, 0, "    ")]) for k, (_, tree) in enumerate(trees)]
    total = " + ".join([repr(start), *(f"{weight!r} * {name}_{k}({', '.join(args)})" for k, (weight, _) in enumerate(trees))])
    return "\n\n\n".join([*made, f"{head}\n    return {total}"]) + "\n"
