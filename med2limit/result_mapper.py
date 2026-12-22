"""
Per-timestep result mapping.

Converts the values from FieldExtractor into per-element / per-node containers
ready to be written into the .lui file.
"""

import collections

from .element_types import (
    is_shell,
    is_solid,
    get_reorder_indices,
)


class ResultMapper:
    """Map one MED time step into LIMIT-ready result containers.

    Containers reset on each `map_timestep(it)` call:
    - disp_data:         {node_id: (dx, dy, dz)}
    - stress_top:        {elem_id: {node_id: (sxx, syy, szz, sxy, sxz, syz)}}
    - stress_bottom:     {elem_id: {node_id: (sxx, syy, szz, sxy, sxz, syz)}}
    - stress_by_element: {elem_id: [stress_tuple_for_each_local_node]}
    """

    def __init__(self, all_elements, active_node_ids, active_elem_ids,
                 field_extractor, node_offsets=None):
        self.all_elements = all_elements
        self.active_node_ids = active_node_ids
        self.active_elem_ids = active_elem_ids
        self.fields = field_extractor
        self.node_offsets = node_offsets or {}

        self.disp_data = {}
        self.stress_top = {}
        self.stress_bottom = {}
        self.stress_by_element = {}

    def map_timestep(self, it: int):
        self.disp_data = {}
        self.stress_top = {}
        self.stress_bottom = {}
        self.stress_by_element = {}

        self._map_displacement(it)
        # Both mappings run independently — each only fires if its data was extracted
        if self.fields.has_generic_stress:
            self._map_generic_stress(it)
        if self.fields.has_shell_stress:
            self._map_shell_stress(it)

    def _map_displacement(self, it):
        values = self.fields.disp_ts[it]
        if values is None:
            return
        first_id = self.node_offsets.get(values.mesh_name, 0) + 1
        for node_index, row in zip(values.node_indices.tolist(), values.array):
            node_id = node_index + first_id
            if node_id in self.active_node_ids:
                self.disp_data[node_id] = row[:3]
        self._warn_missing(it, "nodes", "displacement",
                           len(self.active_node_ids) - len(self.disp_data))

    def _map_generic_stress(self, it):
        values = self.fields.stress_generic_ts[it]
        if values is None:
            return
        # The generic field may also cover the shells, but only the solids use
        # it: shells get their stress from SIEF_SUP/INF.
        missing = 0
        for elem_id in sorted(self.active_elem_ids):
            element = self.all_elements[elem_id]
            if not is_solid(element["type"]):
                continue
            stress = values.get(element)
            if stress is None:
                missing += 1
                continue
            self.stress_by_element[elem_id] = [s[:6] for s in stress]
        self._warn_missing(it, "solids", "stress", missing)

    def _map_shell_stress(self, it):
        inf = self.fields.stress_inf_ts[it]
        sup = self.fields.stress_sup_ts[it]
        if inf is None or sup is None:
            return
        missing = 0
        for elem_id in sorted(self.active_elem_ids):
            element = self.all_elements[elem_id]
            if not is_shell(element["type"]):
                continue
            bottom = inf.get(element)
            top = sup.get(element)
            if bottom is None or top is None:
                missing += 1
                continue
            conn = element["connectivity"]
            self.stress_bottom[elem_id] = {n: s[:6] for n, s in zip(conn, bottom)}
            self.stress_top[elem_id] = {n: s[:6] for n, s in zip(conn, top)}
        self._warn_missing(it, "shells", "top/bottom stress", missing)

    @staticmethod
    def _warn_missing(it, what, quantity, count):
        if count:
            print(f"  WARNING: TS={it}: {count} {what} have no {quantity} "
                  f"in the MED file, none written for them")


def representative_shell_thickness(elset_name, elset_data, shell_thickness):
    """Pick the dominant thickness for a shell elset.

    A shell elset may mix several thicknesses; LIMIT *Shell Section accepts one
    value per elset, so we use the most frequent and emit a warning if mixed.
    """
    values = [
        round(float(shell_thickness[eid]), 6)
        for eid in elset_data["elements"]
        if eid in shell_thickness
    ]
    if not values:
        print(f"  WARNING: no shell thickness mapped for elset '{elset_name}'. Using 1.0")
        return 1.0
    counts = collections.Counter(values)
    if len(counts) > 1:
        most = counts.most_common(1)[0][0]
        print(f"  WARNING: elset '{elset_name}' has mixed thicknesses {sorted(counts.keys())}."
              f" Using {most}")
    return counts.most_common(1)[0][0]


__all__ = ["ResultMapper", "representative_shell_thickness", "get_reorder_indices", "is_solid"]
