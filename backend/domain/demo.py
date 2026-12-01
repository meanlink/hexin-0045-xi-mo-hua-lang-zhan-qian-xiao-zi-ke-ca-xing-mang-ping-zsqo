from itertools import product
from math import exp
from random import Random

SURFACES = {"matte": -0.35, "laminate": 0.8, "coated": 0.25}
JUDGES = {"J-CENTER": 0, "J-RICH": 1.2, "J-SLOW": -1.0}


def history():
    rng = Random(202645)
    cases = product(SURFACES, ("chalk","dry"), (1,3,5), JUDGES, range(4))
    for index, (surface, medium, passes, judge, _) in enumerate(cases, 1):
        eta = SURFACES[surface] + 0.42 * (passes - 3) + JUDGES[judge] - (0.65 if medium == "dry" else 0)
        chance = rng.random()
        ordinal = next((level for level, cutoff in enumerate((-1.35, 0.15, 1.35), 1)
                        if chance <= 1/(1+exp(eta-cutoff))), 4)
        yield f"WIPE-{index:03}", surface, medium, passes, judge, ordinal
