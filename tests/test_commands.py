import pytest

from osa.commands import CommandSession
from osa.model import StructuralModel
from osa.rendering.action_renderer import ActionRenderer
from osa.sections import calculate_section_properties
from osa.services import ModelService
from osa.services.action_service import ActionService
from osa.ui.color_palette import MEMBER_COLOR_CELLS


def session():
    model = StructuralModel()
    return model, CommandSession(ModelService(model))


def test_action_labels_use_up_to_three_decimal_places_without_trailing_zeros():
    assert ActionRenderer._format_number(1.23456) == "1,235"
    assert ActionRenderer._format_number(1.230) == "1,23"
    assert ActionRenderer._format_number(4.0) == "4"
    assert ActionRenderer._format_number(-0.0004) == "0"


def test_action_force_drawing_keeps_nonzero_sizes_between_point_one_and_one():
    assert ActionRenderer._force_height(10.0, 10.0) == pytest.approx(1.0)
    assert ActionRenderer._force_height(0.01, 10.0) == pytest.approx(0.1)
    assert ActionRenderer._force_height(0.0, 10.0) == pytest.approx(0.0)


@pytest.mark.parametrize("command", ["node", "node 0,5,8", "member N1,N2", "rigid N1,N2"])
def test_geometry_commands_are_not_available_as_text_commands(command):
    model, commands = session()

    response = commands.submit(command)

    assert response.level == "error"
    assert response.message == "Não é um comando válido"
    assert not model.nodes
    assert not model.bars
    assert not model.rigid_bars


def test_split_member_creates_equally_spaced_nodes_and_inherits_member_properties():
    model, commands = session()
    model.add_node("N1", 0, 0, 0)
    model.add_node("N2", 6, 3, 0)
    model.add_bar("B1", "N1", "N2")
    model.update_member_rotation("B1", 35)
    model.update_member_releases("B1", (True, False, True, False, True, False) * 2)
    model.update_member_solid_face_offsets("B1", (0.2, -0.3))

    commands.start_member_split("B1")
    invalid = commands.submit("2.0")
    assert invalid.level == "error"
    assert commands.pending == "split_parts"

    response = commands.submit("3")

    assert response.level == "success"
    assert response.model_changed
    assert response.split_member_names == ("B1", "B2", "B3")
    assert tuple(model.nodes) == ("N1", "N2", "N3", "N4")
    assert (model.nodes["N3"].x, model.nodes["N3"].y) == pytest.approx((2.0, 1.0))
    assert (model.nodes["N4"].x, model.nodes["N4"].y) == pytest.approx((4.0, 2.0))
    assert tuple((bar.start_node, bar.end_node) for bar in model.bars.values()) == (
        ("N1", "N3"), ("N3", "N4"), ("N4", "N2"),
    )
    assert all(model.bars[name].rotation == 35 for name in response.split_member_names)
    assert model.bars["B1"].releases == (True, False) * 6
    assert model.bars["B2"].releases == (False,) * 12
    assert model.bars["B3"].releases == (False,) * 12
    assert model.bars["B1"].solid_face_offsets == (0.2, 0.0)
    assert model.bars["B2"].solid_face_offsets == (0.0, 0.0)
    assert model.bars["B3"].solid_face_offsets == (0.0, -0.3)


@pytest.mark.parametrize("parts", (2, 3))
def test_split_keeps_each_release_and_flexibility_at_its_original_endpoint(parts):
    model, _commands = session()
    model.add_node("N1", 0, 0, 0)
    model.add_node("N2", 6, 0, 0)
    model.add_bar("B1", "N1", "N2")
    releases = (True, False, False, True, True, True, False, True, True, False, False, False)
    flexibility = (11, 0, 0, 22, 33, 44)
    model.update_member_releases("B1", releases)
    model.update_member_rotation_flexibility_percent("B1", flexibility)

    _, names = ModelService(model).split_member("B1", parts)

    for index, name in enumerate(names):
        bar = model.bars[name]
        assert bar.releases == tuple(
            value if (position % 2 == 0 and index == 0)
            or (position % 2 == 1 and index == parts - 1) else False
            for position, value in enumerate(releases)
        )
        assert bar.rotation_flexibility_percent == tuple(
            value if (position % 2 == 0 and index == 0)
            or (position % 2 == 1 and index == parts - 1) else 0
            for position, value in enumerate(flexibility)
        )


@pytest.mark.parametrize("value", ("1", "0", "-2", "2.0", "duas"))
def test_split_member_accepts_only_integer_parts_greater_than_one(value):
    model, commands = session()
    model.add_node("N1", 0, 0, 0)
    model.add_node("N2", 1, 0, 0)
    model.add_bar("B1", "N1", "N2")

    commands.start_member_split("B1")
    response = commands.submit(value)

    assert response.level == "error"
    assert "inteiro maior que 1" in response.message
    assert commands.pending == "split_parts"
    assert tuple(model.bars) == ("B1",)


def test_reverse_member_swaps_its_endpoints_without_changing_its_identity():
    model, _commands = session()
    model.add_node("N1", 0, 0, 0)
    model.add_node("N2", 4, 0, 0)
    model.add_bar("B1", "N1", "N2")

    member = ModelService(model).reverse_member("B1")

    assert member.name == "B1"
    assert model.bars["B1"].start_node == "N2"
    assert model.bars["B1"].end_node == "N1"


def test_normalize_member_directions_uses_the_first_different_global_coordinate():
    model, _commands = session()
    model.add_node("N1", 4, 0, 0)
    model.add_node("N2", 0, 0, 0)
    model.add_node("N3", 0, 5, 0)
    model.add_node("N4", 0, 0, 7)
    model.add_bar("B1", "N1", "N2")
    model.add_bar("B2", "N3", "N4")
    model.add_bar("B3", "N2", "N3")

    service = ModelService(model)

    assert service.normalize_member_directions() == ("B1", "B2")
    assert (model.bars["B1"].start_node, model.bars["B1"].end_node) == ("N2", "N1")
    assert (model.bars["B2"].start_node, model.bars["B2"].end_node) == ("N4", "N3")
    assert (model.bars["B3"].start_node, model.bars["B3"].end_node) == ("N2", "N3")
    assert service.normalize_member_directions() == ()


def test_join_members_merges_collinear_members_and_removes_the_interface_node():
    model, _commands = session()
    model.add_node("N1", 0, 0, 0)
    model.add_node("N2", 2, 0, 0)
    model.add_node("N3", 5, 0, 0)
    model.add_bar("B1", "N1", "N2")
    model.add_bar("B2", "N2", "N3")
    model.update_member_rotation("B1", 30)

    joined = ModelService(model).join_members("B1", "B2")

    assert joined.name == "B1"
    assert tuple(model.bars) == ("B1",)
    assert tuple(model.nodes) == ("N1", "N3")
    assert model.bars["B1"].start_node == "N1"
    assert model.bars["B1"].end_node == "N3"
    assert model.bars["B1"].rotation == 30


def test_join_members_rejects_members_that_are_not_collinear():
    model, _commands = session()
    model.add_node("N1", 0, 0, 0)
    model.add_node("N2", 2, 0, 0)
    model.add_node("N3", 2, 2, 0)
    model.add_bar("B1", "N1", "N2")
    model.add_bar("B2", "N2", "N3")

    with pytest.raises(ValueError, match="colineares"):
        ModelService(model).join_members("B1", "B2")

    assert tuple(model.bars) == ("B1", "B2")
    assert tuple(model.nodes) == ("N1", "N2", "N3")


@pytest.mark.parametrize("names", [("B1", "B3", "B2"), ("B2", "B3", "B1"), ("B3", "B1", "B2")])
def test_join_selected_members_merges_full_chain_independently_of_selection_order(names):
    model, _commands = session()
    for index in range(4):
        model.add_node(f"N{index + 1}", index, index * 2, index * 3)
    for index in range(1, 4):
        model.add_bar(f"B{index}", f"N{index}", f"N{index + 1}")
    ModelService(model).reverse_member("B2")
    joined = ModelService(model).join_selected_members(names)
    assert tuple(model.bars) == (names[0],)
    assert {joined.start_node, joined.end_node} == {"N1", "N4"}
    assert set(model.nodes) == {"N1", "N4"}


@pytest.mark.parametrize("failure", ["noncollinear", "gap", "support", "nodal_load", "branch"])
def test_join_selected_members_validates_entire_group_before_changing_model(failure):
    model, _commands = session()
    for index in range(5):
        model.add_node(f"N{index + 1}", index, 0, 0)
    for index in range(1, 4):
        model.add_bar(f"B{index}", f"N{index}", f"N{index + 1}")
    names = ("B1", "B2", "B3")
    if failure == "noncollinear":
        model.update_node("N4", 3, 1, 0)
    elif failure == "gap":
        names = ("B1", "B3")
    elif failure == "support":
        model.update_node_supports("N3", (True, False, False, False, False, False))
    elif failure == "nodal_load":
        ActionService(model).add_node_force("N3", "Z", -5, "Caso")
    else:
        model.add_node("N6", 2, 1, 0)
        model.add_bar("B4", "N3", "N6")
    model.add_scene_view("Vista")
    model.set_scene_members_hidden({"B2", "B3"}, True)
    before = (
        model.bars.copy(), model.nodes.copy(), model.actions.copy(), model.revision,
        {name: hidden.copy() for name, hidden in model.scene_views.items()},
    )
    with pytest.raises(ValueError):
        ModelService(model).join_selected_members(names)
    assert (model.bars, model.nodes, model.actions, model.revision, model.scene_views) == before


def test_copy_member_properties_copies_only_the_selected_member_fields():
    model, _commands = session()
    model.add_node("N1", 0, 0, 0)
    model.add_node("N2", 2, 0, 0)
    model.add_node("N3", 4, 0, 0)
    model.add_node("N4", 6, 0, 0)
    model.add_bar("B1", "N1", "N2")
    model.add_bar("B2", "N3", "N4")
    model.update_bar_material("B1", "ASTM A36", model.materials["ASTM A36"])
    model.update_bar_section("B1", "W Laminado")
    model.update_member_profile("B1", "W 200 x 15.0", {"d": 200, "bf": 100, "tw": 6, "tf": 8})
    model.update_member_color("B1", "#0969da")
    model.update_member_rotation("B1", 45)
    model.update_member_solid_face_offsets("B1", (0.15, 0.25))
    model.update_member_releases("B1", (True, False, True, False, True, False) * 2)
    original_target_nodes = (model.bars["B2"].start_node, model.bars["B2"].end_node)

    copied = ModelService(model).copy_member_properties(
        "B1",
        "B2",
        frozenset({"color", "material", "section", "rotation", "offsets", "releases"}),
    )

    source = model.bars["B1"]
    assert copied.material == source.material
    assert copied.material_values == source.material_values
    assert copied.section == source.section
    assert copied.profile == source.profile
    assert copied.section_geometry == source.section_geometry
    assert copied.color == source.color
    assert copied.rotation == source.rotation
    assert copied.solid_face_offsets == source.solid_face_offsets
    assert copied.releases == source.releases
    assert (copied.start_node, copied.end_node) == original_target_nodes


def test_copy_member_properties_keeps_unselected_fields_on_the_destination():
    model, _commands = session()
    model.add_node("N1", 0, 0, 0)
    model.add_node("N2", 2, 0, 0)
    model.add_node("N3", 4, 0, 0)
    model.add_node("N4", 6, 0, 0)
    model.add_bar("B1", "N1", "N2")
    model.add_bar("B2", "N3", "N4")
    model.update_member_color("B1", "#0969da")
    model.update_member_rotation("B2", 135)

    copied = ModelService(model).copy_member_properties("B1", "B2", frozenset({"color"}))

    assert copied.color == "#0969da"
    assert copied.rotation == 135


@pytest.mark.parametrize("source_tension,target_tension", [(True, False), (False, True)])
def test_copy_releases_transfers_tension_only_state(source_tension, target_tension):
    model, _ = session()
    for index in range(4):
        model.add_node(f"N{index + 1}", index, 0, 0)
    model.add_bar("B1", "N1", "N2")
    model.add_bar("B2", "N3", "N4")
    model.update_member_tension_only("B1", source_tension)
    model.update_member_tension_only("B2", target_tension)
    model.copy_bar_properties("B1", "B2", frozenset({"color"}))
    assert model.bars["B2"].tension_only == target_tension
    model.copy_bar_properties("B1", "B2", frozenset({"releases"}))
    assert model.bars["B2"].tension_only == source_tension


def test_copy_elements_translates_members_and_creates_unselected_endpoint_nodes():
    model, _commands = session()
    model.add_node("N1", 0, 0, 0)
    model.add_node("N2", 4, 0, 0)
    model.add_bar("B1", "N1", "N2")
    model.update_member_color("B1", "#0969da")
    model.update_member_rotation("B1", 25)

    copied_nodes, copied_members = ModelService(model).copy_elements(
        (), ("B1",), (0, 0, 4),
    )

    assert copied_nodes == ("N3", "N4")
    assert copied_members == ("B2",)
    copied = model.bars["B2"]
    assert (model.nodes[copied.start_node].x, model.nodes[copied.start_node].z) == (0, 4)
    assert (model.nodes[copied.end_node].x, model.nodes[copied.end_node].z) == (4, 4)
    assert copied.color == "#0969da"
    assert copied.rotation == 25


def test_copy_elements_reuses_existing_nodes_and_skips_duplicate_members():
    model, _commands = session()
    model.add_node("N1", 0, 0, 0)
    model.add_node("N2", 4, 0, 0)
    model.add_bar("B1", "N1", "N2")

    copied_nodes, copied_members = ModelService(model).copy_elements(
        ("N1", "N2"), ("B1",), (0, 0, 0),
    )

    assert copied_nodes == ()
    assert copied_members == ()
    assert tuple(model.nodes) == ("N1", "N2")
    assert tuple(model.bars) == ("B1",)


def test_portico_command_creates_a_concrete_four_column_portal_without_rigid_connections():
    model, commands = session()

    response = commands.submit("portico")

    assert response.level == "success"
    assert response.model_changed
    assert response.message == "Pórtico criado."
    assert len(model.nodes) == 8
    assert len(model.bars) == 8
    assert not model.rigid_bars
    assert all(member.solid_face_offsets == (0.0, 0.0) for member in model.bars.values())
    assert all(member.solid_section_offsets == (0.0, 0.0) for member in model.bars.values())
    assert {
        (node.x, node.y, node.z)
        for node in model.nodes.values()
        if node.z == 0.0
    } == {(0.0, 0.0, 0.0), (4.0, 0.0, 0.0), (4.0, 4.0, 0.0), (0.0, 4.0, 0.0)}
    assert {
        (node.x, node.y, node.z)
        for node in model.nodes.values()
        if node.z == 3.8
    } == {
        (0.0, 0.0, 3.8), (4.0, 0.0, 3.8),
        (4.0, 4.0, 3.8), (0.0, 4.0, 3.8),
    }
    assert all(
        model.nodes[member.start_node].z == 3.8
        and model.nodes[member.end_node].z == 3.8
        for member in model.bars.values()
        if model.nodes[member.start_node].z == 3.8
    )
    assert all(node.supports == (True, True, True, False, False, False)
               for node in model.nodes.values() if node.z == 0.0)
    assert all(member.material == "Concreto C30" for member in model.bars.values())
    assert all(member.section == "Retangular" for member in model.bars.values())
    assert all(member.profile == "R 200 x 400" for member in model.bars.values())
    assert all(member.geometry_dict() == {"b": 200.0, "h": 400.0} for member in model.bars.values())


def test_load_command_validates_target_before_asking_for_its_type():
    model, commands = session()
    model.add_node("N3", 0, 0, 0)
    model.add_node("N4", 1, 0, 0)
    model.add_bar("B3", "N3", "N4")

    assert commands.submit("load").message == "Informe a identidade do nó ou da barra."
    response = commands.submit("n3")
    assert response.message == "Informe o tipo de ação: Força ou Momento."
    assert commands.pending == "load_type"
    assert commands.load_target == ("node", ("N3",))

    commands.cancel()
    commands.submit("load")
    response = commands.submit("b3")
    assert response.message == "Informe o tipo de ação: Força ou Momento."
    assert commands.load_target == ("member", ("B3",))


def test_load_command_repeats_when_target_does_not_exist():
    model, commands = session()
    commands.submit("load")

    response = commands.submit("N99")

    assert response.level == "error"
    assert response.message == "Não existe nó ou barra chamado 'N99'."
    assert commands.pending == "load_target"
    model.add_node("N99", 0, 0, 0)
    assert commands.submit("N99").message == "Informe o tipo de ação: Força ou Momento."


def test_member_distributed_force_command_flow():
    model, commands = session()
    model.add_node("N3", 0, 0, 0)
    model.add_node("N4", 4, 0, 0)
    model.add_bar("B3", "N3", "N4")

    commands.submit("load")
    commands.submit("B3")
    assert commands.submit("Força").message == "Informe o sistema de direção: Global ou Local."
    assert commands.submit("Global").message == "Informe a direção global: X, Y ou Z."
    assert commands.submit("Y").message == "Informe a força linear na barra (kN/m)."
    response = commands.submit("-2,5;1.25")

    assert response.level == "success"
    assert len(response.distributed_member_forces) == 1
    load = response.distributed_member_forces[0]
    assert load.target == "B3"
    assert load.direction == "Y"
    assert load.initial == -2.5
    assert load.final == 1.25
    assert load.reference == "global"
    assert commands.pending is None


def test_member_distributed_force_can_use_the_local_direction():
    model, commands = session()
    model.add_node("N1", 0, 0, 0)
    model.add_node("N2", 4, 0, 0)
    model.add_bar("B1", "N1", "N2")

    commands.submit("load")
    commands.submit("B1")
    commands.submit("força")
    assert commands.submit("local").message == "Informe a direção local: X, Y ou Z."
    assert commands.submit("Z").message == "Informe a força linear na barra (kN/m)."
    response = commands.submit("1,5")

    load = response.distributed_member_forces[0]
    assert load.direction == "Z"
    assert load.reference == "local"
    assert load.initial == load.final == 1.5


def test_selfweight_creates_negative_global_z_loads_from_member_mass():
    model, commands = session()
    model.add_node("N1", 0, 0, 0)
    model.add_node("N2", 4, 0, 0)
    model.add_bar("B1", "N1", "N2")
    model.update_bar_material("B1", "ASTM A36", model.materials["ASTM A36"])
    geometry = {"d": 200, "bf": 100, "tw": 6, "tf": 8}
    model.update_bar_section("B1", "W Laminado")
    model.update_member_profile("B1", "W 200 x 15.0", geometry)

    response = commands.submit("selfweight")

    assert response.level == "instruction"
    assert "ASTM A36" in response.message
    assert "Todos" in response.message
    assert commands.pending == "selfweight_material"
    response = commands.submit("ASTM A36")
    assert response.message.endswith("(Sim/Não)")
    assert commands.pending == "selfweight_confirmation"
    response = commands.submit("sim")

    assert response.level == "success"
    assert response.selfweights[0].target == "B1"
    expected_mass = calculate_section_properties("W Laminado", geometry, 7850).mass_kg_m
    assert response.selfweights[0].value == pytest.approx(-expected_mass * 9.80665e-3)


def test_selfweight_confirmation_rejects_invalid_answers_and_can_be_cancelled():
    model, commands = session()
    model.add_node("N1", 0, 0, 0)
    model.add_node("N2", 4, 0, 0)
    model.add_bar("B1", "N1", "N2")
    model.update_bar_material("B1", "ASTM A36", model.materials["ASTM A36"])
    model.update_bar_section("B1", "W Laminado")
    model.update_member_profile("B1", "W 200 x 15.0", {"d": 200, "bf": 100, "tw": 6, "tf": 8})

    commands.submit("selfweight")
    commands.submit("ASTM A36")
    invalid = commands.submit("talvez")
    assert invalid.level == "error"
    assert commands.pending == "selfweight_confirmation"
    cancelled = commands.submit("não")
    assert cancelled.message == "Operação cancelada."
    assert commands.pending is None


def test_selfweight_filters_members_by_selected_material_and_lists_custom_materials():
    model, commands = session()
    model.materials["Material leve"] = (10000000.0, 5000000.0, 0.2, 4.903325)
    model.add_node("N1", 0, 0, 0)
    model.add_node("N2", 4, 0, 0)
    model.add_node("N3", 8, 0, 0)
    model.add_bar("B1", "N1", "N2")
    model.add_bar("B2", "N2", "N3")
    geometry = {"d": 200, "bf": 100, "tw": 6, "tf": 8}
    model.update_bar_material("B1", "ASTM A36", model.materials["ASTM A36"])
    model.update_bar_material("B2", "Material leve", model.materials["Material leve"])
    for name in ("B1", "B2"):
        model.update_bar_section(name, "W Laminado")
        model.update_member_profile(name, "W 200 x 15.0", geometry)

    prompt = commands.submit("selfweight")
    assert "Material leve" in prompt.message
    assert "Todos" in prompt.message
    selected = commands.submit("material LEVE")
    assert selected.message.endswith("(Sim/Não)")
    created = commands.submit("sim")
    assert tuple(weight.target for weight in created.selfweights) == ("B2",)
    expected = calculate_section_properties("W Laminado", geometry, 500).mass_kg_m
    assert created.selfweights[0].value == pytest.approx(-expected * 9.80665e-3)


def test_selfweight_locks_the_active_action_and_toggles_off():
    model, commands = session()
    model.add_node("N1", 0, 0, 0)
    model.add_node("N2", 4, 0, 0)
    model.add_bar("B1", "N1", "N2")
    model.update_bar_section("B1", "W Laminado")
    model.update_member_profile("B1", "W 200 x 15.0", {"d": 200, "bf": 100, "tw": 6, "tf": 8})
    commands.set_active_load_case("Peso próprio")
    service = ActionService(model)
    service.add_member_selfweight("B1", -0.452, "Peso próprio")

    blocked = commands.submit("load")
    assert blocked.level == "error"
    assert blocked.message == "A ação atual está restrita apenas a cargas de peso próprio."
    assert commands.pending is None

    removed = commands.submit("selfweight")
    assert removed.remove_selfweight
    service.remove_selfweight("Peso próprio")
    assert not service.has_selfweight("Peso próprio")
    assert commands.submit("load").message == "Informe a identidade do nó ou da barra."


def test_force_replaces_the_same_direction_only_within_its_action():
    model = StructuralModel()
    service = ActionService(model)

    service.add_member_distributed_force("B3", "Y", -2, -2, "Peso próprio")
    service.add_member_distributed_force("B3", "Y", -5, -3, "Peso próprio")
    service.add_member_distributed_force("B3", "Y", -1, -1, "Ação variável")
    service.add_member_distributed_force("B3", "Z", -1, -1, "Peso próprio")

    assert len(model.actions) == 3
    own_weight_y = next(action for action in model.actions.values() if action.load_case == "Peso próprio" and action.kind.endswith("Y"))
    assert own_weight_y.components == (-5.0, -3.0)


def test_member_moment_is_uniform_and_uses_the_selected_local_direction():
    model, commands = session()
    model.add_node("N1", 0, 0, 0)
    model.add_node("N2", 4, 0, 0)
    model.add_bar("B1", "N1", "N2")

    commands.submit("load")
    commands.submit("B1")
    assert commands.submit("Momento").message == "Informe a direção local: X, Y ou Z."
    assert commands.submit("Z").message == "Informe o momento (kNm/m)."
    response = commands.submit("-12,5")

    assert response.level == "success"
    assert len(response.member_moments) == 1
    moment = response.member_moments[0]
    assert moment.target == "B1"
    assert moment.direction == "Z"
    assert moment.value == -12.5
    assert commands.pending is None


def test_load_command_applies_a_variable_force_to_multiple_members():
    model, commands = session()
    for name, x in (("N1", 0), ("N2", 1), ("N3", 2), ("N4", 3), ("N5", 4), ("N6", 5)):
        model.add_node(name, x, 0, 0)
    for name, start, end in (("B1", "N1", "N2"), ("B2", "N3", "N4"), ("B3", "N5", "N6")):
        model.add_bar(name, start, end)

    commands.submit("load")
    commands.submit("b1,B2,b3")
    commands.submit("força")
    commands.submit("global")
    commands.submit("Z")
    response = commands.submit("1,25;3.4")

    assert [load.target for load in response.distributed_member_forces] == ["B1", "B2", "B3"]
    assert all((load.initial, load.final) == (1.25, 3.4) for load in response.distributed_member_forces)


def test_load_command_repeats_when_nodes_and_members_are_mixed():
    model, commands = session()
    model.add_node("N1", 0, 0, 0)
    model.add_node("N2", 1, 0, 0)
    model.add_bar("B1", "N1", "N2")
    commands.submit("load")

    response = commands.submit("N1,B1")

    assert response.level == "error"
    assert response.message == "Os elementos informados devem ser todos nós ou todas barras."
    assert commands.pending == "load_target"
    assert commands.submit("N1,N2").message == "Informe o tipo de ação: Força ou Momento."


def test_load_command_applies_a_point_force_to_multiple_nodes():
    model, commands = session()
    model.add_node("N1", 0, 0, 0)
    model.add_node("N2", 1, 0, 0)

    commands.submit("load")
    commands.submit("N1,n2")
    commands.submit("força")
    assert commands.submit("X").message == "Informe a força no nó (kN)."
    response = commands.submit("-12,5")

    assert [(force.target, force.direction, force.value) for force in response.node_forces] == [
        ("N1", "X", -12.5), ("N2", "X", -12.5),
    ]


def test_load_command_applies_a_node_moment_in_the_global_direction():
    model, commands = session()
    model.add_node("N1", 0, 0, 0)
    model.add_node("N2", 1, 0, 0)

    commands.submit("load")
    commands.submit("N1,n2")
    assert commands.submit("momento").message == "Informe a direção global: X, Y ou Z."
    assert commands.submit("Z").message == "Informe o momento no nó (kNm)."
    response = commands.submit("-8,5")

    assert [(moment.target, moment.direction, moment.value) for moment in response.node_moments] == [
        ("N1", "Z", -8.5), ("N2", "Z", -8.5),
    ]


def test_member_moment_replaces_only_the_previous_moment_in_same_action_and_direction():
    model = StructuralModel()
    service = ActionService(model)

    service.add_member_distributed_force("B1", "X", 1, 1, "Peso próprio")
    service.add_member_moment("B1", "X", 10, "Peso próprio")
    service.add_member_moment("B1", "X", -8, "Peso próprio")
    service.add_member_moment("B1", "Y", 4, "Peso próprio")

    assert len(model.actions) == 3
    moment = next(action for action in model.actions.values() if action.kind == "member_moment_X")
    assert moment.components == (-8.0,)


def test_galpao_does_not_leave_a_pending_command():
    model, commands = session()
    assert commands.submit("galpao").model_changed
    assert commands.pending is None
    assert len(model.nodes) == 408
    assert len(model.bars) == 839
    available_colors = {color for color, _, _ in MEMBER_COLOR_CELLS}

    def assert_member_color(members, color):
        assert members
        assert {member.color for member in members} == {color}
        assert color in available_colors

    coordinates = {(node.x, node.y, node.z) for node in model.nodes.values()}
    expected_coordinates = {
        *((x, y, 0.0) for x in (0.0, 12.0) for y in (0.0, 5.0, 10.0, 15.0, 20.0)),
        *((x, y, 3.0) for x in (0.0, 12.0) for y in (0.0, 5.0, 10.0, 15.0, 20.0)),
        *((-0.4, y, 3.04) for y in (0.0, 5.0, 10.0, 15.0, 20.0)),
        *((-2.0, y, 3.2) for y in (0.0, 5.0, 10.0, 15.0, 20.0)),
        *((x, start_y + 5.0 * part / 3.0, z)
          for x, z in ((-0.4, 3.04), (-2.0, 3.2))
          for start_y in (0.0, 5.0, 10.0, 15.0)
          for part in (1, 2)),
        *((index * 0.5, y, 6.0)
          for index in range(25) for y in (0.0, 5.0, 10.0, 15.0, 20.0)),
        *((index * 0.5, y, 6.5 + 0.05 * min(index * 0.5, 12.0 - index * 0.5))
          for index in range(25) for y in (0.0, 5.0, 10.0, 15.0, 20.0)),
        *((float(x), start_y + 5.0 * part / 3.0, 6.5 + 0.05 * min(x, 12.0 - x))
          for x in range(0, 13, 2)
          for start_y in (0.0, 5.0, 10.0, 15.0)
          for part in (1, 2)),
        *((float(x), start_y + 5.0 * fraction, 6.5 + 0.05 * min(x, 12.0 - x))
          for x in range(0, 13, 2)
          for start_y in (0.0, 5.0, 10.0, 15.0)
          for fraction in (0.12, 0.88)),
    }
    assert coordinates == {
        tuple(round(value, 3) for value in point) for point in expected_coordinates
    }
    assert all(
        node.supports[:3] == (True, True, True)
        for node in model.nodes.values()
        if node.z == 0.0
    )
    concrete_members = [member for member in model.bars.values()
                        if member.material == "Concreto C30"]
    assert len(concrete_members) == 44
    assert all(
        member.section == "Retangular"
        for member in concrete_members
    )
    column_segments = [
        member for member in concrete_members
        if model.nodes[member.start_node].x == model.nodes[member.end_node].x
        and model.nodes[member.start_node].y == model.nodes[member.end_node].y
    ]
    longitudinal_beams = [member for member in concrete_members if member not in column_segments]
    assert len(column_segments) == 20
    assert len(longitudinal_beams) == 24
    assert all(
        member.profile == "R 250 x 500"
        and member.geometry_dict() == {"b": 250.0, "h": 500.0}
        for member in column_segments
    )
    assert_member_color(column_segments, "#6e7781")
    assert all(
        member.profile == "R 200 x 400"
        and member.geometry_dict() == {"b": 200.0, "h": 400.0}
        for member in longitudinal_beams
    )
    assert_member_color(longitudinal_beams, "#6e7781")
    assert all(
        abs(abs(model.nodes[member.start_node].z - model.nodes[member.end_node].z) - 3.0) < 1e-9
        and member.rotation == 90
        for member in column_segments
    )
    assert all(
        model.nodes[member.start_node].x == model.nodes[member.end_node].x
        and model.nodes[member.start_node].y != model.nodes[member.end_node].y
        and model.nodes[member.start_node].z == model.nodes[member.end_node].z
        and abs(abs(model.nodes[member.start_node].y - model.nodes[member.end_node].y) - 5.0) < 1e-9
        and member.rotation == 0
        for member in longitudinal_beams
    )

    cantilevers = [member for member in model.bars.values()
                   if member.profile == "W 200 x 15.0"]
    assert len(cantilevers) == 10
    assert all(
        member.material == "ASTM A36"
        and member.section == "W Laminado"
        and member.geometry_dict() == {"d": 200.0, "bf": 100.0, "tw": 4.3, "tf": 5.2}
        for member in cantilevers
    )
    assert_member_color(cantilevers, "#6e7781")
    cantilever_layout = {
        frozenset((
            (model.nodes[member.start_node].x, model.nodes[member.start_node].y,
             model.nodes[member.start_node].z),
            (model.nodes[member.end_node].x, model.nodes[member.end_node].y,
             model.nodes[member.end_node].z),
        ))
        for member in cantilevers
    }
    assert cantilever_layout == {
        frozenset(((start_x, y, start_z), (end_x, y, end_z)))
        for y in (0.0, 5.0, 10.0, 15.0, 20.0)
        for start_x, start_z, end_x, end_z in (
            (0.0, 3.0, -0.4, 3.04),
            (-0.4, 3.04, -2.0, 3.2),
        )
    }
    cantilever_node_names = {
        node_name
        for member in cantilevers
        for node_name in (member.start_node, member.end_node)
    }

    truss_members = [member for member in model.bars.values()
                     if member.profile == "U 100 x 50 x 3"]
    assert len(truss_members) == 485
    assert all(
        member.material == "ASTM A36"
        and member.section == "U Formado"
        and member.profile == "U 100 x 50 x 3"
        and member.geometry_dict() == {"d": 100.0, "bf": 50.0, "t": 3.0}
        for member in truss_members
    )

    def endpoints(member):
        return model.nodes[member.start_node], model.nodes[member.end_node]

    bottom_chords = [
        member for member in truss_members
        if endpoints(member)[0].z == endpoints(member)[1].z == 6.0
        and endpoints(member)[0].x != endpoints(member)[1].x
    ]
    top_chords = [
        member for member in truss_members
        if endpoints(member)[0].z > 6.0 and endpoints(member)[1].z > 6.0
        and endpoints(member)[0].x != endpoints(member)[1].x
    ]
    verticals = [
        member for member in truss_members
        if endpoints(member)[0].x == endpoints(member)[1].x
    ]
    assert len(bottom_chords) == 120
    assert len(top_chords) == 120
    assert len(verticals) == 125
    assert all(member.rotation == 90 for member in bottom_chords)
    assert all(member.rotation == 270 for member in top_chords)
    assert_member_color(bottom_chords, "#6e7781")
    assert_member_color(top_chords, "#6e7781")
    assert_member_color(verticals, "#6e7781")
    assert all(
        member.rotation == (180 if endpoints(member)[0].x > 6.0 else 0)
        for member in verticals
    )

    diagonals = [
        member for member in truss_members
        if model.nodes[member.start_node].x != model.nodes[member.end_node].x
        and model.nodes[member.start_node].z != model.nodes[member.end_node].z
        and min(model.nodes[member.start_node].z, model.nodes[member.end_node].z) == 6.0
    ]
    assert len(diagonals) == 120
    assert all(member.rotation == 270 for member in diagonals)
    assert_member_color(diagonals, "#6e7781")
    assert all(
        abs(abs(model.nodes[member.start_node].x - model.nodes[member.end_node].x) - 0.5) < 1e-9
        and 0.5 <= abs(model.nodes[member.start_node].z - model.nodes[member.end_node].z) <= 0.8
        for member in diagonals
    )

    purlins = [member for member in model.bars.values()
               if member.profile == "C Laminado 127 x 50 x 17 x 3.00"]
    assert len(purlins) == 164
    roof_purlins = [member for member in purlins
                    if model.nodes[member.start_node].x >= 0.0]
    overhang_purlins = [member for member in purlins
                        if model.nodes[member.start_node].x < 0.0]
    assert len(roof_purlins) == 140
    assert len(overhang_purlins) == 24
    assert_member_color(purlins, "#6e7781")
    assert all(
        member.material == "ASTM A36"
        and member.section == "C Formado"
        and member.profile == "C Laminado 127 x 50 x 17 x 3.00"
        and member.geometry_dict() == {"d": 127.0, "bf": 50.0, "c": 17.0, "t": 3.0}
        for member in purlins
    )
    assert all(
        model.nodes[member.start_node].x == model.nodes[member.end_node].x
        and model.nodes[member.start_node].y != model.nodes[member.end_node].y
        and model.nodes[member.start_node].z == model.nodes[member.end_node].z
        for member in purlins
    )
    assert {
        round(abs(model.nodes[member.start_node].y - model.nodes[member.end_node].y), 9)
        for member in roof_purlins
    } == {0.6, 1.067, 1.666}
    assert all(
        abs(abs(model.nodes[member.start_node].y - model.nodes[member.end_node].y)
            - 5.0 / 3.0) < 0.001
        for member in overhang_purlins
    )
    assert {model.nodes[member.start_node].x for member in roof_purlins} == set(range(0, 13, 2))
    assert all(
        member.rotation == (357 if model.nodes[member.start_node].x < 6.0
                            else 183 if model.nodes[member.start_node].x > 6.0
                            else 0)
        for member in roof_purlins
    )
    assert all(
        member.rotation == 186
        and model.nodes[member.start_node].x == model.nodes[member.end_node].x
        and model.nodes[member.start_node].x in {-0.4, -2.0}
        and abs(abs(model.nodes[member.start_node].y - model.nodes[member.end_node].y)
                - 5.0 / 3.0) < 0.001
        for member in overhang_purlins
    )
    upper_chord_nodes = {
        node_name
        for member in top_chords
        for node_name in (member.start_node, member.end_node)
    }
    assert all(
        node_name in upper_chord_nodes
        for member in roof_purlins
        for node_name in (member.start_node, member.end_node)
        if model.nodes[node_name].y in (0.0, 5.0, 10.0, 15.0, 20.0)
    )
    assert all(
        node_name in cantilever_node_names
        for member in overhang_purlins
        for node_name in (member.start_node, member.end_node)
        if model.nodes[node_name].y in (0.0, 5.0, 10.0, 15.0, 20.0)
    )

    round_bars = [member for member in model.bars.values()
                  if member.profile == "Barra Redonda Ø10 mm"]
    braces = [member for member in round_bars
              if abs(abs(model.nodes[member.start_node].y - model.nodes[member.end_node].y) - 5.0) < 1e-9]
    ridge_braces = [member for member in round_bars
                    if abs(abs(model.nodes[member.start_node].y - model.nodes[member.end_node].y)
                           - 5.0 / 3.0) < 0.001]
    purlin_ties = [member for member in round_bars
                   if model.nodes[member.start_node].y == model.nodes[member.end_node].y]
    assert len(braces) == 24
    assert len(ridge_braces) == 16
    assert len(purlin_ties) == 32
    assert all(
        member.material == "ASTM A36"
        and member.section == "Barra Circular"
        and member.profile == "Barra Redonda Ø10 mm"
        and member.geometry_dict() == {"d": 10.0}
        for member in round_bars
    )
    assert_member_color(round_bars, "#6e7781")
    brace_layout = {
        frozenset((
            (model.nodes[member.start_node].x, model.nodes[member.start_node].y),
            (model.nodes[member.end_node].x, model.nodes[member.end_node].y),
        ))
        for member in braces
    }
    brace_layout_expected = set()
    for y1, y2 in ((0.0, 5.0), (15.0, 20.0)):
        for x1, x2 in zip(range(0, 13, 2), range(2, 13, 2)):
            brace_layout_expected.add(frozenset(((x1, y1), (x2, y2))))
            brace_layout_expected.add(frozenset(((x2, y1), (x1, y2))))
    assert brace_layout == brace_layout_expected
    purlin_tie_layout = {
        frozenset((
            (model.nodes[member.start_node].x, model.nodes[member.start_node].y),
            (model.nodes[member.end_node].x, model.nodes[member.end_node].y),
        ))
        for member in purlin_ties
    }
    assert purlin_tie_layout == {
        frozenset(((start_x, y), (end_x, y)))
        for start_x, end_x in ((4.0, 2.0), (2.0, 0.0), (8.0, 10.0), (10.0, 12.0))
        for y in {
            round(start_y + 5.0 * part / 3.0, 3)
            for start_y in (0.0, 5.0, 10.0, 15.0)
            for part in (1, 2)
        }
    }
    ridge_brace_layout = {
        frozenset((
            (model.nodes[member.start_node].x, model.nodes[member.start_node].y),
            (model.nodes[member.end_node].x, model.nodes[member.end_node].y),
        ))
        for member in ridge_braces
    }
    expected_ridge_brace_layout = set()
    for frame_index, frame_y in enumerate((0.0, 5.0, 10.0, 15.0, 20.0)):
        adjacent_y_positions = []
        if frame_index > 0:
            previous_y = (0.0, 5.0, 10.0, 15.0, 20.0)[frame_index - 1]
            adjacent_y_positions.append(previous_y + (frame_y - previous_y) * 2.0 / 3.0)
        if frame_index < 4:
            next_y = (0.0, 5.0, 10.0, 15.0, 20.0)[frame_index + 1]
            adjacent_y_positions.append(frame_y + (next_y - frame_y) / 3.0)
        for x in (4.0, 8.0):
            for adjacent_y in adjacent_y_positions:
                expected_ridge_brace_layout.add(
                    frozenset(((6.0, frame_y), (x, round(adjacent_y, 3))))
                )
    assert ridge_brace_layout == expected_ridge_brace_layout

    l_braces = [member for member in model.bars.values()
                if member.profile == "L Formado 30 x 30 x 3.00"]
    assert len(l_braces) == 64
    assert all(
        member.material == "ASTM A36"
        and member.section == "L Formado"
        and member.geometry_dict() == {"d": 30.0, "bf": 30.0, "t": 3.0}
        for member in l_braces
    )
    assert_member_color(l_braces, "#6e7781")
    roof_l_braces = [member for member in l_braces
                     if model.nodes[member.start_node].x >= 0.0
                     and model.nodes[member.end_node].x >= 0.0]
    marquee_l_braces = [member for member in l_braces
                        if model.nodes[member.start_node].x < 0.0
                        and model.nodes[member.end_node].x < 0.0]
    assert len(roof_l_braces) == 56
    assert len(marquee_l_braces) == 8
    knee_braces = [
        member for member in roof_l_braces
        if model.nodes[member.start_node].y != model.nodes[member.end_node].y
    ]
    rigid_roof_braces = [
        member for member in roof_l_braces
        if model.nodes[member.start_node].y == model.nodes[member.end_node].y
    ]
    assert len(knee_braces) == 40
    assert len(rigid_roof_braces) == 16
    assert all(
        model.nodes[member.start_node].y == model.nodes[member.end_node].y
        and {model.nodes[member.start_node].x, model.nodes[member.end_node].x} in (
            {4.0, 6.0}, {6.0, 8.0}
        )
        for member in rigid_roof_braces
    )
    assert {model.nodes[member.start_node].y for member in rigid_roof_braces} == {
        round(start_y + 5.0 * part / 3.0, 3)
        for start_y in (0.0, 5.0, 10.0, 15.0)
        for part in (1, 2)
    }
    knee_brace_layout = {
        frozenset((
            (model.nodes[member.start_node].x, model.nodes[member.start_node].y),
            (model.nodes[member.end_node].x, model.nodes[member.end_node].y),
        ))
        for member in knee_braces
    }
    assert knee_brace_layout == {
        frozenset(((x, brace_y), (x, support_y)))
        for x in map(float, range(2, 12, 2))
        for start_y, end_y in zip((0.0, 5.0, 10.0, 15.0), (5.0, 10.0, 15.0, 20.0))
        for brace_y, support_y in ((start_y + 0.6, start_y), (end_y - 0.6, end_y))
    }
    assert all(
        abs(abs(model.nodes[member.start_node].y - model.nodes[member.end_node].y) - 0.6) < 1e-9
        and {model.nodes[member.start_node].z, model.nodes[member.end_node].z}
        == {6.0, 6.5 + 0.05 * min(model.nodes[member.start_node].x,
                                  12.0 - model.nodes[member.start_node].x)}
        for member in knee_braces
    )
    assert {
        frozenset((model.nodes[member.start_node].x, model.nodes[member.end_node].x))
        for member in marquee_l_braces
    } == {frozenset((-0.4, -2.0))}
    assert {model.nodes[member.start_node].y for member in marquee_l_braces} == {
        round(start_y + 5.0 * part / 3.0, 3)
        for start_y in (0.0, 5.0, 10.0, 15.0)
        for part in (1, 2)
    }

    for y in (0.0, 5.0, 10.0, 15.0, 20.0):
        roof_heights = {
            node.x: node.z
            for node in model.nodes.values()
            if node.y == y and node.z == 6.5 + 0.05 * min(node.x, 12.0 - node.x)
        }
        assert roof_heights[0.0] == roof_heights[12.0] == 6.5
        assert roof_heights[6.0] == 6.8
        assert abs((roof_heights[6.0] - roof_heights[0.0]) / 6.0 - 0.05) < 1e-9
        assert abs((roof_heights[12.0] - roof_heights[6.0]) / 6.0 + 0.05) < 1e-9


def test_unknown_command_does_not_change_the_model():
    model, commands = session()

    response = commands.submit("comando-desconhecido")

    assert response.level == "error"
    assert not response.model_changed
    assert commands.pending is None
    assert not model.nodes
    assert not model.bars


def test_barrabieng_creates_only_a_fixed_concrete_beam_with_one_z_load():
    model, commands = session()

    response = commands.submit("barrabieng")

    assert response.level == "success"
    assert response.model_changed
    assert len(model.nodes) == 2
    assert len(model.bars) == 1
    assert len(model.actions) == 1
    assert {(node.x, node.y, node.z) for node in model.nodes.values()} == {
        (0.0, 0.0, 0.0), (2.0, 0.0, 0.0),
    }
    assert all(node.supports == (True,) * 6 for node in model.nodes.values())
    member = next(iter(model.bars.values()))
    assert member.material == "Concreto C30"
    assert member.section == "Retangular"
    assert member.profile == "R 200 x 400"
    assert member.geometry_dict() == {"b": 200.0, "h": 400.0}
    action = next(iter(model.actions.values()))
    assert action.target == member.name
    assert action.kind == "member_distributed_force_Z"
    assert action.components == (-5.0, -5.0)
    assert action.load_case == "Ação permanente"


def test_mezanino_creates_three_steel_modules_with_catalogued_w_profiles():
    model, commands = session()

    response = commands.submit("mezanino")

    assert response.model_changed
    assert commands.pending is None
    assert len(model.nodes) == 34
    assert len(model.bars) == 54
    expected_coordinates = {
        *((x, y, z) for x in (0.0, 7.0, 14.0, 21.0) for y in (0.0, 4.0) for z in (0.0, 4.0)),
        *((x, y, 4.0) for x in (7.0 / 3, 14.0 / 3, 28.0 / 3, 35.0 / 3, 49.0 / 3, 56.0 / 3)
          for y in (0.0, 4.0)),
        *((x, 2.0, 4.0) for x in (0.0, 21.0)),
        *((x, y, 3.0) for x in (7.0, 14.0) for y in (1.0, 3.0)),
    }
    assert {(node.x, node.y, node.z) for node in model.nodes.values()} == {
        tuple(round(value, 3) for value in point) for point in expected_coordinates
    }
    assert all(
        node.supports[:3] == (True, True, True)
        for node in model.nodes.values()
        if node.z == 0.0
    )
    assert all(member.material == "ASTM A36" for member in model.bars.values())
    profiles = {profile: [member for member in model.bars.values() if member.profile == profile]
                for profile in ("W 250 x 44.8", "W 310 x 44.5", "W 200 x 22.5", "BC 10.0")}
    assert {profile: len(members) for profile, members in profiles.items()} == {
        "W 250 x 44.8": 8,
        "W 310 x 44.5": 18,
        "W 200 x 22.5": 12,
        "BC 10.0": 16,
    }
    columns = profiles["W 250 x 44.8"]
    assert all(member.rotation == 90 for member in columns)
    assert all(member.releases == (False,) * 8 + (True,) * 4
               for member in profiles["W 200 x 22.5"])
    for member in profiles["W 310 x 44.5"]:
        start_x = model.nodes[member.start_node].x
        end_x = model.nodes[member.end_node].x
        is_middle_module = 7.0 < (start_x + end_x) / 2 < 14.0
        start_on_column = not is_middle_module and start_x in (0.0, 7.0, 14.0, 21.0)
        end_on_column = not is_middle_module and end_x in (0.0, 7.0, 14.0, 21.0)
        assert member.releases == (False,) * 8 + (
            start_on_column, end_on_column, start_on_column, end_on_column,
        )
    braces = profiles["BC 10.0"]
    assert all(
            member.section == "Barra Circular"
            and member.geometry_dict() == {"d": 10.0}
            and member.releases == (False,) * 8 + (True,) * 4
            for member in braces
        )
    assert all(model.nodes[member.start_node].x == model.nodes[member.end_node].x
               for member in braces)
    assert {
        frozenset(((model.nodes[member.start_node].y, model.nodes[member.start_node].z),
                   (model.nodes[member.end_node].y, model.nodes[member.end_node].z)))
        for member in braces
        if model.nodes[member.start_node].x in (0.0, 21.0)
    } == {
        frozenset(((0.0, 0.0), (2.0, 4.0))),
        frozenset(((4.0, 0.0), (2.0, 4.0))),
    }
    assert {
        frozenset(((model.nodes[member.start_node].y, model.nodes[member.start_node].z),
                   (model.nodes[member.end_node].y, model.nodes[member.end_node].z)))
        for member in braces
        if model.nodes[member.start_node].x in (7.0, 14.0)
    } == {
        frozenset((corner, hub))
        for hub, corners in (
            ((1.0, 3.0), ((0.0, 0.0), (0.0, 4.0), (4.0, 4.0))),
            ((3.0, 3.0), ((4.0, 0.0), (0.0, 4.0), (4.0, 4.0))),
        )
        for corner in corners
    }
    assert [(axis.label, axis.value) for axis in model.axes["X"]] == [
        ("1", 0.0), ("2", 7.0), ("3", 14.0), ("4", 21.0),
    ]
    assert [(axis.label, axis.value) for axis in model.axes["Y"]] == [("A", 0.0), ("B", 4.0)]
    assert [(axis.label, axis.value) for axis in model.axes["Z"]] == [("0", 0.0), ("400", 4.0)]


def test_mezanino_assigns_floor_loads_to_the_default_action_group():
    model, commands = session()
    model.set_selected_action_group("PP+AP+AV+4V")

    commands.submit("mezanino")

    assert model.selected_action_group == "PP+AP+AV"
    joists = [member for member in model.bars.values() if member.profile == "W 200 x 22.5"]
    edge_joists = {
        member.name for member in joists
        if model.nodes[member.start_node].x in (0.0, 21.0)
        or model.nodes[member.end_node].x in (0.0, 21.0)
    }
    middle_joists = {member.name for member in joists} - edge_joists
    assert len(edge_joists) == 4
    assert len(middle_joists) == 8

    selfweight = [
        action
        for action in model.actions.values()
        if action.load_case == "Peso próprio"
        and action.kind == "member_distributed_force_selfweight_Z"
    ]
    permanent = {
        action.target: action.components
        for action in model.actions.values()
        if action.load_case == "Ação permanente"
        and action.kind == "member_distributed_force_Z"
    }
    variable = {
        action.target: action.components
        for action in model.actions.values()
        if action.load_case == "Ação variável"
        and action.kind == "member_distributed_force_Z"
    }
    assert {action.target for action in selfweight} == set(model.bars)
    assert permanent == {
        **{name: (-1.17, -1.17) for name in middle_joists},
        **{name: (-0.58, -0.58) for name in edge_joists},
    }
    assert variable == {
        **{name: (-4.67, -4.67) for name in middle_joists},
        **{name: (-2.34, -2.34) for name in edge_joists},
    }
