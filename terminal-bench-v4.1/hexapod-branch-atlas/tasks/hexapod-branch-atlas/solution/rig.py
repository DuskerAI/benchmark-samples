"""Recover the joint pairs from the released SolidCraft STEP (millimetres)."""
from pathlib import Path
import re
import numpy as np


def datums(path=Path('/app/merlin.step')):
    entities = dict(re.findall(r'^#(\d+)=(.*);$', path.read_text(), re.MULTILINE))
    spheres = {}
    for record in entities.values():
        name = re.match(r"MANIFOLD_SOLID_BREP\('Ball([AB]\d)'", record)
        if not name:
            continue
        todo = [record]
        seen = set()
        while todo:
            entity = todo.pop()
            ids = re.findall(r'#(\d+)', entity)
            if entity.startswith('SPHERICAL_SURFACE'):
                p = entities[re.findall(r'#(\d+)', entities[ids[0]])[0]]
                spheres[name[1]] = np.fromstring(p.split('(')[-1].rstrip(')'), sep=',')
                break
            todo.extend(entities[k] for k in ids if k not in seen)
            seen.update(ids)
    a, b = np.asarray([[spheres[tag+str(i)] for i in range(6)] for tag in 'AB'])
    return a, b-[0, 0, 210]
