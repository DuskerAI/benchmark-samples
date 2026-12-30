"""Collapse very similar poses only for the initial route and clock search."""

import numpy as np

from merlin import Model, normalized


def group_ports(m):
    """Return a model of the group centres and their original port indices."""
    d = m.d.copy()
    d["banks"] = [[], []]
    groups = [[], []]
    ambiguity = 0.0
    collapsed = False
    for b, bank in enumerate(m.d["banks"]):
        for st in bank:
            ports = np.array(st["ports"], float)
            ports[:, 3:7] = normalized(ports[:, 3:7])
            groups_j = []
            for i, p in enumerate(ports):
                for g in groups_j:
                    diff = ports[g] - p
                    if (
                        np.all(np.linalg.norm(diff[:, :3], axis=1) < 2.1)
                        and np.max(abs(diff[:, 7])) < 0.001
                        and np.all(np.linalg.norm(diff[:, 3:7], axis=1) < 0.004)
                    ):
                        if not np.any(np.all(diff == 0.0, axis=1)):
                            g.append(i)
                        collapsed = True
                        break
                else:
                    groups_j.append([i])
            groups[b].append(groups_j)
            d["banks"][b].append(
                {"axis": st["axis"], "ports": [ports[g].mean(0) for g in groups_j]}
            )
            ambiguity += np.mean([np.var(ports[g, :3], axis=0).mean() for g in groups_j])
    if not collapsed:
        return m, groups
    # Account for the within-group spread when ranking routes. Final
    # optimization always uses m with the original poses and budget.
    d["strain"] += ambiguity * 3 * (1 + 2 * m.smooth)
    return Model(d), groups
