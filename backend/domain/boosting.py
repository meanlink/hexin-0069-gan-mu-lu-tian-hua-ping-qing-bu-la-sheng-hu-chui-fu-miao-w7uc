"""Monotone histogram gradient boosting for the two simulated physical axes."""
from sklearn.ensemble import HistGradientBoostingRegressor

from core.errors import DomainError


def estimate(training, span_cm, fabric_g):
    if len(training) < 24:
        raise DomainError(409, "At least 24 synthetic sag observations are needed")
    features = [[r["span_cm"], r["fabric_g"]] for r in training]
    if not all(min(row[axis] for row in features) <= value <= max(row[axis] for row in features)
               for axis, value in enumerate((span_cm, fabric_g))):
        raise DomainError(409, "Current span or textile weight exceeds the measured training envelope")
    fit = HistGradientBoostingRegressor(
        monotonic_cst=[1, 1], max_iter=125, max_leaf_nodes=13, min_samples_leaf=6, random_state=623,
    )
    fit.fit(features, [float(r["droop_mm"]) for r in training])
    weights = sorted({max(50, fabric_g - 20), fabric_g, min(180, fabric_g + 20)})
    predictions = [{"fabric_g": weight, "predicted_mm": round(float(y), 4)}
                   for weight, y in zip(weights, fit.predict([[span_cm, n] for n in weights]))]
    expected = next(r["predicted_mm"] for r in predictions if r["fabric_g"] == fabric_g)
    return expected, predictions
