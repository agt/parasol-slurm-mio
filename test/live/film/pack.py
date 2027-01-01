"""All rocks in one file, so that no renderer has to open a thousand: pack.py DIRECTORY COUNT. It ends with 1 if one is missing."""
import os
import sys

import numpy as np

here, count = sys.argv[1], int(sys.argv[2])
names = [f"{here}/rocks/{i}.npz" for i in range(1, count + 1)]
missing = [i for i, n in enumerate(names, 1) if not os.path.exists(n)]
if missing:
    sys.exit(f"{len(missing)} of {count} rocks are missing: {missing[:20]}. Call submit.sh again: it makes only these")
rocks = [np.load(n) for n in names]
with open(f"{here}/rocks.npz.new", "wb") as f:
    np.savez(f, points=np.stack([r["points"] for r in rocks]), light=np.stack([r["light"] for r in rocks]))
os.rename(f"{here}/rocks.npz.new", f"{here}/rocks.npz")
print(count, "rocks")
