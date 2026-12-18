import os
from dataclasses import replace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from osa.model import StructuralModel
from osa.reports.geometry_annexes import geometry_annexes
from osa.reports.geometry_options import GEOMETRY_ANNEXES
from osa.reports.latex import tex_escape


@pytest.fixture
def model():
    model = StructuralModel()
    for name, x, y in (("N1", 0, 0), ("N2", 4, 0), ("N3", 4, 3), ("N4", 0, 3)):
        model.add_node(name, x, y, 0)
    model.add_bar("B1", "N1", "N2")
    model.add_rigid_bar("N2", "N3")
    plate = model.add_plate(
        ((0., 0., 0.), (4., 0., 0.), (4., 3., 0.), (0., 3., 0.)),
        supports=(("bar", "B1"), ("rigid_bar", "N2-N3")),
        thickness_mm=150.,
        restrictions=(True, True, False), restriction_stiffness=(0., 1500., 0.),
        restriction_directions=("=", "-", "="), edge_connections=((0, "supported"), (1, "free")),
    )
    assert plate.name == "P1"
    model.nodes["N1"] = replace(
        model.nodes["N1"], supports=(True, False, True, False, False, False),
        support_stiffness=(500., 0., 0., 0., 0., 0.), support_directions=("+", "=", "=", "=", "=", "="),
    )
    model.nodes["N2"] = replace(
        model.nodes["N2"], supports=(False, False, False, False, False, True),
        support_stiffness=(0., 0., 0., 0., 0., 75.), support_directions=("=", "=", "=", "=", "=", "-"),
    )
    releases = [False] * 12
    for index in (0, 5, 8):
        releases[index] = True
    model.bars["B1"] = replace(
        model.bars["B1"], releases=tuple(releases), rotation_flexibility_percent=(0, 0, 50, 35, 0, 0),
    )
    return model


def test_seven_default_annexes_use_the_memorial_table_style(model):
    text = geometry_annexes(model)
    for _key, title in GEOMETRY_ANNEXES:
        assert f"\\subsection{{{title}}}" in text
        assert f"\\caption{{{title}}}" in text
    assert text.count("\\begin{longtable}") == 7
    assert text.count("\\endhead") == 7
    assert text.count("\\bottomrule") == 7
    assert "N2 & 4,000 & 0,000 & 0,000" in text
    assert "Analítica & B1 & Sem seção & N1 & N2" in text
    assert "Rígida & N2-N3 & --- & N2 & N3" in text
    assert "P1 & R 150,00 & 1 & N1 & 0,000 & 0,000 & 0,000" in text
    assert "BR N2-N3 & A & N2" in text
    assert "Rígida N2-N3 & A" not in text


def test_annexes_preserve_restraints_local_endpoints_and_plate_edge_states(model):
    text = geometry_annexes(model)
    assert "N1 & Condição & E (+) & L & R & L & L & L" in text
    assert " & Rigidez & 500,000 & --- & --- & --- & --- & ---" in text
    assert "N2 & Condição & L & L & L & L & L & E (-)" in text
    assert " & Rigidez & --- & --- & --- & --- & --- & 75,000" in text
    assert "rigidez translacional em kN/m" in text
    assert tex_escape("rigidez rotacional em kN·m/rad") in text
    assert "B1 & A & N1 & L & R & R & R & L & R" in text
    assert r"B1 & B & N2 & R & R & L & R & F=35\% & R" in text
    assert "P1 & R & E=1500,000 (-) & L" in text
    assert "P1 & 1 & N1 & N2 & Articulado & Barra B1" in text
    assert "P1 & 2 & N2 & N3 & Livre & BR N2-N3" in text
    assert "P1 & 3 & N3 & N4 & Livre & ---" in text
    assert "P1 & 4 & N4 & N1 & Livre & ---" in text


def test_annexes_can_be_disabled_and_always_describe_the_complete_model(model):
    from osa.reports.structure_report import ReportOptions, StructureReportBuilder
    model.add_scene_view("Oculta")
    model.set_scene_members_hidden({"B1"}, True)
    model.set_scene_plates_hidden({"P1"}, True)
    text = geometry_annexes(model, {"nodes_coordinates": False})
    assert GEOMETRY_ANNEXES[0][1] not in text
    assert "Analítica & B1 & Sem seção & N1 & N2" in text and "P1 & R 150,00 & 1 & N1" in text
    assert geometry_annexes(model, {key: False for key, _title in GEOMETRY_ANNEXES}) == ""
    builder = StructureReportBuilder(model)
    assert builder._annexes_section().startswith("\\clearpage\n\\appendix\n\\section{Anexos}")
    options = ReportOptions(geometry_annexes={key: False for key, _title in GEOMETRY_ANNEXES})
    assert StructureReportBuilder(model, options)._annexes_section() == ""


@pytest.mark.parametrize("family,profile", [
    ("W Laminado", "W 200 × 15,0"), ("Retangular", "R 200 x 400"),
    ("L Laminado", "L 50,80 × 3,18"),
])
def test_member_coordinates_show_only_the_section_profile(model, family, profile):
    model.bars["B1"] = replace(model.bars["B1"], section=family, profile=profile)
    text = geometry_annexes(model, {key: key == "members_coordinates" for key, _ in GEOMETRY_ANNEXES})
    assert "Tipo & Barra & Seção & Nó inicial & Nó final" in text
    assert "Analítica & B1 & " + tex_escape(profile) + " & N1 & N2" in text
    assert tex_escape(family + " " + profile) not in text


def test_plate_edges_detect_real_interfaces_without_self_or_corner_supports(model):
    plate = model.plates["P1"]
    model.update_plate("P1", edge_connections=((0, "supported"), (1, "free"), (2, "supported")))
    # Shares only the corner N3 with P1, along the extension of its top edge.
    model.add_plate(((4., 3., 0.), (6., 3., 0.), (6., 5., 0.), (4., 5., 0.)))
    text = geometry_annexes(model)
    assert "P1 & 3 & N3 & N4 & Livre & ---" in text
    # Shares the actual top edge. P1's configured supported connection now applies.
    neighbor = model.add_plate(((0., 3., 0.), (4., 3., 0.), (4., 4., 0.), (0., 4., 0.)))
    text = geometry_annexes(model)
    assert f"P1 & 3 & N3 & N4 & Placas: Articulado & Placa {neighbor.name}" in text
    # A bar overlapping an edge is detected even without an explicit support reference.
    model.add_bar("B2", "N4", "N1")
    assert not any(name == "B2" for _kind, name in plate.supports)
    text = geometry_annexes(model)
    assert "P1 & 4 & N4 & N1 & Engastado & Barra B2" in text
    assert "P1 & 3 & N3 & N4 & Placas: Articulado & Placa P1" not in text


def test_annex_options_are_centralized_and_persist(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QGroupBox, QScrollArea
    from osa.persistence.project_repository import ProjectRepository
    from osa.reports.structure_report import ReportExport
    from osa.ui import structure_report_preview
    from osa.ui.dialogs import MemorialSettingsDialog

    app = QApplication.instance() or QApplication([])
    dialog = MemorialSettingsDialog({}, {})
    assert not dialog.separate_annexes_check.isChecked()
    page = dialog.separate_annexes_check.parentWidget()
    assert any(scroll.widget() == page for scroll in dialog.findChildren(QScrollArea))
    assert [group.title() for group in page.findChildren(QGroupBox)] == [
        "Geometria", "Combinações", "Resultados", "Verificações",
    ]
    assert not any(group.title() == "Anexos" for group in dialog.findChildren(QGroupBox))
    for check in (*dialog.geometry_annex_checks.values(), dialog.actions_show_tables_check,
                  dialog.results_show_tables_check, dialog.verification_details_check):
        assert page.isAncestorOf(check)
    dialog.geometry_annex_checks["members_connections"].setChecked(True)
    dialog.separate_annexes_check.setChecked(True)
    dialog.actions_show_tables_check.setChecked(True)
    dialog.results_show_tables_check.setChecked(True)
    dialog.verification_details_check.setChecked(True)
    for controls in dialog.geometry_scene_controls.values():
        controls["enabled"].setChecked(False)
    dialog._save()
    assert dialog.result_cover_settings is not None
    model = StructuralModel()
    model.detailing_data = {"memorial_cover_settings": dialog.result_cover_settings}
    path = tmp_path / "anexos.osa"
    repository = ProjectRepository()
    repository.save(model, path)
    restored = StructuralModel()
    repository.load(restored, path)
    settings = restored.detailing_data["memorial_cover_settings"]
    reopened = MemorialSettingsDialog({}, settings)
    assert reopened.separate_annexes_check.isChecked()
    assert reopened.actions_show_tables_check.isChecked()
    assert reopened.results_show_tables_check.isChecked()
    assert reopened.verification_details_check.isChecked()
    assert not reopened.geometry_annex_checks["nodes_coordinates"].isChecked()
    assert not reopened.geometry_annex_checks["plates_restraints"].isChecked()
    assert reopened.geometry_annex_checks["members_connections"].isChecked()
    captured = []

    def export(model, destination, options, **kwargs):
        captured.append(options)
        return ReportExport(tex_path=tmp_path / "anexos.tex", pdf_path=destination)

    monkeypatch.setattr(structure_report_preview, "export_structure_report", export)
    worker = structure_report_preview.StructureReportPreviewWorker(restored, cover_settings=settings)
    worker.run()
    from osa.ui.structure_report_dialog import StructureReportDialog
    dialog._memorial_cover_settings = settings
    direct = StructureReportDialog(restored, parent=dialog)
    for options in (captured[0], direct.options()):
        assert options.geometry_annexes == settings["geometry_annexes"]
        assert options.separate_annexes and options.actions_show_tables
        assert options.results_show_tables and options.verification_details
    direct.close()
    worker._temporary_directory.cleanup()
    dialog.close()
    reopened.close()
    app.processEvents()


def test_explicit_plate_annex_distinguishes_bar_and_neighbor_connections(model):
    model.add_plate(((0, -2, 0), (4, -2, 0), (4, 0, 0), (0, 0, 0)))
    model.update_plate('P1', edge_plate_connections=((0, 'fixed'),))
    text = geometry_annexes(model, {'plates_connections': True})
    assert 'Barras: Articulado; Placas: Engastado' in text
    assert 'Barra B1; Placa P2' in text
    assert 'Apoiado' not in text
