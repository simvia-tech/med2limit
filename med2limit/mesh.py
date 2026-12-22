"""
Mesh extraction: nodes, elements, element groups (GROUP_MA) and node groups (GROUP_NO).

The output of this module is plain Python dictionaries that downstream modules
can consume without touching MEDCoupling directly.
"""

from .element_types import (
    med_to_limit,
    clean_name,
    is_beam_or_truss,
    is_result_carrying,
)


class MeshExtractor:
    """Extract a flat geometry representation from one or more MED meshes.

    Outputs after `extract_all()`:
    - all_nodes:    {global_node_id: (x, y, z)}
    - all_elements: {global_elem_id: {'type': str, 'level': int,
                                      'connectivity': [int], 'elset': str,
                                      'mesh': str, 'med_type': int,
                                      'med_index': int}}
                    (the last three locate the element in the MED fields)
    - element_sets: {set_name: {'type': str, 'elements': [int]}}
    - node_sets:    {set_name: [int]}
    - user_element_group_names: set[str]  (names that came from GROUP_MA)
    - node_offsets: {mesh_name: int}  (global_node_id = offset + MED index + 1)
    """

    def __init__(self, meshes, active_groups=None, active_nsets=None,
                 limit_prefixes=None):
        self.meshes = meshes
        self.active_groups = set(active_groups or [])
        self.active_nsets = set(active_nsets or [])
        self.limit_prefixes = tuple(limit_prefixes) if limit_prefixes else None

        self.all_nodes = {}
        self.all_elements = {}
        self.element_sets = {}
        self.node_sets = {}
        self.user_element_group_names = set()
        self.node_offsets = {}
        self._first_element_id = {}  # (mesh position, level) -> global id

    # ---------------------------------------------------------------- public

    def _clean(self, name):
        """Normalize a MED group name to its LIMIT set name.

        Wraps clean_name() with this run's significant-prefix list so a
        study using another convention than PROF_/SW_ keeps its prefixes.
        """
        return clean_name(name, self.limit_prefixes)

    def extract_all(self):
        """Run all extraction steps in the right order."""
        self._extract_nodes()
        self._extract_elements()
        self._extract_groups()
        self._derive_node_sets_from_element_groups()

    # ----------------------------------------------------------- private

    def _extract_nodes(self):
        node_id = 1
        for mesh in self.meshes:
            self.node_offsets[mesh.getName()] = node_id - 1
            coords = mesh.getCoords()
            n_nodes = coords.getNumberOfTuples()
            for i in range(n_nodes):
                coord = coords.getTuple(i)
                # Pad to 3D if input is 1D or 2D
                if len(coord) == 2:
                    coord = (coord[0], coord[1], 0.0)
                elif len(coord) == 1:
                    coord = (coord[0], 0.0, 0.0)
                self.all_nodes[node_id] = coord
                node_id += 1

    def _extract_elements(self):
        element_id = 1
        node_offset = 0

        for mesh_pos, mesh in enumerate(self.meshes):
            mesh_name = mesh.getName()
            n_nodes = mesh.getCoords().getNumberOfTuples()
            levels = mesh.getNonEmptyLevels()

            for level in levels:
                self._first_element_id[mesh_pos, level] = element_id
                mesh_at_level = mesh.getMeshAtLevel(level)
                geo_types = mesh_at_level.getAllGeoTypes()

                for geo_type in geo_types:
                    cell_ids = mesh_at_level.giveCellsWithType(geo_type)
                    if len(cell_ids) == 0:
                        continue

                    elem_type_name = med_to_limit(geo_type)
                    elset_name = f"{mesh_name}{elem_type_name}"
                    self.element_sets.setdefault(
                        elset_name,
                        {"type": elem_type_name, "elements": []},
                    )

                    for med_index, cell_id in enumerate(cell_ids):
                        connectivity = mesh_at_level.getNodeIdsOfCell(int(cell_id))
                        adjusted = [int(n) + node_offset + 1 for n in connectivity]
                        self.all_elements[element_id] = {
                            "type": elem_type_name,
                            "level": level,
                            "connectivity": adjusted,
                            "elset": elset_name,
                            "mesh": mesh_name,
                            "med_type": geo_type,
                            "med_index": med_index,
                        }
                        self.element_sets[elset_name]["elements"].append(element_id)
                        element_id += 1

            node_offset += n_nodes

    def _iter_element_groups(self):
        """Yield (raw group name, global element ids) for each group and level."""
        for mesh_pos, mesh in enumerate(self.meshes):
            for level in mesh.getNonEmptyLevels():
                first_id = self._first_element_id[mesh_pos, level]
                for gname in mesh.getGroupsOnSpecifiedLev(level):
                    local_ids = mesh.getGroupArr(level, gname).toNumPyArray()
                    yield gname, [int(l) + first_id for l in local_ids]

    def _extract_groups(self):
        # ---- node groups (GROUP_NO, level 1) ----
        for mesh in self.meshes:
            node_offset = self.node_offsets[mesh.getName()]
            try:
                node_group_names = mesh.getGroupsOnSpecifiedLev(1)
                for gname in node_group_names:
                    arr = mesh.getGroupArr(1, gname).toNumPyArray()
                    cname = self._clean(gname)
                    adjusted = [int(n) + node_offset + 1 for n in arr]
                    self.node_sets.setdefault(cname, []).extend(adjusted)
            except Exception:
                pass

        # ---- element groups (GROUP_MA) ----
        raw_names = {}
        for gname, global_ids in self._iter_element_groups():
            cname = self._clean(gname)
            # If an explicit active_groups filter is set, skip non-matching names.
            # We compare both raw and cleaned form for convenience.
            if self.active_groups and cname not in self.active_groups \
                    and gname not in self.active_groups:
                continue
            if not global_ids:
                continue

            if raw_names.setdefault(cname, gname) != gname:
                print(f"  WARNING: groups '{raw_names[cname]}' and '{gname}' share the "
                      f"LIMIT name '{cname}' and are merged")

            if cname in self.user_element_group_names:
                # Same group on another level (e.g. solids + shells): one elset.
                # Levels come highest dimension first. The edges of a group that
                # already holds solids or shells carry no result and would only
                # add stray beams to the model.
                if is_beam_or_truss(self.all_elements[global_ids[0]]["type"]) \
                        and is_result_carrying(self.element_sets[cname]["type"]):
                    continue
                known = self.element_sets[cname]["elements"]
                self.element_sets[cname]["elements"] = list(dict.fromkeys(known + global_ids))
            else:
                self.element_sets[cname] = {
                    "type": self.all_elements[global_ids[0]]["type"],
                    "elements": global_ids,
                }
                self.user_element_group_names.add(cname)

    def _derive_node_sets_from_element_groups(self):
        """If an active_nset name matches an element group instead of a node group,
        synthesize a node set from the connectivity of those elements.

        This covers the common case where GROUP_MA='Weld' is used in Code_Aster
        without an explicit CREA_GROUP_NO/DEFI_GROUP step.
        """
        if not self.active_nsets:
            return

        derived = {}
        for gname, global_ids in self._iter_element_groups():
            cname = self._clean(gname)
            # Only treat as nset if requested AND not already a real node set
            if cname not in self.active_nsets or self.node_sets.get(cname):
                continue
            nodes = derived.setdefault(cname, set())
            for eid in global_ids:
                nodes.update(self.all_elements[eid]["connectivity"])

        for cname, nodes in derived.items():
            if nodes:
                self.node_sets[cname] = sorted(nodes)
