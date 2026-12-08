from itertools import product
from random import Random


def examples():
    rng = Random(80691)
    for i, (length, weight, _) in enumerate(product(range(80, 201, 20), range(50, 181, 13), range(3)), 1):
        sag = round((length / 100)**2 * (weight / 9) + rng.uniform(-1.1, 1.1), 2)
        yield f"SIM-{i:03}", length, weight, sag


def history(conn):
    return conn.execute("SELECT * FROM sag_examples ORDER BY ref LIMIT 500").fetchall()
