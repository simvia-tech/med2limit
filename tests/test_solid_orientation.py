"""Solid node ordering, checked on the geometry LIMIT will read."""

import medcoupling as mc
import numpy as np
import pytest

from med2limit.element_types import med_to_limit, reorder_connectivity

_TRI = [(0, 0), (1, 0), (0, 1)]
_QUAD = [(0, 0), (1, 0), (1, 1), (0, 1)]
_PENTA = [(x, y, z) for z in (0, 1) for x, y in _TRI]
_HEXA = [(x, y, z) for z in (0, 1) for x, y in _QUAD]
_TETRA = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)]

# Abaqus convention: the corners joined by each mid-side node, in order.
_EDGES = {
    "C3D10": [(0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3)],
    "C3D15": [(0, 1), (1, 2), (2, 0), (3, 4), (4, 5), (5, 3), (0, 3), (1, 4), (2, 5)],
    "C3D20": [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4),
              (0, 4), (1, 5), (2, 6), (3, 7)],
}


@pytest.mark.parametrize("quadratic", [False, True])
@pytest.mark.parametrize("geo_type, points, med_order, third, above", [
    (mc.NORM_TETRA4, _TETRA, [0, 2, 1, 3], 2, 3),
    (mc.NORM_PENTA6, _PENTA, [0, 2, 1, 3, 5, 4], 2, 3),
    (mc.NORM_HEXA8, _HEXA, [0, 3, 2, 1, 4, 7, 6, 5], 3, 4),
])
def test_med_solids_are_written_right_side_out(
        geo_type, points, med_order, third, above, quadratic):
    mesh = mc.MEDCouplingUMesh("m", 3)
    mesh.setCoords(mc.DataArrayDouble([float(c) for p in points for c in p], len(points), 3))
    mesh.allocateCells(1)
    mesh.insertNextCell(geo_type, med_order)
    if quadratic:
        mesh.convertLinearCellsToQuadratic(0)

    elem_type = med_to_limit(mesh.getTypeOfCell(0))
    conn = reorder_connectivity(elem_type, list(mesh.getNodeIdsOfCell(0)))
    xyz = mesh.getCoords().toNumPyArray()[conn]

    normal = np.cross(xyz[1] - xyz[0], xyz[third] - xyz[0])
    assert np.dot(normal, xyz[above] - xyz[0]) > 0
    for mid, (a, b) in enumerate(_EDGES.get(elem_type, []), start=len(points)):
        assert np.allclose(xyz[mid], (xyz[a] + xyz[b]) / 2)
