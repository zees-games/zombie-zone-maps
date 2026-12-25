#!/usr/bin/env python3
"""Per map, what each world draws missing, flat or wrong against the original; the gate is gs-map-convert's tools/texture_gate.py.

    tools/texture_gate.py                  every world
    tools/texture_gate.py ze_potc gm_fork   these worlds
    tools/texture_gate.py --write-known    accept the current state (after a regen that fixed or knowingly kept entries)

Entries not fixed yet are held in tools/texture_gate_known.json; a new one exits 1.
gs-map-convert is a sibling checkout (`../gs-map-convert`, where gs-bootstrap clones it) or `$GS_MAP_CONVERT_PATH`.
Set colours are committed in gs-map-convert, so CI and a shell without `$GS_ART_LIBRARY` check the same classes.
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

for _p in (os.environ.get("GS_MAP_CONVERT_PATH", ""), os.path.join(ROOT, "..", "gs-map-convert")):
    if _p and os.path.isfile(os.path.join(_p, "tools", "texture_gate.py")):
        sys.path.insert(0, os.path.join(_p, "tools"))
        break
else:
    sys.exit("texture_gate: gs-map-convert (with tools/texture_gate.py) was not found. Clone it beside this repository or set GS_MAP_CONVERT_PATH.")
import texture_gate  # noqa: E402

sys.exit(texture_gate.main([ROOT] + sys.argv[1:]))
