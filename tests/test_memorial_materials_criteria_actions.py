from dataclasses import replace

import pytest

from osa.domain import ActionDefinition, ActionGroup, LoadCombination
from osa.model import StructuralModel
from osa.reports.structure_report import StructureReportBuilder


def mixed_model():
    model = StructuralModel()
    model.add_node("N1", 0, 0, 0)
    model.add_node("N2", 2, 0, 0)
    model.add_node("N3", 4, 0, 0)
    wood = next(name for name in model.materials if model.material_types[name] == "Madeira")
    for index, material in enumerate(("ASTM A36", wood), 1):
        model.add_bar(f"B{index}", f"N{index}", f"N{index + 1}")
        model.bars[f"B{index}"] = replace(model.bars[f"B{index}"], material=material)
    model.add_plate(((0., 0., 0.), (2., 0., 0.), (2., 2., 0.), (0., 2., 0.)), material="Concreto C30")
    return model


def test_material_tables_use_only_assigned_materials_and_appropriate_properties():
    model = mixed_model()
    text = StructureReportBuilder(model)._materials_section()
    assert text.count(r"\begin{longtable}") == 3
    assert "Tipo &" not in text
    steel, concrete, wood = [text.split(r"\caption{" + title + "}")[1].split(r"\end{longtable}")[0]
                             for title in ("Propriedades dos aços", "Propriedades dos concretos", "Propriedades das madeiras")]
    assert "$f_y$ (MPa)" in steel and "$f_u$ (MPa)" in steel
    assert "ASTM A36 & 200,00 & 76,90 & 0,30 & 250,0 & 400,0 & 76,98" in steel
    assert "$E_{cs}$ (GPa)" in concrete and "$G$ (GPa)" in concrete and r"$\nu$" in concrete
    assert "Concreto C30" in concrete and "ASTM A36" not in concrete
    assert "$E_{0,m}$ (GPa)" in wood and "$G$ (GPa)" in wood
    assert r"$\nu$" not in wood  # Catalog species do not supply this property.
    assert "$f_y$" not in concrete + wood and "$f_u$" not in concrete + wood
    assert "Concreto C25" not in text  # An unused catalog material.
    assert r"\textbf" not in text


def test_legacy_elastic_properties_are_preserved_without_invented_strengths():
    model = mixed_model()
    model.materials["ASTM A36"] = model.materials["ASTM A36"][:4]
    text = StructureReportBuilder(model)._materials_section()
    assert "ASTM A36 & 200,00 & 76,90 & 0,30 & -- & -- & 76,98" in text
    assert "Nenhum material" in StructureReportBuilder(StructuralModel())._materials_section()


@pytest.mark.parametrize("bars,plates", [(True, False), (False, True), (True, True)])
def test_criteria_is_prose_and_describes_only_present_element_types(bars, plates):
    model = mixed_model()
    if not bars:
        model.bars.clear()
    if not plates:
        model.plates.clear()
    text = StructureReportBuilder(model)._criteria_section()
    assert "PyNite pelo método dos elementos finitos" in text
    assert ("barras de pórtico espacial" in text) == bars
    assert ("placas discretizadas em elementos de casca quadrilaterais" in text) == plates
    assert "método dos deslocamentos" not in text
    assert "normas brasileiras aplicáveis" in text
    assert r"\begin{itemize}" not in text and r"\textbf" not in text


def test_actions_combination_filter_matches_selected_group_and_keeps_legacy_combinations():
    model = StructuralModel()
    model.action_groups["Grupo atual"] = ActionGroup("Grupo atual", (ActionDefinition("Permanente", "G"),))
    model.action_groups["Outro grupo"] = ActionGroup("Outro grupo", (ActionDefinition("Vento", "V"),))
    model.selected_action_group = "Grupo atual"
    for name, group in (("Combinação atual", "Grupo atual"), ("Combinação oculta", "Outro grupo"), ("Legada", None)):
        model.load_combinations[name] = LoadCombination(name, factors=(("G", 1.4),), action_group=group)
    text = StructureReportBuilder(model)._actions_section()
    assert "Combinação atual" in text and "Legada" in text
    assert "Combinação oculta" not in text and "Vento" not in text
    assert "NBR" not in text
    assert r"\psi_0" in text and r"\[F_d =" in text
    assert r"1{,}40\,\text{G}" in text
    model.selected_action_group = "Outro grupo"
    text = StructureReportBuilder(model)._actions_section()
    assert "Combinação oculta" in text and "Combinação atual" not in text
    model.load_combinations.pop("Combinação oculta")
    model.load_combinations.pop("Legada")
    assert "Nenhuma combinação cadastrada para o grupo" in StructureReportBuilder(model)._actions_section()
