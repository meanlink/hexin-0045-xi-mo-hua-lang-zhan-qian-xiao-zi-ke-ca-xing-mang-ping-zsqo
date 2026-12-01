from hashlib import sha256
import json

import numpy as np
from scipy.optimize import minimize
from scipy.special import expit


def design(row, reviewers, judge=None):
    result = [row["surface"] == "laminate", row["surface"] == "coated", row["medium"] == "dry", (row["passes"] - 3) / 2]
    return [*result, *(key == judge for key in reviewers)]


def cutpoints(values):
    return np.r_[values[0], values[0] + np.cumsum(np.exp(values[1:]))]


def likelihood(qualities, limits, labels):
    cdf = expit(limits[None, :] - qualities[:, None])
    choices = np.diff(np.column_stack((np.zeros(len(qualities)), cdf, np.ones(len(qualities)))), axis=1)
    return -np.log(np.maximum(choices[np.arange(len(labels)), labels], 1e-10)).sum()


def learn(rows, reviewers):
    features = np.asarray([design(row, reviewers, row["judge"]) for row in rows], dtype=float)
    target = np.asarray([row["ordinal"] - 1 for row in rows])
    width = features.shape[1]

    def objective(parameters):
        beta = parameters[:width]
        return likelihood(features @ beta, cutpoints(parameters[width:]), target) + 0.55 * np.dot(beta, beta)

    seed = np.r_[np.zeros(width), -1.4, 0.40, 0.40]
    fit = minimize(objective, seed, method="L-BFGS-B", bounds=[(-7, 7)] * width + [(-6, 6), (-3, 3), (-3, 3)])
    if not fit.success:
        raise ValueError("ordered_likelihood_fit_did_not_converge")
    beta = fit.x[:width]
    limits = cutpoints(fit.x[width:])
    digest = sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
    return beta, limits, digest


def estimate(row, marks, reviewers, beta, limits):
    prior = float(np.asarray(design(row, reviewers)) @ beta)
    by_judge = np.asarray([beta[4 + reviewers.index(mark["judge"])] for mark in marks])
    labels = np.asarray([mark["ordinal"] - 1 for mark in marks])

    def objective(q):
        return likelihood(q[0] + by_judge, limits, labels) + 0.28 * (q[0] - prior) ** 2

    fitted = minimize(objective, [prior], method="L-BFGS-B", bounds=[(-10, 10)])
    quality = float(fitted.x[0])
    return round(quality, 6), round(float(expit(quality - limits[1])), 6)
