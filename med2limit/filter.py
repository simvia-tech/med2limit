"""
Active filter: select element groups to export and trim everything else.

Also applies shell metadata (orientations and thickness) to the active
shell elements by geometric signature lookup.
"""

from collections import Counter

from .element_types import (
    is_shell,
    is_solid,
    is_supported,
    SHELL_CORNER_COUNT,
    SOLID_FACES,
)
from .orientation import build_active_shell_signatures


class ActiveFilter:
    """Reduce the model to a chosen subset of element groups.

    After `apply()`:
    - mesh.all_elements / all_nodes / element_sets / node_sets are filtered in place
    - active_elem_ids:    set[int]
    - active_node_ids:    set[int]
    - shell_orientations: {elem_id: (D1, D2)}  (only mapped shells)
    - shell_thickness:    {elem_id: float}     (only mapped shells)
    - has_shell_elements / has_solid_elements: bool
    """

    def __init__(self, mesh, shell_metadata, requested_groups=None, requested_nsets=None,
                 fields=None, keep_solid_faces=False):
        self.mesh = mesh
        self.shell_metadata = shell_metadata
        self.fields = fields
        self.keep_solid_faces = keep_solid_faces
        # Accept the MED spelling (SW_POA_1) as well as the LIMIT one (SW_POA1)
        self.requested_groups = {mesh._clean(g) for g in requested_groups or []}
        self.requested_nsets = set(requested_nsets or [])

        self.active_elem_ids = set()
        self.active_node_ids = set()
        self.shell_orientations = {}
        self.shell_thickness = {}
        self.has_shell_elements = False
        self.has_solid_elements = False

    # ------------------------------------------------------------------ public

    def apply(self):
        self._drop_unsupported_elements()
        if not self.keep_solid_faces:
            self._drop_solid_faces()
        selected = self._select_group_names()
        self._trim_elements_and_nodes(selected)
        self._trim_node_sets()
        self._compute_capability_flags()
        self._map_shell_metadata()

    # ----------------------------------------------------------------- private

    def _drop_unsupported_elements(self):
        """Drop elements LIMIT has no type for (points, TRI7, QUAD9...)."""
        dropped = {
            eid: e["type"] for eid, e in self.mesh.all_elements.items()
            if not is_supported(e["type"])
        }
        if not dropped:
            return
        print(f"  WARNING: elements with no LIMIT equivalent were left out: "
              f"{dict(Counter(dropped.values()))}")
        self._drop_elements(dropped)

    def _drop_solid_faces(self):
        """Drop the 2D elements that only mesh a face of a solid.

        Code_Aster needs them to apply loads and boundary conditions. Written
        as LIMIT shells they would cover the solids, without any result. A real
        shell glued on a solid is kept: it has a stress field or a thickness.
        """
        solid_faces = {
            frozenset(e["connectivity"][i] for i in face)
            for e in self.mesh.all_elements.values() if is_solid(e["type"])
            for face in SOLID_FACES[e["type"]]
        }
        if not solid_faces:
            return
        candidates = {
            eid: e for eid, e in self.mesh.all_elements.items()
            if is_shell(e["type"])
            and frozenset(e["connectivity"][:SHELL_CORNER_COUNT[e["type"]]]) in solid_faces
        }
        sigs = build_active_shell_signatures(self.mesh.all_nodes, candidates)
        dropped = {
            eid for eid, e in candidates.items()
            if not (self.fields and self.fields.has_stress_on(e))
            and not (self.shell_metadata
                     and self.shell_metadata.get_thickness(eid, sigs) is not None)
        }
        if dropped:
            print(f"  Left out {len(dropped)} 2D elements that only mesh solid faces")
            self._drop_elements(dropped)

    def _drop_elements(self, dropped):
        """Remove elements; a group left empty survives as a node set."""
        elements = self.mesh.all_elements
        for name, data in list(self.mesh.element_sets.items()):
            kept = [eid for eid in data["elements"] if eid not in dropped]
            if kept:
                data["elements"] = kept
                continue
            del self.mesh.element_sets[name]
            if name in self.mesh.user_element_group_names:
                self.mesh.user_element_group_names.discard(name)
                if not self.mesh.node_sets.get(name):
                    self.mesh.node_sets[name] = sorted(
                        {n for eid in data["elements"] for n in elements[eid]["connectivity"]}
                    )
        self.mesh.all_elements = {
            eid: e for eid, e in elements.items() if eid not in dropped
        }

    def _select_group_names(self):
        """Pick the set of element-group names to keep.

        Priority:
        1. Explicit requested_groups (if any names match)
        2. User-defined GROUP_MA names extracted by the mesh
        3. All solid-only sets if the model contains solids
        4. Otherwise all shell sets
        """
        es = self.mesh.element_sets

        if self.requested_groups:
            selected = {name for name in es if name in self.requested_groups}
            if selected:
                return selected
            print("  WARNING: requested active groups not found — falling back to auto selection")

        if self.mesh.user_element_group_names:
            return set(self.mesh.user_element_group_names)

        all_types = {e["type"] for e in self.mesh.all_elements.values()}
        if any(is_solid(t) for t in all_types):
            return {name for name, d in es.items() if is_solid(d["type"])}
        return {name for name, d in es.items() if is_shell(d["type"])}

    def _trim_elements_and_nodes(self, selected_names):
        active_elem_ids = set()
        kept_sets = {}
        for name, data in self.mesh.element_sets.items():
            if name not in selected_names:
                continue
            ids = [eid for eid in data["elements"] if eid in self.mesh.all_elements]
            if not ids:
                continue
            types = sorted({self.mesh.all_elements[eid]["type"] for eid in ids})
            kept_sets[name] = {
                "type": self.mesh.all_elements[ids[0]]["type"],
                "types": types,
                "elements": ids,
            }
            active_elem_ids.update(ids)

        if not active_elem_ids:
            raise RuntimeError(
                "No active elements selected. Check element group names or model contents."
            )

        self.mesh.element_sets = kept_sets
        self.mesh.all_elements = {
            eid: d for eid, d in self.mesh.all_elements.items() if eid in active_elem_ids
        }

        active_node_ids = set()
        for elem in self.mesh.all_elements.values():
            active_node_ids.update(elem["connectivity"])
        self.mesh.all_nodes = {
            nid: c for nid, c in self.mesh.all_nodes.items() if nid in active_node_ids
        }

        self.active_elem_ids = active_elem_ids
        self.active_node_ids = active_node_ids

    def _trim_node_sets(self):
        if self.requested_nsets:
            self.mesh.node_sets = {
                name: ids for name, ids in self.mesh.node_sets.items()
                if name in self.requested_nsets
            }
        else:
            # Keep only nodes that survived the element filter
            self.mesh.node_sets = {
                name: [nid for nid in ids if nid in self.active_node_ids]
                for name, ids in self.mesh.node_sets.items()
            }
            self.mesh.node_sets = {n: ids for n, ids in self.mesh.node_sets.items() if ids}

    def _compute_capability_flags(self):
        types = {d["type"] for d in self.mesh.all_elements.values()}
        self.has_shell_elements = any(is_shell(t) for t in types)
        self.has_solid_elements = any(is_solid(t) for t in types)

    def _map_shell_metadata(self):
        if not self.has_shell_elements or self.shell_metadata is None:
            return

        sigs = build_active_shell_signatures(self.mesh.all_nodes, self.mesh.all_elements)
        if not sigs:
            return

        n_orient = 0
        n_thick = 0
        for elem_id, _sig in sigs.items():
            ori = self.shell_metadata.get_orientation(elem_id, sigs)
            if ori is not None:
                self.shell_orientations[elem_id] = ori
                n_orient += 1
            thick = self.shell_metadata.get_thickness(elem_id, sigs)
            if thick is not None:
                self.shell_thickness[elem_id] = thick
                n_thick += 1

        print(f"  Mapped {n_orient} shell orientations and {n_thick} shell thicknesses")
