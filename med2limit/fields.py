"""
Field extraction: displacement (DEPL) and stress (SIEF).

Two stress modes are detected automatically:
- 'shell_top_bottom' — SIEF_INF + SIEF_SUP (shell top/bottom faces)
- 'generic'          — SIEF_ELNO (solid or generic ELNO stress)

A MED field stores its values per geometric type, each type optionally
restricted to a profile (a subset of the cells or nodes). Neither the order of
the types nor the profiles match the element numbering used in LIMIT, so the
values are always looked up through the field's own support, never by position.
"""

import medcoupling as mc
import numpy as np


class CellNodeValues:
    """ELNO values of one time step, looked up by mesh element."""

    def __init__(self, field_ts, fields):
        self.mesh_name = field_ts.getMeshName()
        self.array = field_ts.getUndergroundDataArray().toNumPyArray()
        self._rows = {}  # geo type -> {cell index within the type: first row}

        for geo_type, chunks in field_ts.getFieldSplitedByType():
            for discretization, (start, stop), profile, _loc in chunks:
                if discretization != mc.ON_GAUSS_NE:
                    continue
                n_nodes = mc.MEDCouplingUMesh.GetNumberOfNodesOfGeometricType(geo_type)
                if profile:
                    cells = fields.getProfile(profile).toNumPyArray().tolist()
                else:
                    cells = range((stop - start) // n_nodes)
                self._rows.setdefault(geo_type, {}).update(
                    zip(cells, range(start, stop, n_nodes))
                )

    def get(self, element):
        """Values at the element's nodes, in MED local order. None if the
        field is not defined on this element."""
        if element["mesh"] != self.mesh_name:
            return None
        row = self._rows.get(element["med_type"], {}).get(element["med_index"])
        if row is None:
            return None
        return self.array[row:row + len(element["connectivity"])]


class NodeValues:
    """Nodal values of one time step, with the mesh nodes they belong to."""

    def __init__(self, field_ts, fields):
        self.mesh_name = field_ts.getMeshName()
        self.array = field_ts.getUndergroundDataArray().toNumPyArray()
        self.node_indices = np.arange(len(self.array))
        for _geo_type, chunks in field_ts.getFieldSplitedByType():
            for discretization, (start, stop), profile, _loc in chunks:
                if discretization == mc.ON_NODES and profile:
                    self.node_indices[start:stop] = fields.getProfile(profile).toNumPyArray()


class FieldExtractor:
    """Extract displacement and stress values for every time step.

    Outputs after `extract()`:
    - n_timesteps:       int
    - stress_mode:       'mixed' | 'shell_top_bottom' | 'generic' | None
    - disp_ts:           list of NodeValues      (one per timestep)
    - stress_inf_ts:     list of CellNodeValues  (None entries if unavailable)
    - stress_sup_ts:     list of CellNodeValues  (None entries if unavailable)
    - stress_generic_ts: list of CellNodeValues  (None entries if unavailable)
    """

    def __init__(self, reader):
        self.reader = reader
        self.n_timesteps = 0
        self.stress_mode = None
        self.has_shell_stress = False
        self.has_generic_stress = False
        self.disp_ts = []
        self.stress_inf_ts = []
        self.stress_sup_ts = []
        self.stress_generic_ts = []

    def extract(self):
        disp_field = self._find_displacement_field()
        if disp_field is None:
            raise RuntimeError("No displacement field found (DEPL). Cannot proceed.")

        stress_inf_field = self.reader.find_field("SIEF_INFSIEF_ELNO")
        stress_sup_field = self.reader.find_field("SIEF_SUPSIEF_ELNO")
        stress_generic_field = self.reader.find_field(
            "SIEF_ELNO", exclude=("INF", "SUP")
        )

        # Track what's available — they're not mutually exclusive
        self.has_shell_stress = (stress_inf_field is not None and stress_sup_field is not None)
        self.has_generic_stress = stress_generic_field is not None

        if self.has_shell_stress and self.has_generic_stress:
            self.stress_mode = "mixed"
        elif self.has_shell_stress:
            self.stress_mode = "shell_top_bottom"
        elif self.has_generic_stress:
            self.stress_mode = "generic"
        else:
            self.stress_mode = None

        self.n_timesteps = disp_field.getNumberOfTS()
        self.disp_ts = self._read_all_steps(disp_field, NodeValues, "displacement")
        self.stress_generic_ts = self._read_all_steps(
            stress_generic_field, CellNodeValues, "generic stress")
        if not self.has_shell_stress:
            stress_inf_field = stress_sup_field = None
        self.stress_inf_ts = self._read_all_steps(
            stress_inf_field, CellNodeValues, "stress_inf")
        self.stress_sup_ts = self._read_all_steps(
            stress_sup_field, CellNodeValues, "stress_sup")

    def has_stress_on(self, element) -> bool:
        """True if any stress field is defined on this element."""
        return any(
            values is not None and values.get(element) is not None
            for steps in (self.stress_generic_ts, self.stress_inf_ts, self.stress_sup_ts)
            for values in steps
        )

    def _find_displacement_field(self):
        """Find a field whose name contains DEPL (e.g., RESU____DEPL)."""
        for field in self.reader.fields:
            if "DEPL" in field.getName():
                return field
        return None

    def _read_all_steps(self, field, values_class, label):
        steps = [None] * self.n_timesteps
        if field is None:
            return steps
        for it in range(self.n_timesteps):
            try:
                steps[it] = values_class(field.getTimeStepAtPos(it), field)
            except Exception as e:
                print(f"  WARNING: TS={it}: could not extract {label}: {e}")
        return steps
