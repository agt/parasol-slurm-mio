"""One rock of the film, made on CPUs alone: rock.py NUMBER FILE

A rock is a ball whose radius differs with the direction: many waves and some
craters. For each point of its surface, rays find out how much of the sky it sees.
That is the work here, and RAYS says how much of it. The same number always gives the same rock.
"""
import multiprocessing
import os
import sys

import numpy as np

GRID = int(os.environ.get("GRID", 40))          # squares along an edge of each of the six sides
RAYS = int(os.environ.get("RAYS", 192))
STEPS, WAVES, CRATERS = 14, 90, 14


def shape(number):
    rng = np.random.default_rng(number)
    unit = lambda n: (lambda v: v / np.linalg.norm(v, axis=1, keepdims=True))(rng.normal(size=(n, 3)))
    pitch = 1.5 * 2 ** rng.uniform(0, 4.3, WAVES)
    return {"wave": (unit(WAVES) * pitch[:, None]).T, "phase": rng.uniform(0, 6.283, WAVES), "high": 0.13 / pitch ** 1.1,
            "crater": unit(CRATERS).T, "wide": rng.uniform(0.08, 0.35, CRATERS), "stretch": rng.uniform(0.6, 1.2, 3)}


def radius(s, d):
    """Of the surface, in the directions d."""
    r = 1 + np.sin(d @ s["wave"] + s["phase"]) @ s["high"]
    away = np.arccos(np.clip(d @ s["crater"], -1, 1)) / s["wide"]
    return r + (np.where(away < 1, away ** 2 - 1, 0.25 * np.exp(-6 * (away - 1))) * s["wide"] * 0.35).sum(1)


def sides():
    """Directions of all points, and the squares between them."""
    a = np.tan(np.linspace(-1, 1, GRID + 1) * np.pi / 4)
    u, v = [x.ravel() for x in np.meshgrid(a, a, indexing="ij")]
    one = np.ones_like(u)
    d = np.concatenate([np.stack(p, 1) for p in ((one, u, v), (-one, v, u), (v, one, u), (u, -one, v), (u, v, one), (v, u, -one))])
    n = GRID + 1
    i = (np.arange(GRID)[:, None] * n + np.arange(GRID)).ravel()
    quad = np.stack([i, i + n, i + n + 1, i + 1], 1)
    return d / np.linalg.norm(d, axis=1, keepdims=True), np.concatenate([quad + k * n * n for k in range(6)])


def sky(job):
    """The part of the sky that each of these points sees."""
    s, d, seed = job
    rng = np.random.default_rng(seed)
    start = d * (radius(s, d)[:, None] + 0.004)
    seen = np.zeros(len(d))
    for _ in range(RAYS):
        ray = rng.normal(size=d.shape)
        ray /= np.linalg.norm(ray, axis=1, keepdims=True)
        ray = d + 0.999 * ray                           # more rays straight up than along the ground, as light counts
        ray /= np.linalg.norm(ray, axis=1, keepdims=True)
        free = np.ones(len(d), bool)
        for k in range(1, STEPS + 1):
            p = start[free] + ray[free] * 0.9 * (k / STEPS) ** 2
            far = np.linalg.norm(p, axis=1)
            free[free] = far > radius(s, p / far[:, None])
        seen += free
    return seen / RAYS


def main(number, path):
    s, (d, _) = shape(number), sides()
    cpus = int(os.environ.get("SLURM_CPUS_PER_TASK", 1))
    parts = np.array_split(d, cpus * 4)
    with multiprocessing.Pool(cpus) as pool:
        light = np.concatenate(pool.map(sky, [(s, p, (number, i)) for i, p in enumerate(parts)], chunksize=1))
    points = d * radius(s, d)[:, None] * s["stretch"]
    with open(path + ".new", "wb") as f:
        np.savez_compressed(f, points=points.astype("f4"), light=light.astype("f4"))
    os.rename(path + ".new", path)


if __name__ == "__main__":
    main(int(sys.argv[1]), sys.argv[2])
