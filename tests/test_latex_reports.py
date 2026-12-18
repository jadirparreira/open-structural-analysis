import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from osa.analysis import AnalysisRequest
from osa.analysis.pynite import PyniteAdapter
from osa.commands import CommandSession
from osa.model import StructuralModel
from osa.reports import figures, latex
from osa.reports.memorial_latex import export_element_memorial, memorial_to_latex
from osa.reports.structure_report import (
    ReportOptions,
    StructureReportBuilder,
    combination_expression,
    default_deformed_combinations,
    export_structure_report,
)
from osa.services import ModelService
from osa.services.action_service import ActionService
from osa.verification.runner import verify_model


@pytest.fixture(scope="module")
def analyzed_mezanino():
    model = StructuralModel()
    CommandSession(ModelService(model)).submit("mezanino")
    ActionService(model).ensure_default_combinations()
    model.analysis_results = PyniteAdapter().run(model, AnalysisRequest(tuple(model.load_combinations)))
    model.verification_results = verify_model(model)["results"]
    return model


def test_text_and_numbers_follow_latex_and_brazilian_conventions():
    assert latex.tex_escape("Aço 50% & Cia_1 — cm⁴ λ") == r"Aço 50\% \& Cia\_1 --- cm\textsuperscript{4} $\lambda$"
    assert latex.number(34364.18) == r"34\,364,18"
    assert latex.number(-1.5, 1) == "$-$1,5"
    assert latex.percent(0.9698) == r"97,0\,\%"
    assert latex.unit(None, "mm") == "--"


def test_geometry_settings_defaults_persistence_and_preview_export(analyzed_mezanino, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QAbstractSpinBox, QApplication, QMessageBox
    from osa.persistence.project_repository import ProjectRepository
    from osa.reports.structure_report import ReportExport
    from osa.ui import structure_report_preview
    from osa.ui.dialogs import MemorialSettingsDialog

    app = QApplication.instance() or QApplication([])
    scene_model = StructuralModel()
    scene_model.add_scene_view("Pavimento 1")
    dialog = MemorialSettingsDialog({}, {"results_table_mode": "summary"}, model=scene_model)
    assert all(check.isChecked() for check in dialog.results_bar_diagram_checks.values())
    assert all(check.isChecked() for check in dialog.results_plate_diagram_checks.values())
    assert dialog.results_show_deformation_check.isChecked()
    assert dialog.results_show_characteristic_reactions_check.isChecked()
    assert dialog.results_scale_input.buttonSymbols() == QAbstractSpinBox.ButtonSymbols.NoButtons
    assert not hasattr(dialog, "results_table_mode_selector")
    assert dialog.results_scale_input.text() == "50"
    assert dialog.results_scale_unit_label.text() == "×"
    dialog.results_bar_diagram_checks["Normal"].setChecked(False)
    dialog.results_plate_diagram_checks["Von Mises máximo (σvm,máx)"].setChecked(False)
    dialog.results_show_deformation_check.setChecked(False)
    dialog.results_show_characteristic_reactions_check.setChecked(False)
    assert not dialog.results_scale_input.isEnabled()
    assert dialog.results_scale_input.value() == 50
    dialog.results_scale_input.setValue(60)
    dialog.results_scene_selector.setCurrentText("Pavimento 1")
    assert not dialog.results_scene_enabled_check.isChecked()
    assert not dialog.results_options_widget.isEnabled()
    assert dialog.results_scale_input.value() == 50
    dialog.results_scene_enabled_check.setChecked(True)
    dialog.results_bar_diagram_checks["Torsor"].setChecked(False)
    dialog.results_scale_input.setValue(80)
    dialog.results_scene_selector.setCurrentText("Completo")
    assert not dialog.results_bar_diagram_checks["Normal"].isChecked()
    assert dialog.results_bar_diagram_checks["Torsor"].isChecked()
    assert dialog.results_scale_input.value() == 60

    controls = dialog.geometry_scene_controls["Completo"]
    assert all(selector.currentData() == "analytic" for selector in controls["modes"].values())
    assert [key for key, check in controls["views"].items() if check.isChecked()] == ["isometric", "top"]
    for key, mode in (("bottom", "executive"), ("east", "both")):
        selector = controls["modes"][key]
        selector.setCurrentIndex(selector.findData(mode))
    for key, check in controls["views"].items():
        check.setChecked(key in ("bottom", "east", "north"))
    floor = dialog.geometry_scene_controls["Pavimento 1"]
    floor["modes"]["top"].setCurrentIndex(floor["modes"]["top"].findData("both"))
    floor["views"]["isometric"].setChecked(False)
    assert not floor["modes"]["isometric"].isEnabled()
    assert floor["modes"]["top"].isEnabled()
    dialog._save()
    model = StructuralModel()
    model.detailing_data = {"memorial_cover_settings": dialog.result_cover_settings}
    path = tmp_path / "geometria.osa"
    repository = ProjectRepository()
    repository.save(model, path)
    restored = StructuralModel()
    repository.load(restored, path)
    settings = restored.detailing_data["memorial_cover_settings"]
    assert "results_table_mode" not in settings
    reopened = MemorialSettingsDialog({}, settings, model=scene_model)
    assert not reopened.results_bar_diagram_checks["Normal"].isChecked()
    assert reopened.results_bar_diagram_checks["Torsor"].isChecked()
    assert not reopened.results_plate_diagram_checks["Von Mises máximo (σvm,máx)"].isChecked()
    assert not reopened.results_show_deformation_check.isChecked()
    assert not reopened.results_show_characteristic_reactions_check.isChecked()
    assert reopened.results_scale_input.value() == 60
    reopened.results_scene_selector.setCurrentText("Pavimento 1")
    assert reopened.results_scene_enabled_check.isChecked()
    assert reopened.results_scale_input.value() == 80
    assert not reopened.results_bar_diagram_checks["Torsor"].isChecked()
    assert reopened.results_bar_diagram_checks["Normal"].isChecked()
    reopened.results_scene_selector.setCurrentText("Completo")

    controls = reopened.geometry_scene_controls["Completo"]
    assert controls["modes"]["bottom"].currentData() == "executive"
    assert controls["modes"]["east"].currentData() == "both"
    assert controls["modes"]["north"].currentData() == "analytic"
    assert [key for key, check in controls["views"].items() if check.isChecked()] == [
        "bottom", "east", "north",
    ]
    floor = reopened.geometry_scene_controls["Pavimento 1"]
    assert floor["modes"]["top"].currentData() == "both"
    assert [key for key, check in floor["views"].items() if check.isChecked()] == ["top"]
    floor["enabled"].setChecked(False)
    assert all(not selector.isEnabled() for selector in floor["modes"].values())
    assert not floor["views"]["top"].isEnabled()
    captured = []

    def export(model, destination, options, **kwargs):
        captured.append(options)
        return ReportExport(tex_path=tmp_path / "geometria.tex", pdf_path=destination)

    monkeypatch.setattr(structure_report_preview, "export_structure_report", export)
    worker = structure_report_preview.StructureReportPreviewWorker(analyzed_mezanino, cover_settings={**settings, "deformation_scale": 40})
    worker.run()
    assert not captured[0].results_bar_diagrams["Normal"]
    assert captured[0].results_bar_diagrams["Torsor"]
    assert not captured[0].results_plate_diagrams["Von Mises máximo (σvm,máx)"]
    assert not captured[0].results_show_deformation
    assert not captured[0].results_show_characteristic_reactions
    assert not captured[0].results_show_undeformed
    assert captured[0].results_show_max_displacement
    assert captured[0].deformation_scale == 40
    assert not hasattr(captured[0], "results_table_mode")
    assert captured[0].results_scene_views["Pavimento 1"]["enabled"]
    assert captured[0].results_scene_views["Pavimento 1"]["deformation_scale"] == 80

    assert captured[0].geometry_scene_views == settings["geometry_scene_views"]
    assert captured[0].geometry_scene_views["Completo"]["direction_modes"]["bottom"] == "executive"
    assert captured[0].geometry_scene_views["Completo"]["direction_modes"]["east"] == "both"
    assert captured[0].geometry_scene_views["Pavimento 1"]["views"] == ["top"]
    worker._temporary_directory.cleanup()
    for check in controls["views"].values():
        check.setChecked(False)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *_args: warnings.append(True))
    reopened._save()
    assert warnings and reopened.result_cover_settings is None
    legacy = MemorialSettingsDialog({}, {
        "geometry_model_mode": "both", "geometry_views": ["bottom"],
    }, model=scene_model)
    for controls in legacy.geometry_scene_controls.values():
        assert all(selector.currentData() == "both" for selector in controls["modes"].values())
        assert [key for key, check in controls["views"].items() if check.isChecked()] == ["bottom"]
    legacy.close()
    legacy = MemorialSettingsDialog({}, {"geometry_scene_views": {
        "Completo": {"model_mode": "executive", "views": ["top", "bottom"]},
    }}, model=scene_model)
    assert all(selector.currentData() == "executive"
               for selector in legacy.geometry_scene_controls["Completo"]["modes"].values())
    legacy.close()
    dialog.close()
    reopened.close()
    app.processEvents()


@pytest.mark.parametrize("purpose, opening", [
    ("verification", "a análise e a verificação estrutural"),
    ("design", "a análise e o dimensionamento estrutural"),
    ("assessment", "a avaliação da estrutura existente"),
])
def test_automatic_object_parameters_control_the_text(analyzed_mezanino, purpose, opening):
    options = ReportOptions(
        cover_work="Mezanino & Cliente", cover_address="Rua A, 50", object_purpose=purpose,
    )
    builder = StructureReportBuilder(analyzed_mezanino, options)
    builder.version = "2026.6.dev0"
    tex = builder._object_section()
    assert opening in tex and r"Mezanino \& Cliente" in tex
    assert "Rua A, 50" in tex and "dimensões aproximadas em planta" in tex
    assert "Open Structural Analysis 2026.6." in tex
    assert "dev0" not in tex and "PyNite" not in tex and "quantitativo" not in tex
    assert r"\textbf" not in tex and "Não integram o escopo" not in tex
    options.object_show_location = False
    options.object_show_dimensions = False
    options.object_show_software = False
    options.object_exclusions = "Fundações e ligações."
    tex = builder._object_section()
    assert "Rua A, 50" not in tex and "dimensões aproximadas" not in tex
    assert "Open Structural Analysis" not in tex
    assert "Não integram o escopo: Fundações e ligações." in tex


@pytest.mark.parametrize("custom_text", [None, "Objeto personalizado: Aço & Cia.\n\nEscopo revisto.", ""])
def test_object_settings_preview_persistence_and_export(analyzed_mezanino, tmp_path, monkeypatch, custom_text):
    from PySide6.QtWidgets import QApplication

    from osa.persistence.project_repository import ProjectRepository
    from osa.reports.structure_report import ReportExport
    from osa.ui import structure_report_preview
    from osa.ui.dialogs import MemorialSettingsDialog

    app = QApplication.instance() or QApplication([])
    dialog = MemorialSettingsDialog(
        {"work": "Mezanino Barreira", "address": "Rua A, 50"}, {}, model=analyzed_mezanino,
    )
    assert "Rua A, 50" in dialog.object_preview.toPlainText()
    dialog.object_checks["object_show_location"].setChecked(False)
    assert "Rua A, 50" not in dialog.object_preview.toPlainText()
    dialog.object_purpose_selector.setCurrentIndex(dialog.object_purpose_selector.findData("design"))
    dialog.object_exclusions_edit.setPlainText("Fundações.")
    assert "dimensionamento" in dialog.object_preview.toPlainText()
    assert "Não integram o escopo: Fundações." in dialog.object_preview.toPlainText()
    assert not dialog.object_preview.isReadOnly()
    assert not dialog.object_restore_button.isEnabled()
    if custom_text is not None:
        dialog.object_preview.setPlainText(custom_text)
        assert dialog.object_restore_button.isEnabled()
        dialog.object_checks["object_show_dimensions"].setChecked(False)
        assert dialog.object_preview.toPlainText() == custom_text
    dialog._save()
    model = StructuralModel()
    model.detailing_data = {"memorial_cover_settings": dialog.result_cover_settings}
    path = tmp_path / "objeto.osa"
    repository = ProjectRepository()
    repository.save(model, path)
    restored = StructuralModel()
    repository.load(restored, path)
    settings = restored.detailing_data["memorial_cover_settings"]
    reopened = MemorialSettingsDialog(dialog.result_project_settings, settings, model=analyzed_mezanino)
    assert reopened.object_preview.toPlainText() == dialog.object_preview.toPlainText()
    captured = []

    def export(model, destination, options, **kwargs):
        captured.append(StructureReportBuilder(model, options)._object_section())
        return ReportExport(tex_path=tmp_path / "objeto.tex", pdf_path=destination)

    monkeypatch.setattr(structure_report_preview, "export_structure_report", export)
    worker = structure_report_preview.StructureReportPreviewWorker(
        analyzed_mezanino, cover_settings={**settings, "work": "Mezanino Barreira", "address": "Rua A, 50"},
    )
    worker.run()
    assert captured == ["\\section{Objeto}\n" + latex.tex_escape(dialog.object_preview.toPlainText()) + "\n"]
    worker._temporary_directory.cleanup()
    if custom_text is not None:
        assert reopened.object_restore_button.isEnabled()
        reopened.object_restore_button.click()
        assert "O presente memorial de cálculo" in reopened.object_preview.toPlainText()
        assert "dimensões aproximadas" not in reopened.object_preview.toPlainText()
        assert not reopened.object_restore_button.isEnabled()
        reopened.object_checks["object_show_dimensions"].setChecked(True)
        assert "dimensões aproximadas" in reopened.object_preview.toPlainText()
        reopened._save()
        assert reopened.result_cover_settings["object_custom_text"] is None
    dialog.close()
    reopened.close()
    app.processEvents()


def test_engine_falls_back_to_bundled_tectonic(monkeypatch, tmp_path):
    monkeypatch.delenv("OSA_LATEX_ENGINE", raising=False)
    monkeypatch.setattr(latex.shutil, "which", lambda _name: None)
    bundled = tmp_path / "tectonic.exe"
    monkeypatch.setattr(latex, "bundled_tectonic", lambda: bundled)

    assert latex.find_latex_engine() == str(bundled)
    assert latex.engine_name(latex.find_latex_engine()) == "tectonic"


@pytest.mark.parametrize("custom_text", [None, "Descrição revista: Aço & Madeira.\n\nSegundo parágrafo.", ""])
def test_description_settings_are_saved_and_precede_the_analytical_summary(
    analyzed_mezanino, tmp_path, monkeypatch, custom_text,
):
    from PySide6.QtWidgets import QApplication

    from osa.persistence.project_repository import ProjectRepository
    from osa.reports.structure_report import ReportExport
    from osa.ui import structure_report_preview
    from osa.ui.dialogs import MemorialSettingsDialog

    app = QApplication.instance() or QApplication([])
    description = "Mezanino apoiado em pilares metálicos.\n\nVigas & contraventamentos."
    dialog = MemorialSettingsDialog({}, {}, model=analyzed_mezanino)
    assert dialog.description_edit.toPlainText() == ""
    dialog.description_edit.setPlainText(description)
    assert dialog.description_preview.toPlainText().startswith(description)
    assert dialog.description_restore_button.text() == "Texto original"
    assert not dialog.description_restore_button.isEnabled()
    if custom_text is not None:
        dialog.description_preview.setPlainText(custom_text)
        assert dialog.description_restore_button.isEnabled()
        assert dialog.description_restore_button.text() == "Restaurar texto automático"
        dialog.description_edit.setPlainText(description + " Informação adicional.")
        assert dialog.description_preview.toPlainText() == custom_text
    dialog._save()
    model = StructuralModel()
    model.detailing_data = {"memorial_cover_settings": dialog.result_cover_settings}
    repository = ProjectRepository()
    path = tmp_path / "descricao.osa"
    repository.save(model, path)
    restored = StructuralModel()
    repository.load(restored, path)
    settings = restored.detailing_data["memorial_cover_settings"]
    reopened = MemorialSettingsDialog({}, settings, model=analyzed_mezanino)
    assert reopened.description_edit.toPlainText() == dialog.description_edit.toPlainText()
    assert reopened.description_preview.toPlainText() == dialog.description_preview.toPlainText()
    captured = []

    def export(model, destination, options, **kwargs):
        captured.append(StructureReportBuilder(model, options)._description_section())
        return ReportExport(tex_path=tmp_path / "descricao.tex", pdf_path=destination)

    monkeypatch.setattr(structure_report_preview, "export_structure_report", export)
    worker = structure_report_preview.StructureReportPreviewWorker(analyzed_mezanino, cover_settings=settings)
    worker.run()
    tex = captured[0]
    if custom_text is None:
        assert tex.startswith("\\section{Descrição da estrutura}\n" + latex.tex_escape(description))
        assert tex.index(description.splitlines()[0]) < tex.index("Os limites envolventes")
        assert f"{len(analyzed_mezanino.nodes)} nós" in tex
        assert f"{len(analyzed_mezanino.bars)} barras analíticas e 0 placas" in tex
        assert tex.index("restrições de apoio") < tex.index("\\begin{itemize}")
        assert "Um mesmo elemento" not in tex
        assert "barras analíticas" not in tex[tex.index("\\begin{itemize}"):]
    else:
        assert tex.rstrip("\n") == ("\\section{Descrição da estrutura}\n" + latex.tex_escape(custom_text)).rstrip("\n")
        reopened.description_restore_button.click()
        assert reopened.description_preview.toPlainText().startswith(reopened.description_edit.toPlainText())
        assert "Os limites envolventes" in reopened.description_preview.toPlainText()
        assert reopened.description_restore_button.text() == "Texto original"
        assert not reopened.description_restore_button.isEnabled()
        reopened._save()
        assert reopened.result_cover_settings["description_custom_text"] is None
    worker._temporary_directory.cleanup()
    dialog.close()
    reopened.close()
    app.processEvents()


def test_combination_expression_multiplies_the_three_factor_columns(analyzed_mezanino):
    service = analyzed_mezanino.load_combinations["Combinação 03"]

    assert combination_expression(analyzed_mezanino, service) == (
        r"$1{,}00\,\text{PP} + 1{,}00\,\text{AP} + 0{,}60\,\text{AV}$"
    )
    assert default_deformed_combinations(analyzed_mezanino) == ("Combinação 03",)


def test_description_groups_analytical_members_by_material_and_section(analyzed_mezanino):
    from dataclasses import replace

    model = StructuralModel()
    model.nodes = dict(analyzed_mezanino.nodes)
    model.material_types = {"C30": "Concreto", "A36": "Aço", "Madeira": "Madeira"}
    template = next(iter(analyzed_mezanino.bars.values()))
    members = (
        ("concreto", "C30", "Retangular", "20 x 40", "Elementos de concreto armado"),
        ("laminado", "A36", "W Laminado", "W 250", "Perfis de aço laminados"),
        ("formado", "A36", "U Formado", "U 200", "Perfis de aço formados a frio"),
        ("tubo", "A36", "Tubular Circular", "Tubo 100", "Tubos de aço"),
        ("barra", "A36", "Barra Circular", "Barra 20", "Barras de aço"),
        ("madeira", "Madeira", "Retangular", "20 x 40", "Elementos de madeira"),
    )
    for name, material, family, profile, _category in members:
        model.bars[name] = replace(template, name=name, material=material, section=family, profile=profile)
    tex = StructureReportBuilder(model)._description_section()
    headings = [f"\\subsection{{{category}}}" for *_, category in members]
    assert [tex.index(heading) for heading in headings] == sorted(tex.index(heading) for heading in headings)
    for index, (_name, _material, family, profile, _category) in enumerate(members):
        block = tex.split(headings[index], 1)[1].split("\\subsection", 1)[0]
        label = f"{profile} --- Madeira" if _material == "Madeira" else profile
        assert f"{label}: 1 barra" in block
        assert f"{family} {profile}:" not in block
        assert block.count("\\item") == 1
    assert "Um mesmo elemento" not in tex
    model.bars = {"laminado": model.bars["laminado"]}
    tex = StructureReportBuilder(model)._description_section()
    assert headings[1] in tex
    assert all(heading not in tex for index, heading in enumerate(headings) if index != 1)


def test_description_groups_plates_by_material_and_thickness_with_true_area():
    from osa.domain.entities import Plate

    model = StructuralModel()
    model.material_types = {"C30": "Concreto", "A36": "Aço", "Pinus": "Madeira"}
    rectangle = ((0., 0., 0.), (2., 0., 0.), (2., 3., 0.), (0., 3., 0.))
    inclined = ((0., 0., 0.), (3., 0., 0.), (3., 3., 4.), (0., 3., 4.))
    for name, material, thickness, contour in (
        ("C1", "C30", 100., rectangle), ("C2", "C30", 100., rectangle),
        ("C3", "C30", 150., inclined), ("A1", "A36", 8., rectangle),
        ("M1", "Pinus", 20., rectangle),
    ):
        model.plates[name] = Plate(name=name, material=material, thickness_mm=thickness, contour=contour)
    tex = StructureReportBuilder(model)._description_section()
    assert "5 placas" in tex
    for category in ("Placas de concreto", "Placas de aço", "Placas de madeira"):
        assert f"\\subsection{{{category}}}" in tex
    assert "C30, R 100,00 mm: 2 placas (área total 12,00 m" in tex
    assert "C30, R 150,00 mm: 1 placa (área total 15,00 m" in tex
    assert "A36, R 8,00 mm: 1 placa" in tex
    assert "Pinus, R 20,00 mm: 1 placa" in tex
    assert "Outras placas" not in tex
    model.plates["subdividida"] = Plate(
        name="subdividida", material="C30", thickness_mm=100.,
        contour=((4., 0., 4.), (4., 5., 4.), (8., 5., 4.),
                 (8., 3.333, 4.), (8., 1.667, 4.), (8., 0., 4.)),
    )
    original_contour = model.plates["subdividida"].contour
    tex = StructureReportBuilder(model)._description_section()
    assert "C30, R 100,00 mm: 3 placas (área total 32,00 m" in tex
    assert model.plates["subdividida"].contour == original_contour
    model.plates["triangular"] = Plate(
        name="triangular", material="C30", thickness_mm=100.,
        contour=((0., 0., 0.), (2., 0., 0.), (0., 3., 0.)),
    )
    tex = StructureReportBuilder(model)._description_section()
    assert "C30, R 100,00 mm: 4 placas (área total 35,00 m" in tex
    assert "C30, espessura 100,00 mm" not in tex


def test_deformed_shape_is_drawn_from_sampled_member_displacements(analyzed_mezanino, tmp_path):
    result = analyzed_mezanino.analysis_results[-1]
    sampled = max(
        sum(sample[f"deflection_{axis}"] ** 2 for axis in "xyz") ** 0.5
        for member in result.member_results.values()
        for sample in member["samples"]
    )

    info = figures.render_deformed_shape(analyzed_mezanino, result, tmp_path / "deformada.pdf")

    assert info["max_mm"] == pytest.approx(sampled * 1000.0)
    assert info["location"].startswith("barra ")
    assert info["scale"] == 50.0
    assert (tmp_path / "deformada.pdf").read_bytes().startswith(b"%PDF")


def test_structure_report_has_reference_sections_tables_and_generated_figures(analyzed_mezanino, tmp_path):
    options = ReportOptions(subject="Mezanino metálico", location="São Paulo/SP", model_file="mezanino.osa")
    tex = StructureReportBuilder(analyzed_mezanino, options).build(tmp_path).read_text(encoding="utf-8")

    for heading in (
        "Objeto", "Descrição da estrutura", "Geometria", "Referências", "Materiais",
        "Modelo e critérios de cálculo", "Ações e combinações", "Combinações", "Resultados",
        "Quantitativo de material",
    ):
        assert f"\\section{{{heading}}}" in tex or f"\\subsection{{{heading}}}" in tex
    assert r"\usepackage{booktabs}" in tex and r"\pageref{LastPage}" in tex and r"\tableofcontents" in tex
    assert r"\NOK" in tex and r"\OK" in tex
    assert "Não disponível nesta versão." not in tex
    assert "\\section{Estado-limite último — ELU}" not in tex
    assert "\\section{Estado-limite de serviço — ELS}" not in tex
    assert r"\ref{tab:elu}" not in tex and r"\ref{tab:els}" not in tex
    assert "W 310 x 44.5" in tex and "Combinação 03" in tex
    assert r"\lfoot{\footnotesize Mezanino metálico}" in tex
    assert r"arquivo \texttt{mezanino.osa}" not in tex
    for name in ("modelo_capa.pdf", "deformada_01.pdf", "geometria_3d.pdf", "geometria_planta.pdf"):
        assert (tmp_path / "fig" / name).is_file()
        assert f"fig/{name}" in tex
    assert "\\section{Conclusões}" not in tex
    assert "\\section{Conclusões e recomendações}" not in tex
    assert tex.index("\\section{Anexos}") < tex.index("\\subsection{Lista de nós e coordenadas}")
    geometry = tex.split("\\section{Geometria}", 1)[1].split("\\section{Referências}", 1)[0]
    assert "Lista de nós e coordenadas" not in geometry


def test_pdf_export_without_latex_keeps_the_tex_project(analyzed_mezanino, tmp_path, monkeypatch):
    from osa.reports import structure_report

    monkeypatch.setattr(structure_report, "find_latex_engine", lambda: None)

    export = export_structure_report(analyzed_mezanino, tmp_path / "laudo.pdf", ReportOptions())

    assert export.pdf_path is None and "Overleaf" in export.error
    assert export.tex_path == tmp_path / "laudo_latex" / "laudo.tex"
    assert export.tex_path.is_file()


@pytest.mark.skipif(latex.find_latex_engine() is None, reason="nenhum compilador LaTeX disponível")
def test_structure_report_compiles_to_pdf(analyzed_mezanino, tmp_path):
    export = export_structure_report(analyzed_mezanino, tmp_path / "laudo.pdf", ReportOptions(subject="Mezanino"))

    assert export.error is None, export.error
    assert export.pdf_path.read_bytes().startswith(b"%PDF")


@pytest.mark.skipif(latex.find_latex_engine() is None, reason="nenhum compilador LaTeX disponível")
@pytest.mark.parametrize("preceding_content", [False, True])
def test_geometry_fits_two_analytical_or_executive_figures_per_page(
    analyzed_mezanino, tmp_path, preceding_content,
):
    from PySide6.QtPdf import QPdfDocument
    from PySide6.QtWidgets import QApplication
    from osa.reports.geometry_options import GEOMETRY_ANNEXES

    app = QApplication.instance() or QApplication([])
    builder = StructureReportBuilder(analyzed_mezanino, ReportOptions(
        geometry_model_mode="both", geometry_annexes={key: False for key, _label in GEOMETRY_ANNEXES},
    ))
    figures_folder = tmp_path / "fig"
    figures_folder.mkdir()
    path = tmp_path / "geometria.tex"
    introduction = "Texto introdutório.\\par\\vspace*{0.45\\textheight}\\par\n" if preceding_content else ""
    path.write_text(
        builder._preamble() + "\n\\begin{document}\n"
        + introduction + builder._geometry_section(figures_folder) + "\n\\end{document}\n",
        encoding="utf-8",
    )
    pdf = latex.compile_latex(path)
    document = QPdfDocument()
    assert document.load(str(pdf)) == QPdfDocument.Error.None_
    texts = [document.getAllText(page).text() for page in range(document.pageCount())]
    assert [text.count("Figura") for text in texts if "Figura" in text] == [2, 2]
    assert document.pageCount() == (3 if preceding_content else 2)
    assert all("As vistas a seguir" in text for text in texts if "Geometria" in text)
    document.close()
    app.processEvents()


@pytest.mark.skipif(latex.find_latex_engine() is None, reason="nenhum compilador LaTeX disponível")
def test_geometry_next_scene_starts_in_remaining_page_space(analyzed_mezanino, tmp_path):
    from copy import copy
    from PySide6.QtPdf import QPdfDocument
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    model = copy(analyzed_mezanino)
    model.scene_views = {"Completo": (), "Mezanino": ()}
    builder = StructureReportBuilder(model, ReportOptions(geometry_scene_views={
        "Completo": {"views": ["top"], "model_mode": "analytic"},
        "Mezanino": {"views": ["isometric", "top"], "model_mode": "analytic"},
    }))
    figures_folder = tmp_path / "fig"
    figures_folder.mkdir()
    path = tmp_path / "geometria.tex"
    path.write_text(
        builder._preamble() + "\n\\begin{document}\n"
        + builder._geometry_section(figures_folder) + "\n\\end{document}\n",
        encoding="utf-8",
    )
    document = QPdfDocument()
    assert document.load(str(latex.compile_latex(path))) == QPdfDocument.Error.None_
    texts = [document.getAllText(page).text() for page in range(document.pageCount())]
    assert [text.count("Figura") for text in texts] == [2, 1]
    assert "Mezanino" in texts[0]
    document.close()
    app.processEvents()


def test_element_memorial_html_becomes_latex_sections_tables_and_equations(tmp_path):
    marker = "OSA_EQUATION_OBJECT_0000_END"
    html = (
        "<div><h2>Memória de cálculo de elemento estrutural</h2><h3>1. Dados do elemento</h3>"
        "<table><tr><td>Seção</td><td>W 310 x 44.5</td></tr><tr><td>Área bruta (Ag)</td><td>57,2 cm²</td></tr></table>"
        '<p style="font-weight:700">Tração axial — ABNT NBR 8800:2024, 5.2</p>'
        f'<p align="center" style="text-align:center">{marker}</p></div>'
    )

    tex = memorial_to_latex(html, {marker: r"N_{t,Rd} = \dfrac{A_g f_y}{\gamma_{a1}} = 1,10"}, element="Pilar P1")

    assert r"\section{Dados do elemento}" in tex
    assert r"\subsection{Tração axial --- ABNT NBR 8800:2024, 5.2}" in tex
    assert r"Seção & W 310 x 44.5\\" in tex and r"57,2 cm\textsuperscript{2}" in tex
    assert r"\displaystyle N_{t,Rd} = \dfrac{A_g f_y}{\gamma_{a1}} = 1{,}10" in tex
    assert "Pilar P1" in tex and r"\end{document}" in tex

    export = export_element_memorial(html, {marker: "x = 1"}, tmp_path / "memorial.tex")
    assert export.tex_path.read_text(encoding="utf-8").startswith(r"\documentclass")


def test_long_equations_wrap_at_full_size(tmp_path):
    marker = "OSA_EQUATION_OBJECT_0000_END"
    formula = (
        r"M_{\ell} = \dfrac{k_{\ell}\cdot\pi^2\cdot E\cdot W_y}{12(1-\nu^2)\cdot(b_w/t)^2}"
        r" = \dfrac{22,3759\cdot\pi^2\cdot 20000\,\mathrm{kN/cm^2}\cdot140,4885\,\mathrm{cm^3}}"
        r"{12(1-0^2)\cdot 38,1053^2} = 35612,2962\,\mathrm{kN\,cm} = 356,123\,\mathrm{kN\,m}"
    )
    tex = memorial_to_latex(f'<p align="center">{marker}</p>', {marker: formula})
    assert r"\resizebox" not in tex
    assert r"$\displaystyle M_{\ell}" in tex
    assert r"\relpenalty" in tex and r"\binoppenalty" in tex
    if latex.find_latex_engine():
        source = tmp_path / "equation.tex"
        source.write_text(tex, encoding="utf-8")
        latex.compile_latex(source)
        assert r"Overfull \hbox" not in source.with_suffix(".log").read_text(errors="replace")


def test_memorial_dialog_exports_latex_project(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QFileDialog, QPushButton

    from osa.ui.calculation_memorial_dialog import CalculationMemorialDialog, MemorialExportSuccessDialog
    from osa.ui.latex_export import TEX_FILTER

    app = QApplication.instance() or QApplication([])
    destination = tmp_path / "memorial"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args, **_kwargs: (str(destination), TEX_FILTER))
    shown = []
    monkeypatch.setattr(MemorialExportSuccessDialog, "exec", lambda self: shown.append(True))

    dialog = CalculationMemorialDialog({"element_name": "Viga V1", "members": ("B1",)})
    dialog.findChild(QPushButton, "exportMemorial").click()

    exported = tmp_path / "memorial.tex"
    assert exported.is_file() and "Viga V1" in exported.read_text(encoding="utf-8")
    assert shown == [True]
    dialog.close()
    app.processEvents()


def test_structure_report_dialog_collects_cover_data_and_deformed_combinations(analyzed_mezanino, tmp_path):
    from PySide6.QtWidgets import QApplication

    from osa.ui.structure_report_dialog import StructureReportDialog

    app = QApplication.instance() or QApplication([])
    dialog = StructureReportDialog(analyzed_mezanino, tmp_path / "mezanino.osa")
    dialog.location_input.setText("Curitiba/PR")

    options = dialog.options()

    assert options.subject == "mezanino" and options.location == "Curitiba/PR"
    assert options.model_file == "mezanino.osa"
    assert options.deformed_combinations == ("Combinação 03",)
    assert options.deformation_scale == 50.0
    dialog.close()
    app.processEvents()


@pytest.mark.parametrize('text', ['', '  \n ', 'Parecer do usuário: Aço & Cia.\n\nRevisão de 80%.'])
def test_conclusions_are_optional_user_text_persisted_and_forwarded_to_export(analyzed_mezanino, tmp_path, monkeypatch, text):
    from PySide6.QtWidgets import QApplication

    from osa.persistence.project_repository import ProjectRepository
    from osa.reports.structure_report import ReportExport
    from osa.ui import structure_report_preview
    from osa.ui.dialogs import MemorialSettingsDialog

    app = QApplication.instance() or QApplication([])
    dialog = MemorialSettingsDialog({}, {}, model=analyzed_mezanino)
    assert dialog.conclusions_edit.toPlainText() == ''
    dialog.conclusions_edit.setPlainText(text)
    dialog._save()
    model = StructuralModel()
    model.detailing_data = {'memorial_cover_settings': dialog.result_cover_settings}
    path = tmp_path / 'conclusoes.osa'
    repository = ProjectRepository()
    repository.save(model, path)
    restored = StructuralModel()
    repository.load(restored, path)
    settings = restored.detailing_data['memorial_cover_settings']
    reopened = MemorialSettingsDialog({}, settings, model=analyzed_mezanino)
    assert reopened.conclusions_edit.toPlainText() == text.strip()
    captured = []
    def export(_model, destination, options, **_kwargs):
        captured.append(options)
        return ReportExport(tex_path=tmp_path / 'conclusoes.tex', pdf_path=destination)
    monkeypatch.setattr(structure_report_preview, 'export_structure_report', export)
    worker = structure_report_preview.StructureReportPreviewWorker(analyzed_mezanino, cover_settings=settings)
    worker.run()
    assert captured[0].conclusions_text == text.strip()
    section = StructureReportBuilder(analyzed_mezanino, captured[0])._conclusions_section()
    if text.strip():
        assert section == '\\section{Conclusões}\n' + latex.tex_escape(text.strip()) + '\n'
    else:
        assert section == ''
    worker._temporary_directory.cleanup()
    dialog.close()
    reopened.close()
    app.processEvents()
