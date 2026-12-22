"""End-to-end conversion of a small solid + shell MED file.

Two hexahedra, a shell plate beside them, the skin of one solid (as Code_Aster
needs for its boundary conditions) and a load point. Every result value is the
MED index of the node it belongs to, so a misplaced value shows up directly.
"""

import medcoupling as mc
import numpy as np
import pytest

from med2limit import MEDToLimitConverter

COORDS = [(x, y, z) for z in (0., 1.) for x in (0., 1., 2.) for y in (0., 1.)]
COORDS += [(5., 0., 0.), (6., 0., 0.), (6., 1., 0.), (5., 1., 0.), (9., 9., 9.)]
HEXAS = [[0, 1, 3, 2, 6, 7, 9, 8], [2, 3, 5, 4, 8, 9, 11, 10]]
SKIN, PLATE, POINT = [0, 1, 3, 2], [12, 13, 14, 15], 16


def _submesh(coords, dim, geo_type, cells):
    mesh = mc.MEDCouplingUMesh("mesh", dim)
    mesh.setCoords(coords)
    mesh.allocateCells(len(cells))
    for cell in cells:
        mesh.insertNextCell(geo_type, cell)
    return mesh


def _group(name, ids):
    array = mc.DataArrayInt(ids)
    array.setName(name)
    return array


def _profile(name, ids):
    return _group(name, ids)


def _elno(mesh, name, cells):
    """ELNO field on `cells` whose values are the node indices."""
    part = mesh[cells]
    part.setName("mesh")
    nodes = [n for c in range(part.getNumberOfCells()) for n in part.getNodeIdsOfCell(c)]
    field = mc.MEDCouplingFieldDouble(mc.ON_GAUSS_NE, mc.ONE_TIME)
    field.setName(name)
    field.setMesh(part)
    field.setTime(1., 1, 1)
    array = mc.DataArrayDouble([float(n) for n in nodes for _ in range(6)], len(nodes), 6)
    array.setInfoOnComponents(["SIXX", "SIYY", "SIZZ", "SIXY", "SIXZ", "SIYZ"])
    field.setArray(array)
    return field


@pytest.fixture
def hybrid_med(tmp_path):
    coords = mc.DataArrayDouble([c for p in COORDS for c in p], len(COORDS), 3)
    solids = _submesh(coords, 3, mc.NORM_HEXA8, HEXAS)
    shells = _submesh(coords, 2, mc.NORM_QUAD4, [SKIN, PLATE])
    edges = _submesh(coords, 1, mc.NORM_SEG2, [[0, 1], [12, 13]])
    points = _submesh(coords, 0, mc.NORM_POINT1, [[POINT]])

    mesh = mc.MEDFileUMesh()
    mesh.setName("mesh")
    mesh.setCoords(coords)
    for level, sub in ((0, solids), (-1, shells), (-2, edges), (-3, points)):
        mesh.setMeshAtLevel(level, sub)
    mesh.setGroupsAtLevel(0, [_group("SW_A", [0]), _group("SW_B", [1]), _group("ALL", [0, 1])])
    mesh.setGroupsAtLevel(-1, [_group("SA_fix", [0]), _group("PROF_P", [1]), _group("ALL", [0, 1])])
    mesh.setGroupsAtLevel(-2, [_group("weld", [1]), _group("ALL", [0, 1])])
    mesh.setGroupsAtLevel(-3, [_group("load", [0]), _group("ALL", [0])])

    plate_only = _profile("plate", [1])
    fields = mc.MEDFileFields()

    def add(name, fill):
        step = mc.MEDFileField1TS()
        fill(step, name)
        series = mc.MEDFileFieldMultiTS()
        series.pushBackTimeStep(step)
        fields.pushField(series)

    def fill_generic(step, name):
        # Shells first and on a profile, as Code_Aster writes them
        step.setFieldProfile(_elno(shells, name, [1]), mesh, -1, plate_only)
        step.setFieldNoProfileSBT(_elno(solids, name, [0, 1]))

    def fill_shell(step, name):
        step.setFieldProfile(_elno(shells, name, [1]), mesh, -1, plate_only)

    def fill_disp(step, name):
        # Every node but the first and the load point
        ids = list(range(1, POINT))
        field = mc.MEDCouplingFieldDouble(mc.ON_NODES, mc.ONE_TIME)
        field.setName(name)
        field.setTime(1., 1, 1)
        array = mc.DataArrayDouble([float(n) for n in ids for _ in range(3)], len(ids), 3)
        array.setInfoOnComponents(["DX", "DY", "DZ"])
        field.setArray(array)
        step.setFieldProfile(field, mesh, 0, _profile("nodes", ids))

    add("RESU____DEPL", fill_disp)
    add("RESU____SIEF_ELNO", fill_generic)
    add("SIEF_INFSIEF_ELNO", fill_shell)
    add("SIEF_SUPSIEF_ELNO", fill_shell)

    meshes = mc.MEDFileMeshes()
    meshes.pushMesh(mesh)
    data = mc.MEDFileData()
    data.setMeshes(meshes)
    data.setFields(fields)
    path = tmp_path / "hybrid.rmed"
    data.write(str(path), 2)
    return path


def _convert(med, **options):
    linp, lui = med.with_suffix(".linp"), med.with_suffix(".lui")
    converter = MEDToLimitConverter(str(med), str(linp), str(lui), **options)
    assert converter.convert()
    return converter.mesh, linp.read_text(), lui.read_text()


def _result_lines(lui, start, end):
    block = lui.split(start, 1)[1].split(end, 1)[0]
    return [[float(v) for v in line.split(",")]
            for line in block.splitlines() if "," in line]


def test_every_stress_is_written_on_its_own_node(hybrid_med):
    """The generic field lists the shells before the solids, on a profile."""
    _, _, lui = _convert(hybrid_med)
    lines = _result_lines(lui, "*STRESS", "*DISPLACEMENT")
    assert len(lines) == 2 * 8 + 2 * 4  # solids, then plate top and bottom
    for node_id, *values in lines:
        assert values[:6] == [node_id - 1] * 6


def test_displacements_survive_a_node_without_result(hybrid_med, capsys):
    """One node outside the DEPL profile used to discard all displacements."""
    _, _, lui = _convert(hybrid_med)
    lines = _result_lines(lui, "*DISPLACEMENT", "** End")
    assert [int(line[0]) for line in lines] == list(range(2, POINT + 1))
    assert all(line[1:] == [line[0] - 1] * 3 for line in lines)
    assert "1 nodes have no displacement" in capsys.readouterr().out


def test_solid_faces_and_points_are_not_exported(hybrid_med):
    mesh, linp, _ = _convert(hybrid_med)
    types = sorted(e["type"] for e in mesh.all_elements.values())
    assert types == ["C3D8", "C3D8", "S4", "T3D2"]  # T3D2: the weld group
    assert "UNKNOWN" not in linp
    # The boundary-condition group is still available, as a node set
    assert "SAfix" not in mesh.element_sets
    assert mesh.node_sets["SAfix"] == [1, 2, 3, 4]


def test_solid_faces_can_be_kept(hybrid_med):
    mesh, _, lui = _convert(hybrid_med, keep_solid_faces=True)
    assert "SAfix" in mesh.element_sets
    # No result in the MED file: no made-up values and no empty block either
    assert len(_result_lines(lui, "*STRESS", "*DISPLACEMENT")) == 2 * 8 + 2 * 4


def test_group_spanning_several_levels_is_merged(hybrid_med):
    mesh, _, _ = _convert(hybrid_med)
    assert mesh.element_sets["ALL"]["types"] == ["C3D8", "S4"]
    assert len(mesh.element_sets["ALL"]["elements"]) == 3


def test_groups_can_be_requested_by_their_med_name(hybrid_med):
    mesh, _, _ = _convert(hybrid_med, active_groups=["SW_A", "PROF_P", "A_L_L"])
    assert set(mesh.element_sets) == {"SW_A", "PROF_P"}
