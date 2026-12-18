"""Janela principal e composição dos componentes visuais."""
import copy
import logging
import math
import shutil
import threading
from tempfile import TemporaryDirectory
import uuid
from dataclasses import replace

import numpy as np
from PySide6.QtCore import QSettings, QThread, QThreadPool, Signal, Slot

from osa.domain.node_components import node_component_geometry_signature
from osa.analysis import AnalysisRequest
from osa.analysis.pynite import PyniteAdapter
from osa.integrations import ClaudeCodeIntegration, LocalMcpIntegration
from osa.mcp import LocalMcpServer, McpApplication
from osa.rendering.local_axes_renderer import LocalAxesRenderer
from osa.rendering.plate_result_display import (
    DEFAULT_PLATE_RESULT_DISPLAY_MODE,
    is_plate_result_display_mode,
)
from osa.sections import section_shape
from osa.services import AnalysisService, ResultService
from osa.services.steel_quantities import steel_plate_rows
from osa.services.component_accessories import component_accessory_rows
from osa.services.plate_contour import plate_contour
from osa.transcriptions import is_import_path
from osa.transcriptions.plates import require_no_pending_plates

from .analysis_panel import ProcessingPanel, VerificationPanel
from .analysis_worker import AnalysisWorker
from .axes_panel import AxesPanel
from .calculation_properties_panel import CalculationPropertiesPanel
from .node_components_dialog import NodeComponentsDialog
from .command_bar import CommandBar, CommandHistory
from .verification_calculator import CalculatorTopPalette, VerificationCalculator
from .common import *
from .dialogs import (
    PROJECT_MANUAL_URL,
    AboutDialog,
    ActionDialog,
    ActionGroupDialog,
    CombinationsDialog,
    DetailingExportSuccessDialog,
    DetailingViewsDialog,
    ComponentDetailsDialog,
    ErrorDialog,
    MemberSnapSplitDialog,
    MemorialGenerationDialog,
    MemorialSettingsDialog,
    PlateClosureDialog,
    ProgramSettingsDialog,
    ProjectSheetSettingsDialog,
    ProjectSheetTextDialog,
    RemoveProjectSheetDialog,
    SelfweightDialog,
    SettingsDialog,
    UnsavedChangesDialog,
)
from .sheet_line_panel import ProjectSheetLinePanel
from .dimension_panel import ProjectSheetDimensionPanel
from .displacement_panel import DisplacementPanel
from .detailing_preview import (
    DETAILING_LINEWORK_VERSION, DetailingViewPreview, _ModelSnapshot,
)
from .detailing_viewport import _DetachedDetailingScene
from .group_positioning import group_endpoint_faces
from .home import HomePage
from .import_dialogs import ImportReportDialog, PrjImportDialog
from .loading_indicator import LoadingIndicator
from .mcp_dispatcher import McpQtDispatcher
from .member_placement_panel import MemberPlacementEditor
from .plate_placement_panel import PlatePlacementEditor
from .plate_section_panel import PlateSectionPanel
from .navigation_buttons import LeftArrowButton, RightArrowButton, SlopedPlaneButton
from .palettes import (
    ActionTopPalette,
    AnalysisTopPalette,
    DetailingTopPalette,
    DetailingModePalette,
    MemorialTopPalette,
    VerificationModePalette,
    ProjectSheetsPalette,
    FloatingPalette,
    MemberPropertyCopyPanel,
    PaletteTooltip,
    TopIconPalette,
    VerificationTopPalette,
)
from .project_load_worker import ProjectLoadWorker
from .project_sheet import (
    ProjectSheetDetailGroupPanel,
    ProjectSheetDetailIdentifierPanel,
    ProjectSheetElevationIdentifierPanel,
    ProjectSheetIdentificationPanel,
    ProjectSheetSectionPanel,
    ProjectSheetViewPanel,
    ProjectSheetWorkspace,
    default_project_sheet_settings,
)
from .project_sheet_refresh import SheetLineworkSignals, SheetLineworkTask
from .sheet_tables import InsertSheetTableDialog, RevisionTableEditor, initial_revision_rows, revision_rows_for, steel_profile_rows
from .property_panel import PropertyPanel
from .reference_panel import ReferenceImportDialog, ReferencePanel
from .section_panel import (
    HPLaminadoSectionPanel,
    ILaminadoSectionPanel,
    LLaminadoSectionPanel,
    ParametricSectionPanel,
    TLaminadoSectionPanel,
    ULaminadoSectionPanel,
    WLaminadoSectionPanel,
)
from .split_member_dialog import SplitMemberDialog
from .structure_report_preview import StructureReportPreview, StructureReportPreviewWorker
from .subtractions_panel import SubtractionsPanel
from .verification_worker import VerificationWorker
from .window_frame import TitleBar, WindowFrame
from .weld_symbols import WeldTool
from osa.services.base_plate_details import (
    COMPONENT_IDENTIFIER_KINDS, component_identifier, update_component_identifier,
    ensure_base_plate_annotations,
)


class _ProjectLoadingDialog(QDialog):
    def reject(self) -> None:
        """Keep the modal loading state visible until the load finishes."""


_LOGGER = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    mcp_model_changed = Signal()
    mcp_view_changed = Signal(str, bool)
    mcp_scene_views_changed = Signal()
    mcp_active_action_changed = Signal(str)
    mcp_analysis_view_changed = Signal(str, str)
    mcp_analysis_diagrams_changed = Signal(bool)
    mcp_session_changed = Signal(str)

    _initial_framing_commands = frozenset({"barrabieng", "galpao", "mezanino", "portico"})
    _project_file_filter = "Modelo OSA (*.osa)"
    _open_file_filter = _project_file_filter
    _import_file_filter = "Projeto PRJ (*.prj *.prj.zip)"
    _interface_commands = frozenset({
        "bar", "plate", "split", "splitplate", "joinplates", "join", "rigid", "copy", "move", "cprop", "measure", "axes",
        "nodeforce", "nodemoment", "memberforce", "membermoment", "group", "ungroup",
        "action", "load", "selfweight", "combinations", "analyze", "verify", "report", "grid",
        "configaxes", "nodelabels", "memberlabels", "platelabels", "localaxes", "nodes",
        "solids", "releases", "semirigid", "supports", "components", "scene", "configreference",
    })

    def __init__(self) -> None:
        super().__init__()
        self.model = StructuralModel()
        self._model_access_lock = threading.RLock()
        self.model_service = ModelService(self.model)
        self.material_service = MaterialService(self.model)
        self.action_service = ActionService(self.model)
        self.section_service = SectionService(self.model)
        self.section_property_service = SectionPropertyService()
        self.project_service = ProjectService(self.model)
        self.analysis_service = AnalysisService(self.model, PyniteAdapter())
        self._analysis_thread: QThread | None = None
        self._analysis_worker: AnalysisWorker | None = None
        self._verification_thread: VerificationWorker | None = None
        self._verification_timer = QTimer(self)
        self._verification_timer.setInterval(30)
        self._verification_timer.timeout.connect(self._collect_verification_result)
        self._close_after_verification = False
        self._verification_scope_names: tuple[str, ...] | None = None
        self._verification_revision: int | None = None
        self._verification_group_revision: int | None = None
        self._verification_properties_revision: int | None = None
        self._verification_restraint_angle_degrees: float | None = None
        self._verification_result_ids: tuple[int, ...] | None = None
        self._verification_memorial_mode = False
        self._verification_calculator_mode = False
        self._report_preview_key = None
        self._report_preview_pending_key = None
        self._report_preview_temporary_directory = None
        self._report_preview_thread: QThread | None = None
        self._report_preview_worker: StructureReportPreviewWorker | None = None
        self._memorial_cover_settings: dict = {}
        self._project_load_thread: QThread | None = None
        self._project_load_worker: ProjectLoadWorker | None = None
        self._project_loading_path: Path | None = None
        self._project_loading_importing = False
        self._project_loading_report: dict | None = None
        self._project_scene_steps = None
        self._project_scene_revision: int | None = None
        self._project_scene_timer = QTimer(self)
        self._project_scene_timer.setInterval(1)
        self._project_scene_timer.timeout.connect(self._advance_project_scene)
        self._project_loading_action_states: list[tuple[QAction, bool]] = []
        self._analysis_revision: int | None = None
        self._analysis_outdated = False
        self.command_session = CommandSession(self.model_service)
        self.section_geometry: dict[str, dict[str, float]] = {}
        self.section_profiles: dict[str, str] = {}
        self.current_path: Path | None = None
        self._import_save_path: Path | None = None
        self._saved_revision = self.model.revision
        self._saved_view_revision = self.model.view_revision
        self._command_mode: str | None = None
        self._stair_geometry_capture_dialog = None
        self._stair_geometry_capture_node: str | None = None
        self._stair_geometry_capture_points: list[tuple[float, float, float]] = []
        self._detailing_project_mode = False
        self._detail_plane_return_to_project = False
        self._detailing_views_dialog_open = False
        self._detailing_views_dialog: DetailingViewsDialog | None = None
        self._reference_axis_placement_direction: str | None = None
        self._last_command_callback = None
        self._member_placement_start: tuple[float, float, float] | None = None
        self._member_placement_start_snap_member_name: str | None = None
        self._member_placement_start_snap_target: tuple[str, str] | None = None
        self._endpoint_alignment_source: tuple[str, str] | None = None
        self._detail_subtraction_target: tuple[str, str] | None = None
        self._detail_end_cut_target: str | None = None
        self._detail_end_cut_reference_faces: list[tuple] = []
        self._face_alignment_source: tuple[str, str] | None = None
        self._face_alignment_source_hit = None
        self._connect_member_ends_first_bar: str | None = None
        self._join_member_first: str | None = None
        self._copy_properties_reference: str | None = None
        self._copy_elements_selection: list[tuple[str, str]] = []
        self._copy_elements_reference: tuple[float, float, float] | None = None
        self._move_elements_selection: list[tuple[str, str]] = []
        self._move_elements_reference: tuple[float, float, float] | None = None
        self._pending_action_launch: tuple[str, str, dict[str, tuple[float, ...]]] | None = None
        self._member_direction_normalization_enabled = True
        self._program_settings = QSettings("OpenStructuralAnalysis", "OpenStructuralAnalysis")
        self._command_history_enabled = self._program_settings.value(
            "commands/historyEnabled", True, type=bool,
        )
        self._face_intersection_edges_enabled = self._program_settings.value(
            "video/showFaceIntersectionEdges", False, type=bool,
        )
        plate_closure = str(self._program_settings.value("plates/closure", "perguntar"))
        self._plate_closure_mode = plate_closure if plate_closure in {"perguntar", "automatico"} else "perguntar"
        plate_result_mode = str(self._program_settings.value(
            "plates/resultDisplayMode", DEFAULT_PLATE_RESULT_DISPLAY_MODE,
        ))
        self._plate_result_display_mode = (
            plate_result_mode if is_plate_result_display_mode(plate_result_mode)
            else DEFAULT_PLATE_RESULT_DISPLAY_MODE
        )
        self._solid_face_angle_limit_degrees = self._read_solid_face_angle_limit()
        self._minimum_bar_restraint_angle_degrees = self._read_minimum_bar_restraint_angle()
        self.model.minimum_bar_restraint_angle_degrees = self._minimum_bar_restraint_angle_degrees
        split_mode = self._program_settings.value(
            "members/intermediateSnapSplit",
            self._program_settings.value("members/perpendicularSplit", "nao"),
        )
        split_mode = str(split_mode)
        self._member_intermediate_snap_split_mode = (
            split_mode if split_mode in {"sim", "perguntar", "nao"} else "nao"
        )
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("Open Structural Analysis")
        self.resize(1280, 760)
        self.setMinimumSize(1280, 760)
        self.window_frame = WindowFrame(self)
        shell = QWidget(self)
        shell.setObjectName("appFrame")
        shell_layout = QVBoxLayout(shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)
        self.title_bar = TitleBar(self)
        self.scene = StructureScene(shell)
        self.scene.set_face_intersection_edges_enabled(self._face_intersection_edges_enabled)
        self.scene.set_plate_result_display_mode(self._plate_result_display_mode)
        self.home = HomePage(shell)
        self.view_stack = QStackedWidget(shell)
        self.view_stack.addWidget(self.home)
        self.view_stack.addWidget(self.scene)
        self.project_sheet_workspace = ProjectSheetWorkspace(shell)
        self.project_sheet_workspace.export_button.clicked.connect(self.export_project_pdf)
        self.project_sheet_workspace.preliminary_button.clicked.connect(
            lambda: self.export_project_pdf(preliminary=True)
        )
        self.project_sheet_workspace.steel_profile_rows_provider = self._steel_profile_table_rows
        self.project_sheet_workspace.steel_plate_rows_provider = self._steel_plate_table_rows
        self.project_sheet_workspace.accessory_rows_provider = self._accessory_table_rows
        self.view_stack.addWidget(self.project_sheet_workspace)
        self.structure_report_preview = StructureReportPreview(shell)
        self.structure_report_preview.export_requested.connect(self.export_structure_report_preview_pdf)
        self.structure_report_preview.document_ready.connect(self._structure_report_preview_document_ready)
        self.structure_report_preview.document_failed.connect(self._structure_report_preview_failed)
        self.view_stack.addWidget(self.structure_report_preview)
        self.verification_calculator = VerificationCalculator(self.model, shell)
        self.verification_calculator.verify_model_requested.connect(self.verify_model)
        self.verification_calculator.verify_profile_requested.connect(self._verify_calculator_profile)
        self.view_stack.addWidget(self.verification_calculator)
        self.verification_model_info = QWidget(self.view_stack)
        self.verification_model_info.setObjectName("modelInfoOverlay")
        self.verification_model_info.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        info_layout = QVBoxLayout(self.verification_model_info)
        info_layout.setContentsMargins(0, 0, 0, 0)
        info_layout.setSpacing(0)
        caption = QLabel("Modelo", self.verification_model_info)
        caption.setObjectName("propertySection")
        info_layout.addWidget(caption)
        self.verification_model_name = QLabel(self.scene.model_name, self.verification_model_info)
        self.verification_model_name.setObjectName("modelNameOverlay")
        info_layout.addWidget(self.verification_model_name)
        self.verification_model_info.hide()
        self.view_stack.currentChanged.connect(self._update_verification_model_info)
        self.view_stack.currentChanged.connect(self._refresh_deferred_calculator_scene)
        shell_layout.addWidget(self.title_bar)
        shell_layout.addWidget(self.view_stack, 1)
        self.window_frame.body.addWidget(shell)
        self.setCentralWidget(self.window_frame)
        self._create_project_loading_overlay()
        self._create_memorial_loading_overlay()
        self._create_sheet_views_updating_dialog()
        self.project_sheet_line_panel = ProjectSheetLinePanel(self, self.project_sheet_workspace)
        self.project_sheet_workspace.sheet_line_selection_changed.connect(
            lambda _selection: QTimer.singleShot(0, self._project_sheet_line_selected)
        )
        self.project_sheet_dimension_panel = ProjectSheetDimensionPanel(self, self.project_sheet_workspace)
        self.project_sheet_workspace.dimension_selection_changed.connect(
            lambda _selection: QTimer.singleShot(0, self._project_sheet_dimension_selected)
        )
        self.project_sheet_view_panel = ProjectSheetViewPanel(self)
        self.project_sheet_detail_group_panel = ProjectSheetDetailGroupPanel(self)
        self.project_sheet_identification_panel = ProjectSheetIdentificationPanel(self)
        self.project_sheet_detail_identifier_panel = ProjectSheetDetailIdentifierPanel(self)
        self.project_sheet_section_panel = ProjectSheetSectionPanel(self)
        self.project_sheet_elevation_identifier_panel = ProjectSheetElevationIdentifierPanel(self)
        self.project_weld_tool = WeldTool(self, self.project_sheet_workspace)
        self.project_sheet_workspace.weld_tool = self.project_weld_tool
        self.project_sheet_workspace.selection_changed.connect(
            self._project_sheet_view_selected
        )
        self.project_sheet_workspace.identification_selection_changed.connect(
            self._project_sheet_identification_selected
        )
        self.project_sheet_workspace.detail_identifier_selection_changed.connect(
            self._project_sheet_detail_identifier_selected
        )
        self.project_sheet_workspace.section_selection_changed.connect(
            self._project_sheet_section_selected
        )
        self.project_sheet_workspace.elevation_identifier_selection_changed.connect(
            self._project_sheet_elevation_identifier_selected
        )
        self.project_sheet_workspace.text_editor_requested.connect(
            self._project_sheet_text_editor_requested
        )
        self.project_sheet_workspace.table_editor_requested.connect(
            self._project_sheet_table_editor_requested
        )
        self.project_sheet_workspace.annotation_finished.connect(
            self._project_sheet_annotation_finished
        )
        self.project_sheet_workspace.layout_changed.connect(self._store_detailing_state)
        self.project_sheet_workspace.remove_view_requested.connect(
            lambda index: self.project_sheets_palette.remove_view_from_active_sheet(index)
        )
        self.project_sheet_workspace.element_identification_requested.connect(
            self._add_project_view_identification
        )
        self.project_sheet_workspace.identification_finished.connect(
            self._finish_project_view_identification
        )
        self.project_sheet_workspace.member_break_finished.connect(self._finish_project_member_break)
        self.project_sheet_workspace.member_break_step_changed.connect(self._project_member_break_step_changed)
        self.project_sheet_workspace.dimension_finished.connect(
            self._finish_project_view_dimension
        )
        self.project_sheet_workspace.dimension_step_changed.connect(
            self._project_view_dimension_step_changed
        )
        self.project_sheet_workspace.detail_identifier_finished.connect(
            self._finish_project_detail_identifier
        )
        self.project_sheet_workspace.detail_identifier_step_changed.connect(
            self._project_detail_identifier_step_changed
        )
        self.project_sheet_workspace.section_finished.connect(self._finish_project_section)
        self.project_sheet_workspace.section_step_changed.connect(self._project_section_step_changed)
        self.project_sheet_workspace.elevation_identifier_finished.connect(
            self._finish_project_elevation_identifier
        )
        self.project_sheet_workspace.elevation_identifier_step_changed.connect(
            self._project_elevation_identifier_step_changed
        )
        self.project_sheet_workspace.element_visibility_finished.connect(
            self._finish_project_sheet_visibility
        )
        self.project_sheet_workspace.element_visibility_view_activated.connect(
            self._project_sheet_visibility_view_activated
        )
        self.project_sheet_workspace.element_visibility_changed.connect(
            self._project_sheet_element_visibility_changed
        )
        self.project_sheet_view_panel.scale_edited.connect(
            self._project_sheet_view_scale_edited
        )
        self.project_sheet_view_panel.identity_edited.connect(
            self._project_sheet_view_identity_edited
        )
        self.project_sheet_view_panel.settings_applied.connect(
            self.apply_selected_project_sheet_view_settings
        )
        self.project_sheet_view_panel.axes_visibility_edited.connect(
            self._project_sheet_view_axes_visibility_edited
        )
        self.project_sheet_detail_group_panel.identity_edited.connect(
            self._project_sheet_detail_group_identity_edited
        )
        self.project_sheet_detail_group_panel.add_views_requested.connect(
            self.open_component_detail_group_views
        )
        self.project_sheet_identification_panel.property_toggled.connect(
            self._project_sheet_identification_property_toggled
        )
        self.project_sheet_detail_identifier_panel.identity_edited.connect(
            self._project_sheet_detail_identifier_identity_edited
        )
        self.project_sheet_section_panel.identity_edited.connect(
            self._project_sheet_section_identity_edited
        )
        self.project_sheet_elevation_identifier_panel.identity_edited.connect(
            self._project_sheet_elevation_identifier_identity_edited
        )
        self.selected: tuple[str, str] | None = None
        self.selected_elements: list[tuple[str, str]] = []
        self._plate_selection = []
        self._plate_segments = []
        self._plate_manual_segments = []
        self._plate_manual_start = None
        self._plate_point_vertices = []
        self._plate_saved_endpoint_snap = None
        self._plate_split_saved_snap_types = None
        self._plate_split_source = None
        self._plate_split_points = []
        self.scene.element_clicked.connect(self.select_element)
        self.scene.analysis_point_clicked.connect(self._show_analysis_point_result)
        self.scene.solid_face_clicked.connect(self._align_member_endpoint_to_face)
        self.scene.alignment_face_clicked.connect(self._align_element_face_to_reference)
        self.scene.detail_end_cut_face_clicked.connect(self._apply_detail_end_cut_face)
        self.scene.empty_clicked.connect(self._empty_scene_clicked)
        self.scene.selection_changed.connect(self._selection_changed)
        self.scene.enter_pressed.connect(self._confirm_copy_elements)
        self.scene.enter_pressed.connect(self._confirm_scene_view_selection)
        self.scene.enter_pressed.connect(self._confirm_command_selection)
        self.scene.placement_point_clicked.connect(self._handle_member_placement_point)
        self.scene.member_midpoint_pending.connect(self._member_midpoint_pending)
        self.scene.placement_point_clicked.connect(self._handle_node_placement_point)
        self.scene.placement_point_clicked.connect(self._handle_reference_axis_placement_point)
        self.scene.placement_point_clicked.connect(self._handle_rigid_bar_placement_point)
        self.scene.placement_point_clicked.connect(self._handle_copy_placement_point)
        self.scene.placement_point_clicked.connect(self._handle_measurement_point)
        self.scene.placement_point_clicked.connect(self._handle_detail_plane_placement_point)
        self._make_shortcuts()
        self.palette = FloatingPalette(self)
        self.palette.reposition()
        self.top_icon_palette = TopIconPalette(self)
        self.top_icon_palette.reposition()
        self.verification_top_palette = VerificationTopPalette(self)
        self.verification_top_palette.reposition()
        self.calculator_top_palette = CalculatorTopPalette(self)
        self.calculator_top_palette.reposition()
        self.verification_mode_palette = VerificationModePalette(self)
        self.verification_mode_palette.reposition()
        self.memorial_top_palette = MemorialTopPalette(self)
        self.memorial_top_palette.reposition()
        self.member_property_copy_panel = MemberPropertyCopyPanel(self)
        self.selected_action_name: str | None = None
        self.action_top_palette = ActionTopPalette(self)
        self.refresh_action_palette()
        self.action_top_palette.set_actions_visible(False)
        self.action_top_palette.reposition()
        self.selected_analysis_combination: str | None = None
        self.selected_analysis_diagram = "Normal"
        self.analysis_top_palette = AnalysisTopPalette(self)
        self.refresh_analysis_palette()
        self.analysis_top_palette.set_analysis_visible(False)
        self.analysis_top_palette.reposition()
        self.detailing_top_palette = DetailingTopPalette(self)
        self.detailing_top_palette.reposition()
        self.detailing_mode_palette = DetailingModePalette(self)
        self.detailing_mode_palette.reposition()
        self.project_sheets_palette = ProjectSheetsPalette(self)
        self.project_sheet_workspace.remove_component_detail_group_requested.connect(
            self.project_sheets_palette.remove_component_detail_group_from_active_sheet
        )
        self.project_sheets_palette.reposition()
        self.navigation_button = QToolButton(self)
        self.navigation_button.setObjectName("navigationButton")
        self.navigation_button.setFixedSize(34, 34)
        self._navigation_plane_icons = ("axis-plane-xy.svg", "axis-plane-xz.svg", "axis-plane-yz.svg")
        self._navigation_plane_modes = ("XY", "XZ", "YZ")
        self._navigation_plane_index = 0
        self.navigation_button.setStyleSheet(
            "QToolButton { border: 1px solid #d0d7de; border-radius: 7px; padding: 0; "
            "background: #f6f8fa; color: #57606a; }"
            "QToolButton:hover { background: #eaeef2; color: #24292f; }"
            "QToolButton:pressed { background: #d0d7de; }"
        )
        self.navigation_button.setIconSize(QSize(21, 21))
        self._navigation_tooltip = PaletteTooltip(self)
        self.navigation_button.setToolTip("Enquadrar modelo")
        self.navigation_button.setProperty("paletteTooltip", "Enquadrar modelo")
        self.navigation_button.setAccessibleName("Enquadrar modelo")
        self.navigation_button.installEventFilter(self)
        self.navigation_button.clicked.connect(self.scene.reset_camera)
        self.navigation_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "maximize.svg"))
        )
        self.sloped_plane_button = SlopedPlaneButton(
            self, horizontal_chamfer=12.0, icon_offset_x=-3, icon_offset_y=2,
        )
        self.sloped_plane_button.setObjectName("slopedPlaneButton")
        self.sloped_plane_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "corner-left-up.svg"))
        )
        self.sloped_plane_button.setIconSize(QSize(18, 18))
        self.sloped_plane_button.setToolTip("Rotacionar +90°")
        self.sloped_plane_button.setProperty("paletteTooltip", "Rotacionar +90°")
        self.sloped_plane_button.setAccessibleName("Rotacionar +90°")
        self.sloped_plane_button.installEventFilter(self)
        self.sloped_plane_button.clicked.connect(self.scene.rotate_camera_clockwise)
        self.sloped_plane_right_button = SlopedPlaneButton(
            self, vertical_chamfer=12.0, icon_offset_x=-2, icon_offset_y=3,
        )
        self.sloped_plane_right_button.setObjectName("slopedPlaneRightButton")
        self.sloped_plane_right_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "corner-down-right.svg"))
        )
        self.sloped_plane_right_button.setIconSize(QSize(18, 18))
        self.sloped_plane_right_button.setToolTip("Rotacionar -90°")
        self.sloped_plane_right_button.setProperty("paletteTooltip", "Rotacionar -90°")
        self.sloped_plane_right_button.setAccessibleName("Rotacionar -90°")
        self.sloped_plane_right_button.installEventFilter(self)
        self.sloped_plane_right_button.clicked.connect(self.scene.rotate_camera_counterclockwise)
        self.previous_plane_button = LeftArrowButton(self)
        self.previous_plane_button.setObjectName("previousPlaneButton")
        self.previous_plane_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "chevron-left.svg"))
        )
        self.previous_plane_button.setIconSize(QSize(20, 20))
        self.previous_plane_button.setToolTip("Plano anterior")
        self.previous_plane_button.setProperty("paletteTooltip", "Plano anterior")
        self.previous_plane_button.setAccessibleName("Plano anterior")
        self.previous_plane_button.installEventFilter(self)
        self.previous_plane_button.clicked.connect(self.scene.previous_reference_plane)
        self.plane_change_button = QToolButton(self)
        self.plane_change_button.setObjectName("planeChangeButton")
        self.plane_change_button.setFixedSize(34, 34)
        self.plane_change_button.setStyleSheet(
            "QToolButton { border: 1px solid #d0d7de; border-radius: 7px; padding: 0; "
            "background: #f6f8fa; color: #57606a; }"
            "QToolButton:hover { background: #eaeef2; color: #24292f; }"
            "QToolButton:pressed { background: #d0d7de; }"
        )
        self.plane_change_button.setIconSize(QSize(21, 21))
        self.plane_change_button.setToolTip("Alterar plano")
        self.plane_change_button.setProperty("paletteTooltip", "Alterar plano")
        self.plane_change_button.setAccessibleName("Alterar plano")
        self.plane_change_button.installEventFilter(self)
        self.plane_change_button.clicked.connect(self._cycle_navigation_plane)
        self._update_navigation_button_icon()
        self.next_plane_button = RightArrowButton(self)
        self.next_plane_button.setObjectName("nextPlaneButton")
        self.next_plane_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "chevron-right.svg"))
        )
        self.next_plane_button.setIconSize(QSize(20, 20))
        self.next_plane_button.setToolTip("Próximo plano")
        self.next_plane_button.setProperty("paletteTooltip", "Próximo plano")
        self.next_plane_button.setAccessibleName("Próximo plano")
        self.next_plane_button.installEventFilter(self)
        self.next_plane_button.clicked.connect(self.scene.next_reference_plane)
        self._reposition_navigation_button()
        self.properties = PropertyPanel(self)
        self.plate_section_panel = PlateSectionPanel(self)
        self.subtractions_panel = SubtractionsPanel(self)
        self._detail_subtraction_visible_refs: set[tuple[str, str, str, str]] = set()
        self.displacement_panel = DisplacementPanel(self)
        self.calculation_properties_panel = CalculationPropertiesPanel(self)
        self.node_components_dialog = None
        self.processing_panel = ProcessingPanel(self)
        self.verification_panel = VerificationPanel(self)
        self.axes_panel = AxesPanel(self)
        self.axes_panel.axis_selection_changed.connect(self.scene.set_selected_reference_axis)
        self.reference_panel = ReferencePanel(self)
        self.axes_panel.visibility_changed.connect(self.top_icon_palette.configure_axes_button.setChecked)
        self.reference_panel.visibility_changed.connect(self.top_icon_palette.configure_reference_button.setChecked)
        reference_axes_button = self.top_icon_palette._visibility_buttons["reference-axes"]
        with QSignalBlocker(self.axes_panel.visibility_checkbox):
            self.axes_panel.visibility_checkbox.setChecked(reference_axes_button.isChecked())
        self.axes_panel.visibility_checkbox.toggled.connect(reference_axes_button.setChecked)
        reference_axes_button.toggled.connect(self.axes_panel.visibility_checkbox.setChecked)
        self.split_member_dialog = SplitMemberDialog(self)
        self.section_panels = {
            "W Laminado": WLaminadoSectionPanel(self),
            "HP Laminado": HPLaminadoSectionPanel(self),
            "I Laminado": ILaminadoSectionPanel(self),
            "U Laminado": ULaminadoSectionPanel(self),
            "L Laminado": LLaminadoSectionPanel(self),
            "T Laminado": TLaminadoSectionPanel(self),
        }
        self.section_panels.update({
            family: ParametricSectionPanel(self, family)
            for family in SECTION_PARAMETRIC_SPECS
        })
        self.section_panel = self.section_panels["W Laminado"]
        self.member_placement_editor = MemberPlacementEditor(self)
        self.plate_placement_editor = PlatePlacementEditor(self)
        self.plate_placement_editor.placement_mode_switch.kind_changed.connect(
            self._plate_placement_mode_changed
        )
        self.history = CommandHistory(self)
        self.command_bar = CommandBar(self)
        self.scene.plotter.installEventFilter(self)
        self.command_bar.input.installEventFilter(self)
        self.command_bar.reposition()
        self.history.reposition()
        self.refresh_scene()
        self.mcp_model_changed.connect(self._refresh_after_mcp_change)
        self.mcp_view_changed.connect(self._apply_mcp_view_change)
        self.mcp_scene_views_changed.connect(self._refresh_after_mcp_scene_views_change)
        self.mcp_active_action_changed.connect(self._select_active_action)
        self.mcp_analysis_view_changed.connect(self._apply_mcp_analysis_view)
        self.mcp_analysis_diagrams_changed.connect(self._apply_mcp_analysis_diagrams_visible)
        self.mcp_session_changed.connect(self._apply_mcp_session_change)
        self._mcp_dispatcher = McpQtDispatcher(self)
        self._mcp_dispatcher.suspend()
        self._mcp_dispatcher.busy_changed.connect(self.command_bar.set_mcp_busy)
        self._mcp_application = McpApplication(
            self.model,
            self.model_service,
            analysis_engine=self.analysis_service.engine,
            on_model_changed=self.mcp_model_changed.emit,
            on_view_changed=self.mcp_view_changed.emit,
            on_scene_views_changed=self.mcp_scene_views_changed.emit,
            get_view_state=self.scene.view_state,
            on_active_action_changed=self.mcp_active_action_changed.emit,
            get_active_action=lambda: self.selected_action_name,
            on_analysis_view_changed=self.mcp_analysis_view_changed.emit,
            get_analysis_view_state=self.scene.analysis_view_state,
            on_analysis_diagrams_changed=self.mcp_analysis_diagrams_changed.emit,
            on_analysis_display_changed=self._apply_mcp_analysis_display,
            on_session_changed=self.mcp_session_changed.emit,
            get_detailing_data=self._detailing_state_snapshot,
            on_detailing_changed=self._apply_mcp_detailing_change,
            on_project_saved=self._apply_mcp_project_saved,
            can_reverse_member=lambda: not self.member_direction_normalization_enabled,
            get_session=lambda: self.palette.active_group,
            model_lock=self._model_access_lock,
            execute_on_model_thread=self._mcp_dispatcher.call,
            on_operation_started=self._mcp_dispatcher.begin_operation,
            on_operation_finished=self._mcp_dispatcher.end_operation,
        )
        self._mcp_server = LocalMcpServer(self._mcp_application)
        self._mcp_integration = LocalMcpIntegration()
        self._claude_integration = ClaudeCodeIntegration()
        self._claude_plugin_registered: bool | None = None
        self._mcp_enabled = False
        self.home.new_project_requested.connect(self.new_model)
        self.home.open_project_requested.connect(self.open_model)
        self.home.import_project_requested.connect(self.import_model)
        self.home.recent_project_requested.connect(self._open_recent_project)
        self.home.manual_requested.connect(self.open_manual)
        self.show_home()

    def process_analysis(self, checked: bool = False) -> None:
        """Run PyNite in the background after the progress card is painted."""
        if self._analysis_thread is not None and self._analysis_thread.isRunning():
            return
        try:
            require_no_pending_plates(self.model.import_metadata)
        except ValueError as error:
            self.show_error(str(error))
            return
        if self.model.import_metadata.get("requires_review"):
            dialog = ImportReportDialog(self.model.import_metadata, self, review=True)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            self.project_service.confirm_import_review()
        orphaned_actions = self.model.remove_orphaned_actions()
        if orphaned_actions:
            self.history.append(
                "> <b>Analisar estrutura</b> "
                f"<span style='color:#57606a'>({len(orphaned_actions)} ação(ões) órfã(s) removida(s))</span>"
            )
            self.refresh_action_palette()
            self.refresh_scene()
        self.action_service.ensure_default_combinations()
        self.refresh_analysis_palette()
        self.processing_panel.start()
        self._analysis_revision = self.model.revision
        snapshot = copy.deepcopy(self.model)
        thread = QThread(self)
        worker = AnalysisWorker(snapshot, AnalysisRequest())
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._update_processing_stage)
        worker.finished.connect(self._analysis_finished)
        worker.failed.connect(self._analysis_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(self._analysis_thread_finished)
        self._analysis_thread = thread
        self._analysis_worker = worker
        thread.start()

    def verify_model(self) -> None:
        """Run member checks only when current analysis results are available."""
        if self._verification_is_running():
            return
        if self._has_calculation_property_overrides() and self._confirm_reset_calculation_properties():
            self._reset_calculation_property_overrides()
            self.refresh_scene()
            self.refresh_selected_property_panel(self.palette.active_group)
            if self.calculation_properties_panel.isVisible():
                self.calculation_properties_panel.configure_for(
                    tuple(self.properties._selected_names("bar")),
                )
        self._start_verification()

    def open_structure_report(self) -> None:
        """Abre o laudo técnico da estrutura (LaTeX/PDF) com os resultados atuais."""
        from .structure_report_dialog import StructureReportDialog

        if not self.model.bars and not getattr(self.model, "plates", {}):
            self.history.append("Laudo estrutural: o modelo não possui elementos.")
            return
        dialog = StructureReportDialog(self.model, self.current_path, self)
        dialog.exec()
        if dialog.exported_path is not None:
            self.history.append(f"Laudo estrutural exportado: {escape(str(dialog.exported_path))}")

    def verify_selected_bar(self) -> None:
        """Verify only the selected bar or verification group with current overrides."""
        names = tuple(dict.fromkeys(self.properties._selected_names("bar")))
        if not names or self._verification_is_running():
            return
        self._start_verification(names)

    def _verification_is_running(self) -> bool:
        # A new run must also wait for the previous thread's queued cleanup.
        return self._verification_thread is not None

    def _has_calculation_property_overrides(self) -> bool:
        return any(
            member.calculation_property_overrides
            for member in self.model.bars.values()
        )

    def _confirm_reset_calculation_properties(self) -> bool:
        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Question)
        dialog.setWindowTitle("Propriedades de cálculo alteradas")
        dialog.setText(
            "Há barras com propriedades de cálculo alteradas manualmente. "
            "Deseja restaurar os valores padrão antes de verificar o modelo?"
        )
        restore_button = dialog.addButton("Sim", QMessageBox.ButtonRole.YesRole)
        keep_button = dialog.addButton("Não", QMessageBox.ButtonRole.NoRole)
        dialog.setDefaultButton(keep_button)
        dialog.exec()
        return dialog.clickedButton() is restore_button

    def _reset_calculation_property_overrides(self) -> None:
        for name, member in tuple(self.model.bars.items()):
            for property_name, _value in member.calculation_property_overrides:
                self.model.update_bar_calculation_property(name, property_name, None)

    def _verify_calculator_profile(self, member_names: tuple[str, ...], method: str = "MRD") -> None:
        self._start_verification(member_names, show_panel=False, formed_method=method)

    def _start_verification(
        self, member_names: tuple[str, ...] | None = None, *, show_panel: bool = True, formed_method: str = "MRD",
    ) -> None:
        """Run checks using a private snapshot of the current model."""
        if self._verification_is_running():
            return
        results_are_current = bool(self.model.analysis_results) and (
            (self._verification_calculator_mode and getattr(self.model, "_analysis_results_outdated", False))
            or all(result.model_revision == self.model.revision for result in self.model.analysis_results)
        )
        if not results_are_current:
            return
        if show_panel:
            self.verification_panel.start()
        else:
            self.verification_panel.hide()
        self._verification_revision = self.model.revision
        self._verification_group_revision = self.model.verification_group_revision
        self._verification_properties_revision = self.model.calculation_properties_revision
        self._verification_restraint_angle_degrees = self._minimum_bar_restraint_angle_degrees
        self._verification_result_ids = tuple(id(result) for result in self.model.analysis_results)
        restraint_cache = self.model._restraint_lengths_cache
        self.model._restraint_lengths_cache = None
        try:
            snapshot = copy.deepcopy(self.model)
        except Exception as error:  # noqa: BLE001
            _LOGGER.exception("Falha ao preparar o modelo para a verificação.")
            self._verification_scope_names = None
            self._verification_revision = None
            self._verification_group_revision = None
            self._verification_properties_revision = None
            self._verification_restraint_angle_degrees = None
            self._verification_result_ids = None
            self._verification_failed(str(error) or "não foi possível preparar o modelo para verificação")
            return
        finally:
            self.model._restraint_lengths_cache = restraint_cache
        worker = VerificationWorker(snapshot, member_names, formed_method=formed_method)
        self._verification_scope_names = member_names
        self._verification_thread = worker
        try:
            worker.start()
        except RuntimeError as error:
            _LOGGER.exception("Falha ao iniciar a verificação do modelo.")
            self._verification_failed(str(error))
            self._verification_thread_finished()
            return
        self._verification_timer.start()

    @Slot()
    def _collect_verification_result(self) -> None:
        worker = self._verification_thread
        if worker is None or worker.is_alive():
            return
        self._verification_timer.stop()
        worker.join()
        try:
            if worker.payload is not None:
                self._verification_finished(worker.payload)
            else:
                self._verification_failed(worker.error or "O cálculo encerrou sem resultados.")
        finally:
            self._verification_thread_finished()

    @Slot(object)
    def _verification_finished(self, payload: object) -> None:
        member_names = self._verification_scope_names
        current_result_ids = tuple(id(result) for result in self.model.analysis_results)
        if (self._verification_revision != self.model.revision
                or self._verification_group_revision != self.model.verification_group_revision
                or self._verification_properties_revision != self.model.calculation_properties_revision
                or self._verification_restraint_angle_degrees != self._minimum_bar_restraint_angle_degrees
                or self._verification_result_ids != current_result_ids):
            self._verification_failed(
                "O modelo foi alterado durante a verificação. Execute as verificações novamente."
            )
            return
        if member_names is None:
            self.model.verification_results = payload["results"]
        else:
            self.model.verification_results.update(payload["results"])
        self.model.view_revision += 1
        # The result affects the colors and calculator, while the structure
        # itself is unchanged. Avoid a second OpenGL render at completion.
        if not self._close_after_verification:
            try:
                self.scene.refresh_utilization_thermometer()
                self.refresh_selected_property_panel(self.palette.active_group)
                if self.verification_calculator.isVisible():
                    self.verification_calculator.refresh()
            except Exception:
                _LOGGER.exception("Falha ao atualizar a interface após a verificação do modelo.")
                self._verification_failed("Os resultados foram calculados, mas a interface não foi atualizada.")
                return
        self.verification_panel.succeed(payload["summary"])
        action = "Verificar barra" if member_names is not None else "Verificar modelo"
        self.history.append(
            f"> <b>{action}</b> "
            f"<span style='color:#57606a'>({payload['summary']['with_routine']} elemento(s) verificado(s))</span>"
        )

    @Slot(str)
    def _verification_failed(self, message: str) -> None:
        self.verification_panel.fail(message)
        if self.verification_calculator.isVisible() and not self.verification_panel.isVisible():
            self.verification_panel.show()
            self.verification_panel.reposition()
            self.history.append(f"> <b>Verificar perfil</b> {escape(message)}")

    @Slot()
    def _verification_thread_finished(self) -> None:
        self._verification_thread = None
        self._verification_scope_names = None
        self._verification_revision = None
        self._verification_group_revision = None
        self._verification_properties_revision = None
        self._verification_restraint_angle_degrees = None
        self._verification_result_ids = None
        if self._close_after_verification:
            self._close_after_verification = False
            QTimer.singleShot(0, self.close)

    def _analysis_finished(self, results: object) -> None:
        if self._analysis_revision != self.model.revision:
            self.processing_panel.fail(
                "O modelo foi alterado durante a análise. Execute o processamento novamente."
            )
            return
        self.model.analysis_results = list(results)
        self.model.verification_results.clear()
        self._analysis_outdated = False
        self.model._analysis_results_outdated = False
        self.palette.set_analysis_stale(False)
        if self.verification_calculator.isVisible():
            self.verification_calculator.refresh()
        self.refresh_analysis_palette()
        self.refresh_selected_property_panel(self.palette.active_group)
        self.processing_panel.succeed()

    def begin_calculator_model_edit(self) -> None:
        self._calculator_edit_snapshot = (
            self.model.revision,
            self.model.calculation_properties_revision,
            bool(self.model.analysis_results),
        )
        self.model._preserve_analysis_on_touch = True

    def end_calculator_model_edit(self, member_names: tuple[str, ...] = ()) -> None:
        self.model._preserve_analysis_on_touch = False
        revision, properties_revision, had_analysis = getattr(
            self, "_calculator_edit_snapshot", (self.model.revision, self.model.calculation_properties_revision, False),
        )
        changed = (
            revision != self.model.revision
            or properties_revision != self.model.calculation_properties_revision
        )
        if changed:
            affected = set(member_names)
            for key in tuple(self.model.verification_results):
                if key.startswith("bar:") and key[4:] in affected:
                    del self.model.verification_results[key]
                elif key.startswith("group:") and affected.intersection(key[6:].split("|")):
                    del self.model.verification_results[key]
        if changed and had_analysis:
            self._analysis_outdated = True
            self.model._analysis_results_outdated = True
            self.palette.set_analysis_stale(True)

    def _analysis_failed(self, message: str) -> None:
        self.processing_panel.fail(message)

    def _analysis_thread_finished(self) -> None:
        thread = self._analysis_thread
        self._analysis_worker = None
        self._analysis_thread = None
        if thread is not None:
            thread.deleteLater()

    def _update_processing_stage(self, stage: str) -> None:
        self.processing_panel.set_stage(stage)
        QApplication.processEvents()

    def open_settings(self) -> None:
        dialog = SettingsDialog(self)
        dialog.move(self.geometry().center() - dialog.rect().center())
        dialog.exec()
        # The geometry inspector and placement editor keep material selectors
        # alive while the modal catalog editor is open. Rebuild them from the
        # updated project catalog when it closes so additions/removals are
        # immediately reflected in the bar material selector.
        if self.member_placement_editor.isVisible():
            self.member_placement_editor.show()
        selected = self.properties._selected
        if selected and selected[0] == "bar" and self.palette.active_group == "Geometria":
            if self.section_panel.isVisible():
                self.close_section_panel()
            self.properties.show_for(
                selected[0], selected[1], "Geometria", selection=self.properties._selection,
            )

    def open_program_settings(self) -> None:
        dialog = ProgramSettingsDialog(self)
        dialog.move(self.geometry().center() - dialog.rect().center())
        dialog.exec()
        self.set_plate_result_display_mode(dialog.selected_plate_result_display_mode)

    @property
    def command_history_enabled(self) -> bool:
        return self._command_history_enabled

    def set_command_history_enabled(self, enabled: bool) -> None:
        self._command_history_enabled = bool(enabled)
        self._program_settings.setValue("commands/historyEnabled", self._command_history_enabled)
        self._program_settings.sync()
        if not enabled:
            self.history._timer.stop()
            self.history._animation.stop()
            self.history.hide()
        elif self.command_bar.isVisible() and self.command_bar.input.hasFocus():
            self.history.show_history()

    def _update_verification_model_info(self, _index: int = 0) -> None:
        visible = self.view_stack.currentWidget() in (
            self.verification_calculator, self.structure_report_preview,
        )
        self.verification_model_name.setText(self.scene.model_name)
        self.verification_model_info.adjustSize()
        self.verification_model_info.move(20, 14)
        self.verification_model_info.setVisible(visible)
        if visible:
            self.verification_model_info.raise_()

    def set_verification_memorial_mode(self, active: bool) -> None:
        self.set_verification_mode("memorial" if active else "model")

    def open_verification_calculator(self, member_names) -> None:
        """Open the calculator at the requested member or verification group."""
        self.set_verification_mode("calculator")
        self.verification_calculator.select_member_or_group(member_names)

    def set_verification_mode(self, mode: str) -> None:
        """Keep the verification shell available around each workspace."""
        if mode not in {"model", "calculator", "memorial"}:
            raise ValueError(f"Modo de verificação inválido: {mode}")
        leaving_calculator = self._verification_calculator_mode and mode != "calculator"
        if (mode == "memorial" and not self._verification_memorial_mode
                and self.view_stack.currentWidget() is not self.home):
            stale = leaving_calculator and getattr(self.model, "_analysis_results_outdated", False)
            key = self._structure_report_preview_key(ignore_results=stale)
            generating = self._report_preview_thread is not None and self._report_preview_pending_key == key
            if not generating and self._cached_memorial_pdf(key) is None:
                dialog = MemorialGenerationDialog(self)
                dialog.move(self.geometry().center() - dialog.rect().center())
                choice = dialog.exec()
                dialog.deleteLater()
                if choice == QDialog.DialogCode.Rejected:
                    self.verification_mode_palette.set_mode("calculator" if leaving_calculator else "model")
                    return
                if choice == QDialog.DialogCode.Accepted:
                    # Keep the previous mode until settings close so saving cannot
                    # start a second preview. Cancel also continues with saved settings.
                    self.open_memorial_settings()
        if leaving_calculator:
            self._discard_calculator_stale_analysis()
        self._verification_memorial_mode = mode == "memorial"
        self._verification_calculator_mode = mode == "calculator"
        self.verification_mode_palette.set_mode(mode)
        if self.view_stack.currentWidget() is self.home:
            self.memorial_top_palette.set_memorial_visible(False)
            return
        verification_active = self.palette.active_group == "Memorial"
        self.memorial_top_palette.set_memorial_visible(verification_active and mode == "memorial")
        self.verification_top_palette.set_verification_visible(verification_active and mode == "model")
        self.calculator_top_palette.set_calculator_visible(verification_active and mode == "calculator")
        workspace = {
            "model": self.scene,
            "calculator": self.verification_calculator,
            "memorial": self.structure_report_preview,
        }[mode]
        self.view_stack.setCurrentWidget(workspace)
        for control in (
            self.navigation_button,
            self.sloped_plane_button,
            self.sloped_plane_right_button,
            self.previous_plane_button,
            self.plane_change_button,
            self.next_plane_button,
        ):
            control.setVisible(mode == "model")
        if mode != "model":
            self.properties.hide()
            self.close_calculation_properties_panel(self.properties._calculation_properties_button)
        elif verification_active:
            self._reposition_navigation_button()
            self.refresh_selected_property_panel("Memorial")
        if mode == "memorial":
            self._ensure_structure_report_preview()

    def _discard_calculator_stale_analysis(self) -> None:
        if not getattr(self.model, "_analysis_results_outdated", False):
            return
        self.model.analysis_results.clear()
        self.model.verification_results.clear()
        self.model._analysis_results_outdated = False
        self._analysis_outdated = False
        self.palette.set_analysis_stale(False)
        self.refresh_analysis_palette()

    def export_structure_report_preview_pdf(self) -> None:
        """Save the currently displayed general report PDF to a user-selected path."""
        temporary_directory = self._report_preview_temporary_directory
        if temporary_directory is None:
            return
        if self._structure_report_preview_key() != self._report_preview_key:
            self._ensure_structure_report_preview()
            return
        source = Path(temporary_directory.name) / "Memorial-geral.pdf"
        suggested_name = f"Memorial de Cálculo - {self.current_path.stem if self.current_path else 'estrutura'}.pdf"
        suggested_path = (
            str(self.current_path.with_name(suggested_name))
            if self.current_path else suggested_name
        )
        filename, _selected_filter = QFileDialog.getSaveFileName(
            self, "Exportar memorial geral", suggested_path, "Arquivo PDF (*.pdf)",
        )
        if not filename:
            return
        destination = Path(filename)
        if destination.suffix.lower() != ".pdf":
            destination = destination.with_suffix(".pdf")
        from osa.reports.structure_report import copy_annex_pdfs

        annex_pdf = source.with_name(f"{source.stem} - Anexos.pdf")
        annexes = {"Anexos": annex_pdf} if annex_pdf.is_file() else {}
        try:
            shutil.copyfile(source, destination)
            saved = copy_annex_pdfs(annexes, destination)
        except OSError as error:
            QMessageBox.warning(
                self, "Falha ao exportar memorial", f"Não foi possível concluir a exportação.\n\n{error}"
            )
            return
        self.history.append(f"Memorial geral exportado: {escape(str(destination))}")
        for path in saved.values():
            self.history.append(f"Anexo exportado: {escape(str(path))}")
        message = "Memorial exportado com sucesso"
        if saved:
            message = "Memorial e anexos exportados com sucesso"
        DetailingExportSuccessDialog(self, message).exec()

    def _structure_report_preview_key(self, *, ignore_results: bool = False) -> tuple:
        return (
            self.model.memorial_input_key(ignore_results=ignore_results),
            self._memorial_cover_settings.copy(),
            self.project_sheets_palette._project_settings.copy(),
        )

    _memorial_files = ("Memorial-geral.pdf", "Memorial-geral - Anexos.pdf")

    def _restore_memorial_preview(self) -> None:
        self.structure_report_preview.pdf_document.close()
        if self._report_preview_temporary_directory is not None:
            self._report_preview_temporary_directory.cleanup()
        self._report_preview_temporary_directory = None
        self._report_preview_key = None
        self._report_preview_pending_key = None
        if self.model.memorial_pdfs:
            # Loading rebases model revisions and normalizes the editor settings.
            self.model.detailing_data = self._detailing_state_snapshot()
            self.model.memorial_key = self.model.memorial_input_key()
            try:
                directory = TemporaryDirectory(prefix="opensa-general-report-")
                for name, content in zip(self._memorial_files, self.model.memorial_pdfs):
                    (Path(directory.name) / name).write_bytes(content)
            except OSError:
                logging.exception("Falha ao restaurar o memorial")
            else:
                self._report_preview_temporary_directory = directory
                self._report_preview_key = self._structure_report_preview_key()

    def _cached_memorial_pdf(self, key: tuple) -> Path | None:
        directory = self._report_preview_temporary_directory
        if key != self._report_preview_key or directory is None:
            return None
        pdf = Path(directory.name) / "Memorial-geral.pdf"
        return pdf if pdf.is_file() else None

    def _ensure_structure_report_preview(self) -> None:
        key = self._structure_report_preview_key()
        cached = self._cached_memorial_pdf(key)
        if cached is not None:
            self.structure_report_preview.load_pdf(str(cached))
            return
        if self._report_preview_thread is not None:
            return

        self._store_detailing_state()
        with self._model_access_lock:
            snapshot = copy.deepcopy(self.model)
        self._report_preview_pending_key = self._structure_report_preview_key()
        self.structure_report_preview.show_message("Preparando a visualização do memorial…")
        self._memorial_loading_title.setText("Preparando memorial geral…")
        self._memorial_loading_description.setText("Gerando a visualização inicial do laudo.")
        self._resize_memorial_loading_overlay()
        self._memorial_loading_overlay.show()
        self._memorial_loading_overlay.raise_()

        thread = QThread(self)
        worker = StructureReportPreviewWorker(
            snapshot,
            self.current_path.name if self.current_path else "",
            {
                **self._memorial_cover_settings,
                "work": self.project_sheets_palette._project_settings.get("work", ""),
                "client": self.project_sheets_palette._project_settings.get("client", ""),
                "author": self.project_sheets_palette._project_settings.get("responsible", ""),
                "crea": self.project_sheets_palette._project_settings.get("crea", ""),
                "crea_state": self.project_sheets_palette._project_settings.get("crea_state", "SP"),
                "address": self.project_sheets_palette._project_settings.get("address", ""),
                "actions_active_combination": self.selected_analysis_combination,
            },
        )
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._structure_report_preview_stage)
        worker.finished.connect(self._structure_report_preview_ready)
        worker.failed.connect(self._structure_report_preview_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(self._structure_report_preview_thread_finished)
        self._report_preview_thread = thread
        self._report_preview_worker = worker
        QTimer.singleShot(0, thread.start)

    @Slot(str)
    def _structure_report_preview_stage(self, message: str) -> None:
        self._memorial_loading_description.setText(message)
        self._resize_memorial_loading_overlay()

    @Slot(object, str)
    def _structure_report_preview_ready(self, temporary_directory, pdf_path: str) -> None:
        if self._report_preview_pending_key != self._structure_report_preview_key():
            temporary_directory.cleanup()
            self._memorial_loading_overlay.hide()
            return
        try:
            main, annex = (Path(temporary_directory.name) / name for name in self._memorial_files)
            files = (main.read_bytes(),)
            if annex.is_file():
                files += (annex.read_bytes(),)
        except OSError as error:
            temporary_directory.cleanup()
            self._structure_report_preview_failed(str(error))
            return
        self.structure_report_preview.pdf_document.close()
        if self._report_preview_temporary_directory is not None:
            self._report_preview_temporary_directory.cleanup()
        self._report_preview_temporary_directory = temporary_directory
        error = self.structure_report_preview.load_pdf(pdf_path)
        if error:
            self._memorial_loading_overlay.hide()
            self._report_preview_temporary_directory.cleanup()
            self._report_preview_temporary_directory = None
            self._report_preview_key = None
            return
        self._report_preview_key = self._report_preview_pending_key
        self.model.memorial_pdfs = files
        self.model.memorial_key = self.model.memorial_input_key()
        self.model.view_revision += 1

    @Slot()
    def _structure_report_preview_document_ready(self) -> None:
        self._memorial_loading_overlay.hide()

    @Slot(str)
    def _structure_report_preview_failed(self, message: str) -> None:
        self._memorial_loading_overlay.hide()
        if self._report_preview_pending_key != self._structure_report_preview_key():
            return
        self.structure_report_preview.show_message(
            "Não foi possível preparar o memorial geral.\n\n" + message
        )
        self._report_preview_key = None
        if self._report_preview_temporary_directory is not None:
            self.structure_report_preview.pdf_document.close()
            self._report_preview_temporary_directory.cleanup()
            self._report_preview_temporary_directory = None

    @Slot()
    def _structure_report_preview_thread_finished(self) -> None:
        thread = self._report_preview_thread
        self._report_preview_worker = None
        self._report_preview_thread = None
        if thread is not None:
            thread.deleteLater()
        if (
            self._report_preview_pending_key != self._structure_report_preview_key()
            and self.palette.active_group == "Memorial"
            and self._verification_memorial_mode
        ):
            QTimer.singleShot(0, self._ensure_structure_report_preview)

    def _resize_memorial_loading_overlay(self) -> None:
        overlay = self._memorial_loading_overlay
        layout = overlay.layout()
        margins = layout.contentsMargins()
        text_width = overlay.width() - margins.left() - margins.right()
        for label, minimum_lines in ((self._memorial_loading_title, 1), (self._memorial_loading_description, 2)):
            label.ensurePolished()
            label.setMinimumHeight(0)
            label.setMaximumHeight(16777215)
            height = max(label.heightForWidth(text_width), minimum_lines * label.fontMetrics().lineSpacing())
            label.setFixedHeight(height + 4)
        layout.invalidate()
        layout.activate()
        overlay.setFixedHeight(layout.sizeHint().height())
        overlay.move(self.geometry().center() - overlay.rect().center())

    def _create_memorial_loading_overlay(self) -> None:
        overlay = _ProjectLoadingDialog(self)
        overlay.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        overlay.setModal(True)
        overlay.setWindowTitle("Preparando memorial")
        overlay.setStyleSheet(
            "QDialog { background: #ffffff; border: 1px solid #d0d7de; border-radius: 0px; }"
        )
        overlay.setObjectName("memorialLoadingOverlay")
        layout = QVBoxLayout(overlay)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(14)
        title = QLabel("Preparando memorial geral…", overlay)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setWordWrap(True)
        title.setTextFormat(Qt.TextFormat.PlainText)
        title.setStyleSheet("font-size: 17px; font-weight: 600; color: #24292f; border: 0;")
        self._memorial_loading_title = title
        description = QLabel("Gerando a visualização inicial do laudo.", overlay)
        description.setAlignment(Qt.AlignmentFlag.AlignCenter)
        description.setStyleSheet("font-size: 13px; color: #57606a; border: 0;")
        description.setWordWrap(True)
        description.setTextFormat(Qt.TextFormat.PlainText)
        self._memorial_loading_description = description
        layout.addWidget(title)
        layout.addWidget(description)
        layout.addWidget(LoadingIndicator(overlay))
        overlay.setFixedWidth(400)
        overlay.hide()
        self._memorial_loading_overlay = overlay
        self._resize_memorial_loading_overlay()

    def set_detailing_project_mode(self, active: bool) -> None:
        """Switch between the detailing model and its blank project sheet view."""
        if not active and getattr(self, "_command_mode", None) in {
            "project_sheet_element_visibility_hide",
            "project_sheet_element_visibility_reveal",
            "project_sheet_element_visibility_reveal_all",
        }:
            self.project_sheet_workspace.set_element_visibility_mode(None)
            self._finish_project_sheet_visibility(canceled=True)
        if not active and getattr(self, "_command_mode", None) == "project_sheet_member_break":
            self._finish_project_member_break(canceled=True)
        self._detailing_project_mode = bool(active)
        if self._detailing_project_mode and hasattr(self, "project_sheets_palette"):
            self.refresh_project_sheet_views()
        if not self._detailing_project_mode and hasattr(self, "project_sheet_workspace"):
            self.project_sheet_workspace.select_view(None)
        if self.view_stack.currentWidget() is not self.home:
            self.view_stack.setCurrentWidget(
                self.project_sheet_workspace if self._detailing_project_mode else self.scene
            )
        model_navigation_controls = (
            self.navigation_button,
            self.sloped_plane_button,
            self.sloped_plane_right_button,
            self.previous_plane_button,
            self.plane_change_button,
            self.next_plane_button,
        )
        for control in model_navigation_controls:
            if self._detailing_project_mode:
                control.hide()
            elif self.view_stack.currentWidget() is not self.home:
                control.show()
        if not self._detailing_project_mode and self.view_stack.currentWidget() is not self.home:
            self._reposition_navigation_button()
        if not self._detailing_project_mode:
            self.project_sheet_dimension_panel.hide()
            self.project_sheet_line_panel.hide()
        self.project_sheet_workspace.set_model_name(self.scene.model_name)
        detailing_active = self.palette.active_group == "Detalhamento"
        self.detailing_top_palette.set_detailing_visible(
            detailing_active and not self._detailing_project_mode
        )
        if hasattr(self, "project_sheets_palette"):
            self.project_sheets_palette.set_project_mode(
                self._detailing_project_mode
                and detailing_active
                and self.view_stack.currentWidget() is not self.home
            )

    def refresh_project_sheet_views(self, sheet_name: str | None = None) -> None:
        """Regenerate stale saved sheet linework away from the interface thread."""
        palette = getattr(self, "project_sheets_palette", None)
        if palette is None:
            return
        sheet_names = (
            [sheet_name] if sheet_name is not None
            else list(palette._sheet_names)
        )
        component_signature = node_component_geometry_signature(self.model)
        state_changed = False
        refresh_jobs = []
        for current_sheet_name in sheet_names:
            state_changed |= ensure_base_plate_annotations(
                self.model, palette._sheet_views.get(current_sheet_name, ()),
                float(getattr(palette, "_project_settings", {}).get("view_element_text_height_mm", 3.)),
            )
            for view in palette._sheet_views.get(current_sheet_name, ()):
                if self._refresh_project_view_identifications(view):
                    state_changed = True
                if (
                    view.get("model_revision") == self.model.revision
                    and view.get("linework_version") == DETAILING_LINEWORK_VERSION
                    and view.get("component_geometry_signature") == component_signature
                ):
                    continue
                projection = view.get("projection")
                if (
                    not isinstance(projection, dict)
                    or not isinstance(projection.get("plane"), str)
                    or "coordinate" not in projection
                ):
                    continue
                refresh_jobs.append((
                    current_sheet_name, view, copy.deepcopy(projection),
                    bool(view.get("segments")),
                    tuple(sorted({str(owner) for owner in view.get("hidden_owners", ())})),
                ))

        if state_changed:
            current_sheet_name = palette.sheet_selector.currentText()
            if current_sheet_name in sheet_names:
                self.project_sheet_workspace.set_sheet_views(
                    palette._sheet_views.get(current_sheet_name, ()),
                )
            self._store_detailing_state()
        if refresh_jobs:
            self._queue_sheet_linework_upgrade(refresh_jobs)

    def _queue_sheet_linework_upgrade(self, jobs) -> None:
        revision = self.model.revision
        group_revision = self.model.verification_group_revision
        if not hasattr(self, "_sheet_linework_pending"):
            self._sheet_linework_pending = set()
            self._sheet_linework_cancel = threading.Event()
            self._sheet_linework_signals = SheetLineworkSignals()
            self._sheet_linework_signals.finished.connect(self._sheet_linework_upgraded)
        pending = self._sheet_linework_pending
        fresh = [
            job for job in jobs
            if (id(job[1]), revision, group_revision, tuple(job[4])) not in pending
        ]
        if not fresh:
            if pending and self._detailing_project_mode:
                self.project_sheet_workspace.set_linework_updating(True)
                self._show_sheet_views_updating_dialog()
            return
        pending.update(
            (id(job[1]), revision, group_revision, tuple(job[4])) for job in fresh
        )
        self.project_sheet_workspace.set_linework_updating(True)
        if self._detailing_project_mode:
            self._show_sheet_views_updating_dialog()

        def start_refresh() -> None:
            snapshot = _ModelSnapshot(self.model)
            signatures = getattr(self, "_sheet_linework_component_signatures", {})
            signature = node_component_geometry_signature(snapshot)
            for job in fresh:
                signatures[(id(job[1]), revision, group_revision, tuple(job[4]))] = signature
            self._sheet_linework_component_signatures = signatures
            source = _DetachedDetailingScene(self.scene)
            task = SheetLineworkTask(
                self._sheet_linework_signals, snapshot, source, revision, group_revision, fresh,
                self._sheet_linework_cancel,
            )
            QThreadPool.globalInstance().start(task)

        QTimer.singleShot(75, start_refresh)

    @Slot(object, object, int, int, object, object, object, object, bool)
    def _sheet_linework_upgraded(self, sheet_name, view, revision, group_revision,
                                 projection, excluded_owners, segments, owners, success) -> None:
        pending = self._sheet_linework_pending
        excluded_owners = tuple(sorted({str(owner) for owner in excluded_owners}))
        key = (id(view), revision, group_revision, excluded_owners)
        pending.discard(key)
        current_signature = node_component_geometry_signature(self.model)
        result_signature = getattr(self, "_sheet_linework_component_signatures", {}).pop(key, current_signature)
        self.project_sheet_workspace.set_linework_updating(bool(pending))
        if not pending:
            self._sheet_views_updating_dialog.hide()
        views = self.project_sheets_palette._sheet_views.get(sheet_name, ())
        current_hidden = tuple(sorted({str(owner) for owner in view.get("hidden_owners", ())}))
        if (
            any(item is view for item in views)
            and view.get("projection") == projection
            and current_hidden != excluded_owners
        ):
            self._queue_sheet_linework_upgrade([(
                sheet_name, view, copy.deepcopy(projection), bool(view.get("segments")), current_hidden,
            )])
            return
        if (not success or revision != self.model.revision
                or group_revision != self.model.verification_group_revision
                or not any(item is view for item in views) or view.get("projection") != projection):
            return
        if result_signature != current_signature:
            self._queue_sheet_linework_upgrade([(
                sheet_name, view, copy.deepcopy(projection), bool(view.get("segments")), current_hidden,
            )])
            return
        merged_segments = list(segments)
        merged_owners = [str(owner) for owner in owners]
        hidden_linework = view.get("hidden_linework", {})
        if isinstance(hidden_linework, dict):
            for hidden_owner in excluded_owners:
                for segment in hidden_linework.get(hidden_owner, ()):
                    merged_segments.append(segment)
                    merged_owners.append(hidden_owner)
        view["segments"] = tuple(merged_segments)
        view["segment_owners"] = tuple(merged_owners)
        view["model_revision"] = revision
        view["component_geometry_signature"] = result_signature
        view["linework_version"] = DETAILING_LINEWORK_VERSION
        if self.project_sheets_palette.sheet_selector.currentText() == sheet_name:
            view_index = next((
                index for index, candidate in enumerate(views) if candidate is view
            ), None)
            if view_index is not None:
                self.project_sheet_workspace.invalidate_view_geometry(view_index)
            self.project_sheet_workspace.update()
        self._store_detailing_state()

    def _project_sheet_element_visibility_changed(self, view_index: int, hidden_owners) -> None:
        sheet_name = self.project_sheets_palette.sheet_selector.currentText()
        views = self.project_sheets_palette._sheet_views.get(sheet_name, ())
        if not 0 <= view_index < len(views):
            return
        view = views[view_index]
        projection = view.get("projection")
        if not isinstance(projection, dict):
            self._store_detailing_state()
            return
        owners = tuple(sorted({str(owner) for owner in hidden_owners}))
        self._queue_sheet_linework_upgrade([(
            sheet_name, view, copy.deepcopy(projection), bool(view.get("segments")), owners,
        )])

    def _show_sheet_views_updating_dialog(self) -> None:
        dialog = self._sheet_views_updating_dialog
        dialog.adjustSize()
        dialog.move(self.geometry().center() - dialog.rect().center())
        dialog.show()
        dialog.raise_()

    def _create_sheet_views_updating_dialog(self) -> None:
        dialog = _ProjectLoadingDialog(self)
        dialog.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        dialog.setModal(True)
        dialog.setWindowTitle("Atualizando vistas")
        dialog.setStyleSheet(
            "QDialog { background: #ffffff; border: 1px solid #d0d7de; border-radius: 0px; }"
        )
        dialog.setObjectName("sheetViewsUpdatingDialog")
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(14)
        title = QLabel("Atualizando vistas…", dialog)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("font-size: 17px; font-weight: 600; color: #24292f; border: 0;")
        description = QLabel(
            "Aguarde enquanto as vistas inseridas nas folhas são atualizadas.", dialog,
        )
        description.setAlignment(Qt.AlignmentFlag.AlignCenter)
        description.setStyleSheet("font-size: 13px; color: #57606a; border: 0;")
        description.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(description)
        layout.addWidget(LoadingIndicator(dialog))
        dialog.setFixedWidth(420)
        dialog.hide()
        self._sheet_views_updating_dialog = dialog

    def _refresh_project_view_identifications(self, view: dict) -> bool:
        """Refresh label text from current element names and bar sections."""
        changed = False
        for identification in view.get("identifications", ()):
            if not isinstance(identification, dict):
                continue
            before = (
                identification.get("text"),
                identification.get("text_lines"),
                identification.get("text_runs"),
                identification.get("show_identity"),
                identification.get("show_name"),
                identification.get("show_section"),
            )
            self._update_project_identification_text(identification)
            after = (
                identification.get("text"),
                identification.get("text_lines"),
                identification.get("text_runs"),
                identification.get("show_identity"),
                identification.get("show_name"),
                identification.get("show_section"),
            )
            if before != after:
                changed = True
        return changed

    def _project_sheet_line_selected(self):
        workspace = self.project_sheet_workspace
        selection = workspace._selected_sheet_line if self._detailing_project_mode else None
        if selection is not None:
            for name in ("view", "detail_group", "identification", "detail_identifier", "section", "elevation_identifier", "dimension"):
                getattr(self, f"project_sheet_{name}_panel").hide()
        self.project_sheet_line_panel.show_for(selection)

    def _project_sheet_dimension_selected(self):
        workspace = self.project_sheet_workspace
        selection = workspace._selected_dimension if self._detailing_project_mode else None
        if selection is not None:
            for name in ("view", "detail_group", "identification", "detail_identifier", "section", "elevation_identifier"):
                getattr(self, f"project_sheet_{name}_panel").hide()
        self.project_sheet_dimension_panel.show_for(selection)

    def _project_sheet_view_selected(self, view: dict | None) -> None:
        identification_panel = getattr(self, "project_sheet_identification_panel", None)
        if identification_panel is not None:
            identification_panel.hide()
        detail_panel = getattr(self, "project_sheet_detail_identifier_panel", None)
        if detail_panel is not None:
            detail_panel.hide()
        section_panel = getattr(self, "project_sheet_section_panel", None)
        if section_panel is not None:
            section_panel.hide()
        elevation_panel = getattr(self, "project_sheet_elevation_identifier_panel", None)
        if elevation_panel is not None:
            elevation_panel.hide()
        group_panel = getattr(self, "project_sheet_detail_group_panel", None)
        if group_panel is not None:
            group_panel.hide()
        panel = getattr(self, "project_sheet_view_panel", None)
        if isinstance(view, dict) and view.get("_selection_type") == "component_detail_group":
            if panel is not None:
                panel.show_for(None)
            if group_panel is not None:
                group_panel.show_for(view)
            return
        if panel is not None:
            panel.show_for(view)

    def _project_sheet_detail_group_identity_edited(self, identity: str) -> None:
        self.project_sheet_workspace.set_component_detail_group_identity(identity)

    def open_component_detail_group_views(self) -> None:
        workspace = self.project_sheet_workspace
        group_id = workspace._selected_component_detail_group
        if not group_id or getattr(self, "_component_details_dialog_open", False):
            return
        palette = self.project_sheets_palette
        sheet_name = palette.sheet_selector.currentText()
        current_views = list(palette._sheet_views.get(sheet_name, ())) if sheet_name else []
        group_views = [
            view for view in current_views
            if isinstance(view.get("component_detail_group"), dict)
            and str(view["component_detail_group"].get("id")) == str(group_id)
        ]
        if not group_views:
            return
        self._component_details_dialog_open = True
        dialog = None
        cancel_action = getattr(self, "_cancel_placement_action", None)
        cancel_action_was_enabled = cancel_action.isEnabled() if cancel_action is not None else None
        try:
            if cancel_action is not None:
                cancel_action.setEnabled(False)
            dialog = ComponentDetailsDialog(
                self, editing_group_id=str(group_id), existing_views=group_views,
            )
            dialog.move(self.geometry().center() - dialog.rect().center())
            if dialog.exec() == QDialog.DialogCode.Accepted:
                first_index = next(
                    index for index, view in enumerate(current_views)
                    if isinstance(view.get("component_detail_group"), dict)
                    and str(view["component_detail_group"].get("id")) == str(group_id)
                )
                replacement = []
                inserted = False
                for view in current_views:
                    metadata = view.get("component_detail_group")
                    if isinstance(metadata, dict) and str(metadata.get("id")) == str(group_id):
                        if not inserted:
                            replacement.extend(dialog.result_views)
                            inserted = True
                        continue
                    replacement.append(view)
                if not inserted:
                    replacement[first_index:first_index] = dialog.result_views
                palette._sheet_views[sheet_name] = replacement
                workspace._selected_component_detail_group = (
                    str(group_id) if dialog.result_views else None
                )
                workspace.select_view(None)
                workspace.set_sheet_views(replacement, clear_selection=True)
                if dialog.result_views:
                    workspace._selected_component_detail_group = str(group_id)
                    workspace.selection_changed.emit(
                        workspace._component_detail_group_selection(str(group_id))
                    )
                self._store_detailing_state()
        finally:
            self._component_details_dialog_open = False
            if dialog is not None:
                dialog.deleteLater()
            if cancel_action is not None:
                cancel_action.setEnabled(cancel_action_was_enabled)

    def _project_sheet_identification_selected(self, identification: dict | None) -> None:
        if identification is None:
            selected_elevation = self.project_sheet_workspace._selected_elevation_identifier
            if selected_elevation is not None:
                view_index, identifier_index = selected_elevation
                views = self.project_sheet_workspace._sheet_views
                if 0 <= view_index < len(views):
                    identifiers = views[view_index].get("elevation_identifiers", ())
                    if 0 <= identifier_index < len(identifiers):
                        self.project_sheet_view_panel.hide()
                        self.project_sheet_identification_panel.hide()
                        self.project_sheet_elevation_identifier_panel.show_for(
                            identifiers[identifier_index]
                        )
                        return
            selected_detail = self.project_sheet_workspace._selected_detail_identifier
            if selected_detail is not None:
                view_index, identifier_index = selected_detail
                views = self.project_sheet_workspace._sheet_views
                if 0 <= view_index < len(views):
                    identifiers = views[view_index].get("detail_identifiers", ())
                    if 0 <= identifier_index < len(identifiers):
                        self.project_sheet_view_panel.hide()
                        self.project_sheet_identification_panel.hide()
                        self.project_sheet_detail_identifier_panel.show_for(
                            identifiers[identifier_index]
                        )
                        return
            selected_section = self.project_sheet_workspace._selected_section
            if selected_section is not None:
                view_index, section_index = selected_section
                views = self.project_sheet_workspace._sheet_views
                if 0 <= view_index < len(views):
                    sections = views[view_index].get("sections", ())
                    if 0 <= section_index < len(sections):
                        self.project_sheet_view_panel.hide()
                        self.project_sheet_identification_panel.hide()
                        self.project_sheet_section_panel.show_for(sections[section_index])
                        return
        detail_panel = getattr(self, "project_sheet_detail_identifier_panel", None)
        if detail_panel is not None:
            detail_panel.hide()
        elevation_panel = getattr(self, "project_sheet_elevation_identifier_panel", None)
        if elevation_panel is not None:
            elevation_panel.hide()
        panel = getattr(self, "project_sheet_identification_panel", None)
        if panel is None:
            return
        if identification is None:
            panel.hide()
            selected = self.project_sheet_workspace._selected_view_index
            views = self.project_sheet_workspace._sheet_views
            view = views[selected] if selected is not None and selected < len(views) else None
            self.project_sheet_view_panel.show_for(view)
            return
        self.project_sheet_view_panel.hide()
        identifications = identification if isinstance(identification, (list, tuple)) else [identification]
        properties = [
            self._project_sheet_identification_properties(item)
            for item in identifications if isinstance(item, dict)
        ]
        if not properties:
            panel.hide()
            return
        aggregated = {}
        for key in ("identity", "name", "section"):
            values = [item[key] for item in properties]
            aggregated[key] = values[0] if all(value == values[0] for value in values) else "Variado"
            states = [item[f"show_{key}"] for item in properties]
            aggregated[f"show_{key}"] = (
                Qt.CheckState.PartiallyChecked
                if any(state != states[0] for state in states)
                else Qt.CheckState.Checked if states[0] else Qt.CheckState.Unchecked
            )
            aggregated[f"disabled_{key}"] = all(item[f"disabled_{key}"] for item in properties)
        panel.show_for(aggregated)

    def _project_sheet_detail_identifier_selected(self, identifier: dict | None) -> None:
        panel = getattr(self, "project_sheet_detail_identifier_panel", None)
        if panel is None:
            return
        if identifier is None:
            panel.hide()
            selected_elevation = self.project_sheet_workspace._selected_elevation_identifier
            if selected_elevation is not None:
                view_index, identifier_index = selected_elevation
                views = self.project_sheet_workspace._sheet_views
                if 0 <= view_index < len(views):
                    identifiers = views[view_index].get("elevation_identifiers", ())
                    if 0 <= identifier_index < len(identifiers):
                        self.project_sheet_elevation_identifier_panel.show_for(
                            identifiers[identifier_index]
                        )
                        return
            selected = self.project_sheet_workspace._selected_view_index
            views = self.project_sheet_workspace._sheet_views
            view = views[selected] if selected is not None and selected < len(views) else None
            if not self.project_sheet_workspace._selected_identification_indices:
                self.project_sheet_view_panel.show_for(view)
            return
        self.project_sheet_view_panel.hide()
        self.project_sheet_identification_panel.hide()
        self.project_sheet_elevation_identifier_panel.hide()
        panel.show_for(identifier)

    def _project_sheet_elevation_identifier_selected(self, identifier: dict | None) -> None:
        panel = getattr(self, "project_sheet_elevation_identifier_panel", None)
        if panel is None:
            return
        if identifier is None:
            panel.hide()
            selected = self.project_sheet_workspace._selected_view_index
            views = self.project_sheet_workspace._sheet_views
            view = views[selected] if selected is not None and selected < len(views) else None
            if (
                self.project_sheet_workspace._selected_detail_identifier is None
                and not self.project_sheet_workspace._selected_identification_indices
            ):
                self.project_sheet_view_panel.show_for(view)
            return
        self.project_sheet_view_panel.hide()
        self.project_sheet_identification_panel.hide()
        self.project_sheet_detail_identifier_panel.hide()
        panel.show_for(identifier)

    def _project_sheet_detail_identifier_identity_edited(self, identity: str) -> None:
        selected = self.project_sheet_workspace._selected_detail_identifier
        if selected is None:
            return
        view_index, identifier_index = selected
        views = self.project_sheet_workspace._sheet_views
        if not 0 <= view_index < len(views):
            return
        identifiers = views[view_index].get("detail_identifiers", ())
        if not 0 <= identifier_index < len(identifiers):
            return
        identifier = identifiers[identifier_index]
        identity = str(identity).strip()
        if not identity or identity == str(identifier.get("name", "")):
            return
        identifier["name"] = identity
        self.project_sheet_workspace.update()
        self.project_sheet_workspace.layout_changed.emit()
        self.project_sheet_detail_identifier_panel.show_for(identifier)

    def _project_sheet_section_selected(self, section: dict | None) -> None:
        panel = getattr(self, "project_sheet_section_panel", None)
        if panel is None:
            return
        if section is None:
            panel.hide()
            selected = self.project_sheet_workspace._selected_view_index
            views = self.project_sheet_workspace._sheet_views
            view = views[selected] if selected is not None and selected < len(views) else None
            if not any((self.project_sheet_workspace._selected_detail_identifier,
                        self.project_sheet_workspace._selected_elevation_identifier,
                        self.project_sheet_workspace._selected_identification_indices)):
                self.project_sheet_view_panel.show_for(view)
            return
        self.project_sheet_view_panel.hide()
        self.project_sheet_identification_panel.hide()
        self.project_sheet_detail_identifier_panel.hide()
        self.project_sheet_elevation_identifier_panel.hide()
        panel.show_for(section)

    def _project_sheet_section_identity_edited(self, identity: str) -> None:
        selected = self.project_sheet_workspace._selected_section
        if selected is None:
            return
        view_index, section_index = selected
        views = self.project_sheet_workspace._sheet_views
        if not 0 <= view_index < len(views):
            return
        sections = views[view_index].get("sections", ())
        if not 0 <= section_index < len(sections):
            return
        section = sections[section_index]
        identity = str(identity).strip()
        if not identity or identity == str(section.get("name", "")):
            return
        section["name"] = identity
        self.project_sheet_workspace.update()
        self.project_sheet_workspace.layout_changed.emit()
        self.project_sheet_section_panel.show_for(section)

    def _project_sheet_elevation_identifier_identity_edited(self, identity: str) -> None:
        selected = self.project_sheet_workspace._selected_elevation_identifier
        if selected is None:
            return
        view_index, identifier_index = selected
        views = self.project_sheet_workspace._sheet_views
        if not 0 <= view_index < len(views):
            return
        identifiers = views[view_index].get("elevation_identifiers", ())
        if not 0 <= identifier_index < len(identifiers):
            return
        identifier = identifiers[identifier_index]
        identity = str(identity).strip()
        if not identity or identity == str(identifier.get("name", "")):
            return
        identifier["name"] = identity
        self.project_sheet_workspace.update()
        self.project_sheet_workspace.layout_changed.emit()
        self.project_sheet_elevation_identifier_panel.show_for(identifier)

    def _project_sheet_identification_properties(self, identification: dict) -> dict:
        """Resolve read-only identifier properties from the current model."""
        kind = str(identification.get("kind", ""))
        element = str(identification.get("element", ""))
        identity = element.replace("|", ", ")
        name = ""
        section = ""

        if kind in COMPONENT_IDENTIFIER_KINDS:
            identity, _quantity = component_identifier(self.model, kind, element)
        elif kind in {"bar", "bar_group"}:
            member_names = tuple(
                member for member in element.split("|") if member
            ) if kind == "bar_group" else (element,)
            bars = [self.model.bars[member] for member in member_names if member in self.model.bars]
            if kind == "bar_group" and member_names:
                group = self.model.verification_group_for(member_names[0])
                if group is not None:
                    name = str(group.get("name", "")).strip()
            elif bars:
                name = str(self.model.verification_element_names.get(bars[0].name, "")).strip()
            section_names = list(dict.fromkeys(
                str(bar.profile or self.section_profiles.get(bar.name) or bar.section).strip()
                for bar in bars
                if str(bar.profile or self.section_profiles.get(bar.name) or bar.section).strip()
            ))
            section = " / ".join(section_names)
        elif kind == "plate":
            name = str(self.model.plate_display_names.get(element, "")).strip()
        elif kind == "node":
            name = str(self.model.node_display_names.get(element, "")).strip()

        if (
            not identification.get("visibility_customized")
            and "show_identity" not in identification
            and "show_name" not in identification
        ):
            identification["show_name"] = bool(name)
            identification["show_identity"] = not bool(name)
            identification["show_section"] = bool(section)
        else:
            identification.setdefault("show_section", bool(section))
        return {
            "identity": identity,
            "name": name,
            "section": section,
            "show_identity": identification.get("show_identity", False),
            "show_name": identification.get("show_name", False),
            "show_section": identification.get("show_section", False),
            "disabled_identity": False,
            "disabled_name": not bool(name),
            "disabled_section": not bool(section),
        }

    def _project_sheet_identification_property_toggled(self, key: str, state: int) -> None:
        workspace = self.project_sheet_workspace
        view_index = workspace._selected_view_index
        if view_index is None or not 0 <= view_index < len(workspace._sheet_views):
            return
        identifications = workspace._sheet_views[view_index].get("identifications", [])
        selected = [
            identifications[index]
            for index in workspace._selected_identification_indices
            if 0 <= index < len(identifications)
        ]
        if not selected:
            return
        checked = state != Qt.CheckState.Unchecked.value
        for identification in selected:
            properties = self._project_sheet_identification_properties(identification)
            if key in {"identity", "name"}:
                name_available = bool(properties["name"])
                if key == "name" and not name_available:
                    continue
                other = "name" if key == "identity" else "identity"
                if checked:
                    identification[f"show_{key}"] = True
                    identification[f"show_{other}"] = False
                elif (
                    not identification.get("show_section")
                    and not identification.get(f"show_{other}")
                ):
                    # Keep the last visible property enabled.
                    continue
                else:
                    identification[f"show_{key}"] = False
            elif key == "section":
                if (
                    not checked
                    and not identification.get("show_identity")
                    and not identification.get("show_name")
                ):
                    continue
                identification["show_section"] = checked
            identification["visibility_customized"] = True
            self._update_project_identification_text(identification)
        self.project_sheet_workspace.update()
        workspace._emit_identification_selection()
        self._store_detailing_state()

    def _update_project_identification_text(self, identification: dict) -> None:
        if identification.get("kind") in COMPONENT_IDENTIFIER_KINDS:
            update_component_identifier(self.model, identification)
            return
        properties = self._project_sheet_identification_properties(identification)
        primary = (
            properties["name"] if identification.get("show_name")
            else properties["identity"] if identification.get("show_identity")
            else ""
        )
        section = properties["section"] if identification.get("show_section") else ""
        has_section = bool(section)
        if "stacked_text" not in identification:
            identification["stacked_text"] = (
                len(identification.get("text_runs", ())) > 1
                or len(identification.get("text_lines", ())) > 1
            )
        stacked = bool(identification.get("stacked_text")) and has_section and bool(primary)
        text = f"{primary} {section}".strip()
        identification["text"] = text
        identification["text_lines"] = [primary, section] if stacked else [text]
        identification["text_runs"] = (
            [
                [{"text": primary, "role": "element"}],
                [{"text": section, "role": "section"}],
            ] if stacked else [
                ([{"text": primary, "role": "element"}] if primary else [])
                + ([{"text": f" {section}", "role": "section"}] if has_section else [])
            ]
        )

    def _project_sheet_view_scale_edited(self, text: str) -> None:
        try:
            denominator = float(text.strip().replace(",", "."))
        except ValueError:
            denominator = 0.0
        if denominator <= 0:
            selected = self.project_sheet_workspace._selected_view_index
            views = self.project_sheet_workspace._sheet_views
            self.project_sheet_view_panel.show_for(
                views[selected] if selected is not None and selected < len(views) else None
            )
            return
        self.project_sheet_workspace.set_selected_view_scale(denominator)
        selected = self.project_sheet_workspace._selected_view_index
        views = self.project_sheet_workspace._sheet_views
        self.project_sheet_view_panel.show_for(
            views[selected] if selected is not None and selected < len(views) else None
        )

    def _project_sheet_view_identity_edited(self, identity: str) -> None:
        selected = self.project_sheet_workspace._selected_view_index
        views = self.project_sheet_workspace._sheet_views
        if selected is None or not 0 <= selected < len(views):
            return
        identity = str(identity).strip()
        if not identity:
            return
        view = views[selected]
        if identity == str(view.get("name", "Vista")):
            return
        view["name"] = identity
        self.project_sheet_workspace.update()
        self.project_sheet_workspace.layout_changed.emit()
        self.project_sheet_view_panel.show_for(view)

    def _project_sheet_view_axes_visibility_edited(self, visible: bool) -> None:
        selected = self.project_sheet_workspace._selected_view_index
        views = self.project_sheet_workspace._sheet_views
        if selected is None or selected >= len(views):
            return
        views[selected]["axes_visible"] = bool(visible)
        self.project_sheet_workspace.update()
        self.project_sheet_workspace.layout_changed.emit()

    def start_project_weld(self) -> None:
        if not self._detailing_project_mode or not self.project_sheets_palette.sheet_selector.currentText():
            return
        self.project_weld_tool.start()

    def start_project_member_break(self) -> None:
        if not self._detailing_project_mode or not self.project_sheets_palette.sheet_selector.currentText():
            return
        self.command_session.cancel()
        self._command_mode = "project_sheet_member_break"
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        self.project_sheet_workspace.set_member_break_mode(True)
        self.history.append(
            "> <b>Zig-zag</b> <span style='color:#57606a'>(Selecione uma vista da folha)</span>"
        )

    def _project_member_break_step_changed(self, _step: int) -> None:
        self.history.append(
            "> <b>Zig-zag</b> <span style='color:#57606a'>"
            "(Selecione a barra pela face, perto da extremidade desejada; "
            "clique novamente para remover; Esc cancela)</span>"
        )

    def _finish_project_member_break(self, canceled: bool = False) -> None:
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        self.project_sheet_workspace.set_member_break_mode(False)
        self._command_mode = None
        self._store_detailing_state()

    def start_project_view_identification(self) -> None:
        if not self._detailing_project_mode:
            return
        if not self.project_sheets_palette.sheet_selector.currentText():
            return
        self._command_mode = "project_sheet_identification"
        self.project_sheet_workspace.set_identification_mode(True)
        self.history.append(
            "> <b>Identificador de elemento</b> <span style='color:#57606a'>"
            "(Clique sobre um elemento da vista; clique nos próximos; Enter encerra; "
            "Esc encerra preservando as identificações lançadas)</span>"
        )

    def start_project_detail_identifier(self) -> None:
        if not self._detailing_project_mode:
            return
        if not self.project_sheets_palette.sheet_selector.currentText():
            return
        self.command_session.cancel()
        self._command_mode = "project_sheet_detail_identifier"
        self.project_sheet_workspace.set_detail_identifier_mode(True)
        self.history.append(
            "> <b>Identificador de detalhe</b> "
            "<span style='color:#57606a'>(Clique na vista em que o detalhe será identificado)</span>"
        )

    def start_project_section(self) -> None:
        if not self._detailing_project_mode:
            return
        if not self.project_sheets_palette.sheet_selector.currentText():
            return
        self.command_session.cancel()
        self._command_mode = "project_sheet_section"
        self.project_sheet_workspace.set_section_mode(True)
        self.history.append(
            "> <b>Corte</b> <span style='color:#57606a'>"
            "(Selecione a vista, clique nas duas extremidades da linha e indique o lado do corte; "
            "Esc encerra)</span>"
        )

    def _project_section_step_changed(self, step: int) -> None:
        if self._command_mode != "project_sheet_section":
            return
        prompt = {
            1: "Clique na primeira extremidade do corte",
            2: "Clique na segunda extremidade; o alinhamento ajusta em 45°",
            4: "Clique no lado para o qual as setas devem apontar",
        }.get(step)
        if prompt:
            self.history.append(f"> <b>Corte</b> <span style='color:#57606a'>({prompt}; Esc encerra)</span>")

    def _finish_project_section(self, canceled: bool = False) -> None:
        if self._command_mode != "project_sheet_section":
            return
        self._command_mode = None
        self._store_detailing_state()
        message = "Lançamento encerrado" if not canceled else "Lançamento encerrado; cortes preservados"
        self.history.append(f"> <b>Corte</b> <span style='color:#8c959f'>({message})</span>")

    def start_project_elevation_identifier(self) -> None:
        if not self._detailing_project_mode:
            return
        if not self.project_sheets_palette.sheet_selector.currentText():
            return
        self.command_session.cancel()
        self._command_mode = "project_sheet_elevation_identifier"
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        self.project_sheet_workspace.set_elevation_identifier_mode(True)
        self.history.append(
            "> <b>Identificador de elevação</b> "
            "<span style='color:#57606a'>(Clique na vista em que a elevação será identificada)</span>"
        )

    def _steel_profile_table_rows(self) -> list[dict]:
        key = (self.model, self.model.revision, self.model.calculation_properties_revision)
        cached = getattr(self, "_steel_profiles_table_cache", None)
        if cached is None or cached[0] != key:
            cached = (key, steel_profile_rows(self.model))
            self._steel_profiles_table_cache = cached
        return cached[1]

    def _steel_plate_table_rows(self) -> list[dict]:
        key = (self.model, self.model.revision, self.model.calculation_properties_revision,
               node_component_geometry_signature(self.model))
        cached = getattr(self, "_steel_plates_table_cache", None)
        if cached is None or cached[0] != key:
            cached = (key, steel_plate_rows(self.model))
            self._steel_plates_table_cache = cached
        return cached[1]

    def _accessory_table_rows(self) -> list[dict]:
        key = (self.model, self.model.revision, node_component_geometry_signature(self.model))
        cached = getattr(self, "_accessories_table_cache", None)
        if cached is None or cached[0] != key:
            cached = (key, component_accessory_rows(self.model))
            self._accessories_table_cache = cached
        return cached[1]

    def open_project_sheet_tables(self) -> None:
        palette = self.project_sheets_palette
        if not self._detailing_project_mode or not palette.sheet_selector.currentText():
            return
        dialog = InsertSheetTableDialog(
            self, palette._sheet_names, palette.sheet_selector.currentText(),
            palette._sheet_settings, palette._project_settings, self._steel_profile_table_rows(),
            self._steel_plate_table_rows(), self._accessory_table_rows(),
        )
        dialog.move(self.geometry().center() - dialog.rect().center())
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.result_table is None:
            return
        sheet_name, kind = dialog.result_table
        settings = palette._sheet_settings[sheet_name]
        scope = palette._project_settings if kind == "project_revisions" else settings
        if kind not in {"steel_profiles", "steel_plates", "accessories"} and not isinstance(scope.get(kind), list):
            scope[kind] = initial_revision_rows()
        settings.setdefault("tables", []).append({"kind": kind})
        palette.sheet_selector.setCurrentText(sheet_name)
        workspace = self.project_sheet_workspace
        workspace.set_sheet_settings(sheet_name, settings, palette._project_settings, len(palette._sheet_names))
        workspace.select_view(None)
        workspace._selected_sheet_text = None
        workspace._selected_sheet_line = None
        workspace._selected_component_detail_group = None
        workspace._selected_sheet_table = len(settings["tables"]) - 1
        workspace.update()
        self._store_detailing_state()

    def _project_sheet_table_editor_requested(self, index: int) -> None:
        palette = self.project_sheets_palette
        sheet_name = palette.sheet_selector.currentText()
        settings = palette._sheet_settings.get(sheet_name, {})
        tables = settings.get("tables", ())
        if not 0 <= index < len(tables):
            return
        kind = tables[index].get("kind")
        if kind not in {"sheet_revisions", "project_revisions"}:
            return
        dialog = RevisionTableEditor(
            self, kind, revision_rows_for(settings, palette._project_settings, kind), sheet_name,
        )
        dialog.move(self.geometry().center() - dialog.rect().center())
        if dialog.exec() == QDialog.DialogCode.Accepted:
            scope = palette._project_settings if kind == "project_revisions" else settings
            scope[kind] = dialog.result_rows
            self.project_sheet_workspace.update()
            self._store_detailing_state()

    def start_project_sheet_image(self) -> None:
        if not self._detailing_project_mode or not self.project_sheets_palette.sheet_selector.currentText():
            return
        filename, _ = QFileDialog.getOpenFileName(
            self, "Inserir imagem na folha", "", "Imagens (*.png *.jpg *.jpeg *.webp *.bmp *.gif *.tif *.tiff)",
        )
        if not filename:
            return
        try:
            from .sheet_images import image_annotation
            annotation = image_annotation(filename)
        except (ValueError, OSError) as error:
            self.show_error(f"Não foi possível inserir a imagem: {error}")
            return
        self.command_session.cancel()
        self._command_mode = "project_sheet_image"
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        self.project_sheet_workspace.set_sheet_image_mode(annotation)
        self.history.append(
            "> <b>Inserir imagem</b> <span style='color:#57606a'>"
            "(Clique na folha para posicionar a imagem; Esc cancela)</span>"
        )

    def start_project_sheet_text(self) -> None:
        if not self._detailing_project_mode or not self.project_sheets_palette.sheet_selector.currentText():
            return
        self.command_session.cancel()
        self._command_mode = "project_sheet_text"
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        self.project_sheet_workspace.set_sheet_text_mode(True)
        self.history.append(
            "> <b>Inserir texto</b> <span style='color:#57606a'>"
            "(Clique na folha para definir o canto superior esquerdo; Esc cancela)</span>"
        )

    def start_project_sheet_line(self) -> None:
        self._start_project_sheet_shape("line")

    def start_project_sheet_rectangle(self) -> None:
        self._start_project_sheet_shape("rectangle")

    def start_project_sheet_circle(self) -> None:
        self._start_project_sheet_shape("circle")

    def _start_project_sheet_shape(self, kind: str) -> None:
        if not self._detailing_project_mode or not self.project_sheets_palette.sheet_selector.currentText():
            return
        self.command_session.cancel()
        self._command_mode = f"project_sheet_{kind}"
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        self.project_sheet_workspace.set_sheet_line_mode(True, kind)
        title, prompt = {
            "line": ("Desenhar linha", "Defina os pontos inicial e final; Shift libera o ângulo"),
            "rectangle": ("Desenhar retângulo", "Defina dois cantos opostos do retângulo"),
            "circle": ("Desenhar círculo", "Defina o centro e depois o raio do círculo"),
        }[kind]
        self.history.append(
            f"> <b>{title}</b> <span style='color:#57606a'>({prompt}; Esc cancela)</span>"
        )

    def _project_sheet_text_editor_requested(self, annotation: dict) -> None:
        dialog = ProjectSheetTextDialog(
            self, html=str(annotation.get("html", "")),
            text_height_mm=float(annotation.get("text_height_mm", 3.0)),
        )
        self._active_sheet_text_dialog = dialog
        dialog.move(self.geometry().center() - dialog.rect().center())
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        self._active_sheet_text_dialog = None
        if accepted:
            html = dialog.html()
            edit_key = annotation.get("_edit_key")
            if annotation.get("_existing_text") and isinstance(edit_key, tuple):
                existing = self.project_sheet_workspace._annotation_for_text_key(edit_key)
                if existing is not None:
                    existing["html"] = html
                    existing["text_height_mm"] = dialog.text_height_input.value()
                    self.project_sheet_workspace._selected_sheet_text = edit_key
                    self.project_sheet_workspace.update()
                    self.project_sheet_workspace.layout_changed.emit()
            else:
                annotation["html"] = html
                annotation["text_height_mm"] = dialog.text_height_input.value()
                annotation.pop("_edit_key", None)
                annotation.pop("_existing_text", None)
                self.project_sheet_workspace.add_sheet_text(annotation)
            self._store_detailing_state()
            message = "Concluído"
        else:
            self.project_sheet_workspace.set_sheet_text_mode(False)
            message = "Operação cancelada"
        self._command_mode = None
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        self.history.append(f"> <b>Inserir texto</b> <span style='color:#8c959f'>({message})</span>")

    def _project_sheet_annotation_finished(self, kind: str, canceled: bool) -> None:
        if kind in {"line", "rectangle", "circle", "image"}:
            self._command_mode = None
            app = QApplication.instance()
            if app is not None:
                app.removeEventFilter(self)
            self._store_detailing_state()
            message = "Operação cancelada" if canceled else "Concluído"
            title = {"line": "Desenhar linha", "rectangle": "Desenhar retângulo", "circle": "Desenhar círculo", "image": "Inserir imagem"}[kind]
            self.history.append(
                f"> <b>{title}</b> <span style='color:#8c959f'>({message})</span>"
            )
        elif kind == "text" and canceled:
            self._command_mode = None
            app = QApplication.instance()
            if app is not None:
                app.removeEventFilter(self)
            self.history.append("> <b>Inserir texto</b> <span style='color:#8c959f'>(Operação cancelada)</span>")

    def _project_elevation_identifier_step_changed(self, step: int) -> None:
        if self._command_mode != "project_sheet_elevation_identifier":
            return
        prompt = {
            1: "Clique no ponto do símbolo",
            2: "Aponte a direção; o snap angular está ativo e Shift deixa a direção livre",
        }.get(step)
        if prompt:
            self.history.append(
                f"> <b>Identificador de elevação</b> "
                f"<span style='color:#57606a'>({prompt}; Esc cancela)</span>"
            )

    def _finish_project_elevation_identifier(self, canceled: bool = False) -> None:
        if self._command_mode != "project_sheet_elevation_identifier":
            return
        self._command_mode = None
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        self._store_detailing_state()
        message = "Lançamento cancelado; identificadores preservados" if canceled else "Lançamento encerrado"
        self.history.append(
            f"> <b>Identificador de elevação</b> <span style='color:#8c959f'>({message})</span>"
        )

    def _project_detail_identifier_step_changed(self, step: int) -> None:
        if self._command_mode != "project_sheet_detail_identifier":
            return
        prompt = {
            1: "Clique no centro do círculo; os snaps da vista estão ativos",
            2: "Clique para definir o raio do círculo",
        }.get(step)
        if prompt:
            self.history.append(
                f"> <b>Identificador de detalhe</b> "
                f"<span style='color:#57606a'>({prompt}; Esc cancela)</span>"
            )

    def _finish_project_detail_identifier(self, canceled: bool = False) -> None:
        if self._command_mode != "project_sheet_detail_identifier":
            return
        self._command_mode = None
        self._store_detailing_state()
        message = "Lançamento cancelado; identificadores preservados" if canceled else "Lançamento encerrado"
        self.history.append(
            f"> <b>Identificador de detalhe</b> "
            f"<span style='color:#8c959f'>({message})</span>"
        )

    def start_project_sheet_visibility(self, mode: str) -> None:
        if not self._detailing_project_mode or mode not in {"hide", "reveal", "reveal_all"}:
            return
        if not self.project_sheets_palette.sheet_selector.currentText():
            return
        self.command_session.cancel()
        self._command_mode = f"project_sheet_element_visibility_{mode}"
        labels = {
            "hide": "Ocultar elemento",
            "reveal": "Reexibir elemento",
            "reveal_all": "Reexibir tudo",
        }
        has_selected_view = self.project_sheet_workspace._selected_view_index is not None
        if mode == "hide":
            prompt = "Selecione uma vista da folha para ocultar elementos"
        elif mode == "reveal":
            prompt = "Selecione uma vista da folha para reexibir elementos ocultos"
        else:
            prompt = "Selecione a vista da folha em que deseja reexibir tudo"
        if mode == "reveal_all" and has_selected_view:
            prompt = "Reexibindo todos os elementos da vista selecionada"
        if not has_selected_view or mode == "reveal_all":
            self.history.append(f"> <b>{labels[mode]}</b> <span style='color:#57606a'>({prompt})</span>")
        self.project_sheet_workspace.set_element_visibility_mode(mode)

    def _project_sheet_visibility_view_activated(self, _view_index: int) -> None:
        prompts = {
            "project_sheet_element_visibility_hide": (
                "Selecione um ou mais elementos; pressione Enter para confirmar ou Esc para cancelar"
            ),
            "project_sheet_element_visibility_reveal": (
                "Selecione um ou mais elementos ocultos; pressione Enter para confirmar ou Esc para cancelar"
            ),
        }
        prompt = prompts.get(self._command_mode)
        if prompt:
            self.history.append(
                f"> <b>Vista selecionada</b> <span style='color:#57606a'>"
                f"({prompt}; Enter ou Esc encerra)</span>"
            )

    def _finish_project_sheet_visibility(self, canceled: bool = False) -> None:
        labels = {
            "project_sheet_element_visibility_hide": "Ocultar elemento",
            "project_sheet_element_visibility_reveal": "Reexibir elemento",
            "project_sheet_element_visibility_reveal_all": "Reexibir tudo",
        }
        label = labels.get(self._command_mode)
        if label is None:
            return
        self._command_mode = None
        self.project_sheet_workspace.set_element_visibility_mode(None)
        self._store_detailing_state()
        message = "Operação encerrada" if canceled else "Concluído"
        self.history.append(
            f"> <b>{label}</b> <span style='color:#8c959f'>({message})</span>"
        )

    def start_project_view_dimension(self) -> None:
        self._start_project_view_dimension("aligned")

    def start_project_view_orthogonal_dimension(self) -> None:
        self._start_project_view_dimension("orthogonal")

    def start_project_view_angular_dimension(self) -> None:
        self._start_project_view_dimension("angular")

    def start_project_view_level_dimension(self) -> None:
        self._start_project_view_dimension("level")

    def _start_project_view_dimension(self, dimension_type: str) -> None:
        if not self._detailing_project_mode:
            return
        if not self.project_sheets_palette.sheet_selector.currentText():
            return
        self.command_session.cancel()
        self._command_mode = f"project_sheet_{dimension_type}_dimension"
        self.project_sheet_workspace.set_identification_mode(False)
        self.project_sheet_workspace.set_dimension_mode(True, dimension_type)
        label = {"aligned": "Cota alinhada", "orthogonal": "Cota ortogonal", "angular": "Cota angular", "level": "Cota de nível"}[dimension_type]
        prompt = {"angular": "Selecione o vértice do ângulo",
                  "level": "Selecione o ponto cuja elevação será medida"}.get(dimension_type, "Selecione o ponto inicial da cota")
        self.history.append(f"> <b>{label}</b> <span style='color:#57606a'>({prompt}; Esc cancela)</span>")

    def _project_view_dimension_step_changed(self, step: int) -> None:
        if self._command_mode not in {
            "project_sheet_aligned_dimension", "project_sheet_orthogonal_dimension",
            "project_sheet_angular_dimension", "project_sheet_level_dimension",
        }:
            return
        label = {"project_sheet_aligned_dimension": "Cota alinhada", "project_sheet_orthogonal_dimension": "Cota ortogonal",
                 "project_sheet_angular_dimension": "Cota angular", "project_sheet_level_dimension": "Cota de nível"}[self._command_mode]
        placement_prompt = "Clique na posição da linha de cota"
        if self._command_mode == "project_sheet_orthogonal_dimension":
            placement_prompt = (
                "Posicione acima/abaixo para medir X ou à esquerda/direita para medir Y"
            )
        prompt = {
            0: "Selecione o ponto inicial da próxima cota",
            1: "Selecione o ponto final da cota",
            2: placement_prompt,
        }.get(step, "Selecione o ponto inicial da cota")
        if self._command_mode == "project_sheet_angular_dimension":
            prompt = {0: "Selecione o vértice do ângulo", 1: "Selecione um ponto no primeiro lado",
                      2: "Selecione um ponto no segundo lado", 3: "Clique na posição do arco da cota"}.get(step, prompt)
        elif self._command_mode == "project_sheet_level_dimension":
            prompt = {0: "Selecione o ponto cuja elevação será medida", 1: "Clique na posição da chamada de nível"}.get(step, prompt)
        self.history.append(f"> <b>{label}</b> <span style='color:#57606a'>({prompt}; Esc cancela)</span>")

    def _finish_project_view_dimension(self, canceled: bool = False) -> None:
        if self._command_mode not in {
            "project_sheet_aligned_dimension", "project_sheet_orthogonal_dimension",
            "project_sheet_angular_dimension", "project_sheet_level_dimension",
        }:
            return
        label = {"project_sheet_aligned_dimension": "Cota alinhada", "project_sheet_orthogonal_dimension": "Cota ortogonal",
                 "project_sheet_angular_dimension": "Cota angular", "project_sheet_level_dimension": "Cota de nível"}[self._command_mode]
        self._command_mode = None
        self._store_detailing_state()
        message = "Lançamento cancelado" if canceled else "Cota lançada"
        self.history.append(f"> <b>{label}</b> <span style='color:#8c959f'>({message})</span>")

    def _finish_project_view_identification(self, canceled: bool = False) -> None:
        if self._command_mode != "project_sheet_identification":
            return
        self._command_mode = None
        self.project_sheet_workspace.set_identification_mode(False)
        self._store_detailing_state()
        message = (
            "Lançamento cancelado; identificações preservadas"
            if canceled else "Lançamento encerrado"
        )
        self.history.append(
            f"> <b>Identificador de elemento</b> <span style='color:#8c959f'>({message})</span>"
        )

    def _add_project_view_identification(self, view_index: int, name: str, projected_point) -> None:
        sheet_name = self.project_sheets_palette.sheet_selector.currentText()
        views = self.project_sheets_palette._sheet_views.get(sheet_name, [])
        if not 0 <= view_index < len(views):
            return
        try:
            projected_point = tuple(float(value) for value in projected_point)
        except (TypeError, ValueError):
            return
        if len(projected_point) != 2:
            return
        view = views[view_index]
        if not name:
            self.history.append(
                "> <b>Identificador de elemento</b> <span style='color:#8c959f'>"
                "(Esta vista é antiga; adicione-a novamente para habilitar a identificação)</span>"
            )
            return
        source = str(name)
        if source.startswith(("componente:chapa_base:", "componente:chapa_degrau:")):
            if source.startswith("componente:chapa_degrau:") and source.rsplit(":", 1)[-1] != "0":
                return
            nodes = view.get("component_detail_group", {}).get("members", ())
            if not nodes:
                return
            kind = "component_plate" if source.rsplit(":", 1)[-1] == "0" else "component_fastener"
            if any(item.get("kind") == kind and item.get("element") == nodes[0]
                   for item in view.get("identifications", ())):
                return
            identification = dict(kind=kind, element=nodes[0], projected_point=projected_point)
            self._update_project_identification_text(identification)
            view.setdefault("identifications", []).append(identification)
            self.project_sheet_workspace.update()
            self._store_detailing_state()
            return
        kind, separator, owner_name = source.partition(":")
        group_members: tuple[str, ...] = ()
        custom_name = ""
        if kind == "bar_group" and separator:
            group_members = tuple(member for member in owner_name.split("|") if member)
            group = (
                self.model.verification_group_for(group_members[0])
                if group_members else None
            )
            if group is None or set(group.get("members", ())) != set(group_members):
                return
            owner_name = "|".join(group_members)
            custom_name = str(group.get("name", "")).strip()
            label = custom_name or ", ".join(group_members)
        else:
            group = None
        if not separator or kind not in {"bar", "plate", "rigid_bar", "node"}:
            if kind != "bar_group":
                owner_name = source
                kind = ""
        if kind in {"bar", "bar_group", "plate", "rigid_bar", "node"}:
            for existing in view.get("identifications", ()):
                if not isinstance(existing, dict) or existing.get("kind") != kind:
                    continue
                existing_element = str(existing.get("element", ""))
                same_element = (
                    set(existing_element.split("|")) == set(group_members)
                    if kind == "bar_group" else existing_element == owner_name
                )
                if same_element:
                    self.history.append(
                        "> <b>Identificador de elemento</b> <span style='color:#8c959f'>"
                        "(Este elemento já possui uma etiqueta nesta vista)</span>"
                    )
                    return
        if kind != "bar_group":
            if kind == "bar":
                custom_name = str(self.model.verification_element_names.get(owner_name, "")).strip()
            elif kind == "plate":
                custom_name = str(self.model.plate_display_names.get(owner_name, "")).strip()
            elif kind == "node":
                custom_name = str(self.model.node_display_names.get(owner_name, "")).strip()
            else:
                custom_name = ""
            label = custom_name or owner_name
        element_label = label
        section_members = group_members if group_members else (
            (owner_name,) if kind == "bar" else ()
        )
        section_labels = []
        for member_name in section_members:
            member = self.model.bars.get(member_name)
            if member is None:
                continue
            section_name = (
                member.profile
                or self.section_profiles.get(member_name)
                or member.section
            )
            section_name = str(section_name).strip()
            if section_name and section_name not in section_labels:
                section_labels.append(section_name)
        section_label = " / ".join(section_labels)
        if section_labels:
            label = f"{element_label} {section_label}"
        source_owners = (
            tuple(f"bar:{member}" for member in group_members)
            if group_members else (source,)
        )
        element_coordinates = np.asarray(
            self.project_sheet_workspace.projected_points_for_owners(
                view_index, source_owners,
            ),
            dtype=float,
        )
        if element_coordinates.size == 0:
            return
        min_x = float(element_coordinates[:, 0].min())
        max_x = float(element_coordinates[:, 0].max())
        min_y = float(element_coordinates[:, 1].min())
        max_y = float(element_coordinates[:, 1].max())
        stacked_text = False
        text_rotation = 0.0
        axis_direction: tuple[float, float] | None = None
        world_length = 0.0
        projected_axis_length = 0.0
        has_projection = isinstance(view.get("projection"), dict)
        for member_name in section_members:
            member = self.model.bars.get(member_name)
            if member is None:
                continue
            start_node = self.model.nodes.get(member.start_node)
            end_node = self.model.nodes.get(member.end_node)
            if start_node is None or end_node is None:
                continue
            start_world = (start_node.x, start_node.y, start_node.z)
            end_world = (end_node.x, end_node.y, end_node.z)
            member_length = math.sqrt(sum(
                (end_world[axis] - start_world[axis]) ** 2 for axis in range(3)
            ))
            world_length += member_length
            if has_projection:
                start_projected = self.project_sheet_workspace._project_world_point(
                    view, start_world,
                )
                end_projected = self.project_sheet_workspace._project_world_point(
                    view, end_world,
                )
                if start_projected is not None and end_projected is not None:
                    projected_dx = end_projected[0] - start_projected[0]
                    projected_dy = end_projected[1] - start_projected[1]
                    projected_axis_length += math.hypot(projected_dx, projected_dy)
                    if axis_direction is None:
                        axis_direction = (projected_dx, projected_dy)
        projected_span = projected_axis_length
        if not has_projection:
            # Older sheets do not store the view projection. Infer an in-plane
            # bar direction from the principal axis of its owned 2D linework.
            coordinates = element_coordinates
            if coordinates.shape[0] >= 2:
                centered = coordinates - coordinates.mean(axis=0)
                covariance = centered.T @ centered
                eigenvalues, eigenvectors = np.linalg.eigh(covariance)
                direction = eigenvectors[:, int(np.argmax(eigenvalues))]
                axis_direction = (float(direction[0]), float(direction[1]))
                projected_values = centered @ direction
                projected_span = float(projected_values.max() - projected_values.min())
        if axis_direction is not None and world_length > 1e-12:
            if projected_span / world_length < math.sqrt(0.5):
                stacked_text = True
            else:
                if math.hypot(*axis_direction) > 1e-12:
                    text_rotation = math.degrees(math.atan2(-axis_direction[1], axis_direction[0]))
                    if text_rotation > 90.0:
                        text_rotation -= 180.0
                    elif text_rotation < -90.0:
                        text_rotation += 180.0
        denominator = max(1.0, float(view.get("scale_denominator", 100.0)))
        text_height_mm = float(
            self.project_sheets_palette._project_settings.get("view_element_text_height_mm", 3.0)
        )
        gap_mm = 2.0
        gap = (text_height_mm + gap_mm) * denominator / 1000.0
        label_position = ((min_x + max_x) / 2.0, max_y + gap)
        if not stacked_text and axis_direction is not None:
            magnitude = math.hypot(*axis_direction)
            if magnitude > 1e-12:
                axis_x, axis_y = axis_direction[0] / magnitude, axis_direction[1] / magnitude
                normal_x, normal_y = -axis_y, axis_x
                if normal_y < 0.0 or (abs(normal_y) <= 1e-9 and normal_x > 0.0):
                    normal_x, normal_y = -normal_x, -normal_y
                normal_projections = element_coordinates @ np.asarray((normal_x, normal_y))
                normal_min = float(normal_projections.min())
                normal_max = float(normal_projections.max())
                normal_center = (normal_min + normal_max) / 2.0
                normal_offset = (normal_max - normal_min) / 2.0 + gap
                axis_projections = element_coordinates @ np.asarray((axis_x, axis_y))
                axis_center = (
                    float(axis_projections.min()) + float(axis_projections.max())
                ) / 2.0
                label_position = (
                    axis_center * axis_x + (normal_center + normal_offset) * normal_x,
                    axis_center * axis_y + (normal_center + normal_offset) * normal_y,
                )
        identification = {
            "kind": kind,
            "element": owner_name,
            "text": label,
            "text_lines": (
                [element_label, section_label]
                if stacked_text and section_label else [label]
            ),
            "text_runs": (
                [
                    [{"text": element_label, "role": "element"}],
                    [{"text": section_label, "role": "section"}],
                ]
                if stacked_text and section_label else [
                    [{"text": element_label, "role": "element"}]
                    + ([{"text": f" {section_label}", "role": "section"}] if section_label else [])
                ]
            ),
            "text_rotation_degrees": 0.0 if stacked_text else text_rotation,
            "projected_point": label_position,
            "layout_version": 3,
            "stacked_text": stacked_text,
            "show_identity": not bool(custom_name),
            "show_name": bool(custom_name),
            "show_section": bool(section_label),
        }
        view.setdefault("identifications", []).append(identification)
        self._update_project_identification_text(identification)
        self.project_sheet_workspace.update()
        self._store_detailing_state()
        self.history.append(
            "> <b>Identificador de elemento</b> <span style='color:#57606a'>"
            f"({escape(label)} identificado; clique no próximo elemento ou pressione Enter)</span>"
        )

    def _detailing_state_snapshot(self) -> dict:
        palette = self.project_sheets_palette
        model_key = id(self.model)

        def current_model_entries(attribute: str) -> dict:
            values = getattr(self, attribute, {})
            return {
                str(key[1]): copy.deepcopy(value)
                for key, value in values.items()
                if isinstance(key, tuple) and len(key) == 2 and key[0] == model_key
            }

        preferred = getattr(self, "_detailing_preferred_view_key", None)
        # Generated linework is replaced as a whole when a view is refreshed;
        # its segment and owner buffers are read-only between refreshes. Share
        # those large buffers with the stored state and copy the small mutable
        # annotations/settings, instead of deep-copying tens of thousands of
        # line segments every time a dimension or identifier is added.
        sheet_views = {
            sheet_name: [
                {
                    key: value if key in {"segments", "segment_owners"}
                    else copy.deepcopy(value)
                    for key, value in view.items()
                }
                if isinstance(view, dict) else copy.deepcopy(view)
                for view in views
            ]
            for sheet_name, views in palette._sheet_views.items()
        }
        return {
            "version": 1,
            "memorial_cover_settings": copy.deepcopy(self._memorial_cover_settings),
            "sheets": {
                "sheet_names": list(palette._sheet_names),
                "active_sheet": palette.sheet_selector.currentText(),
                "sheet_settings": copy.deepcopy(palette._sheet_settings),
                "project_settings": copy.deepcopy(palette._project_settings),
                "sheet_views": sheet_views,
                "sheet_texts": copy.deepcopy(palette._sheet_texts),
                "sheet_lines": copy.deepcopy(palette._sheet_lines),
            },
            "detail_views": {
                "names": current_model_entries("_detailing_view_names"),
                "settings": current_model_entries("_detailing_view_settings"),
                "custom_planes": copy.deepcopy(
                    getattr(self, "_detailing_custom_planes", {}).get(model_key, [])
                ),
                "preferred_view": (
                    preferred[1]
                    if isinstance(preferred, tuple) and len(preferred) == 2
                    and preferred[0] == model_key else None
                ),
            },
        }

    def _store_detailing_state(self) -> None:
        if not hasattr(self, "project_sheets_palette"):
            return
        state = self._detailing_state_snapshot()
        if state != self.model.detailing_data:
            self.model.detailing_data = state
            self.model.view_revision += 1

    def _restore_detailing_state(self) -> None:
        state = self.model.detailing_data if isinstance(self.model.detailing_data, dict) else {}
        self.project_sheets_palette.restore_detailing_state(state.get("sheets"))
        project_settings = self.project_sheets_palette._project_settings
        cover_settings = {
            "title": "Memorial de cálculo estrutural",
            "revision": "",
            "date": "",
            "work": str(project_settings.get("work", "")),
            "client": str(project_settings.get("client", "")),
            "model_mode": "analytic",
            "author": str(project_settings.get("responsible", "")),
            "crea": str(project_settings.get("crea", "")),
            "crea_state": str(project_settings.get("crea_state", "SP")),
        }
        saved_cover_settings = state.get("memorial_cover_settings", {})
        if isinstance(saved_cover_settings, dict):
            cover_settings.update(saved_cover_settings)
            try:
                mode_version = int(saved_cover_settings.get("model_mode_version", 0) or 0)
            except (TypeError, ValueError):
                mode_version = 0
            if mode_version < 1:
                # Older projects could have Executive saved as the initial
                # cover mode. Migrate once to the faster analytic default;
                # later explicit user choices are retained.
                cover_settings["model_mode"] = "analytic"
                cover_settings["model_mode_version"] = 1
        self._memorial_cover_settings = cover_settings
        detail_views = state.get("detail_views", {})
        if not isinstance(detail_views, dict):
            detail_views = {}
        model_key = id(self.model)
        self._detailing_view_names = {
            (model_key, str(key)): str(value)
            for key, value in detail_views.get("names", {}).items()
            if isinstance(key, str) and isinstance(value, str)
        }
        self._detailing_view_settings = {
            (model_key, str(key)): dict(value)
            for key, value in detail_views.get("settings", {}).items()
            if isinstance(key, str) and isinstance(value, dict)
        }
        custom_planes = detail_views.get("custom_planes", [])
        self._detailing_custom_planes = {
            model_key: [dict(item) for item in custom_planes if isinstance(item, dict)]
        }
        preferred = detail_views.get("preferred_view")
        self._detailing_preferred_view_key = (
            (model_key, preferred) if isinstance(preferred, str) else None
        )
        if self._upgrade_project_identification_layouts():
            self.project_sheet_workspace.update()
            self._store_detailing_state()

    def _upgrade_project_identification_layouts(self) -> bool:
        """Recompute label orientation for saved tags made before the layout rules."""
        changed = False
        for views in self.project_sheets_palette._sheet_views.values():
            for view in views:
                for identification in view.get("identifications", ()):
                    if not isinstance(identification, dict) or identification.get("layout_version", 0) >= 3:
                        continue
                    kind = str(identification.get("kind", ""))
                    element = str(identification.get("element", ""))
                    members = (
                        tuple(member for member in element.split("|") if member)
                        if kind == "bar_group" else (element,) if kind == "bar" else ()
                    )
                    bars = [self.model.bars[name] for name in members if name in self.model.bars]
                    if not bars:
                        text = str(identification.get("text", ""))
                        identification["text_runs"] = [[{"text": text, "role": "element"}]]
                        identification["layout_version"] = 3
                        changed = True
                        continue
                    if kind == "bar_group":
                        group = self.model.verification_group_for(bars[0].name)
                        element_label = (
                            str(group.get("name", "")).strip() or ", ".join(members)
                            if group else ", ".join(members)
                        )
                    else:
                        element_label = str(
                            self.model.verification_element_names.get(bars[0].name, "")
                        ).strip() or bars[0].name
                    section_labels = list(dict.fromkeys(
                        str(bar.profile or self.section_profiles.get(bar.name) or bar.section).strip()
                        for bar in bars
                        if str(bar.profile or self.section_profiles.get(bar.name) or bar.section).strip()
                    ))
                    section_label = " / ".join(section_labels)
                    owner_tokens = {f"bar:{bar.name}" for bar in bars}
                    points = [
                        point
                        for segment, owner in zip(
                            view.get("segments", ()), view.get("segment_owners", ()),
                        )
                        if str(owner) in owner_tokens
                        for point in segment
                    ]
                    if len(points) < 2:
                        text = str(identification.get("text", ""))
                        identification["text_runs"] = [[{"text": text, "role": "element"}]]
                        identification["layout_version"] = 3
                        changed = True
                        continue
                    coordinates = np.asarray(points, dtype=float)
                    minimum = coordinates.min(axis=0)
                    maximum = coordinates.max(axis=0)
                    axis_direction = None
                    projected_length = 0.0
                    world_length = 0.0
                    has_projection = isinstance(view.get("projection"), dict)
                    for bar in bars:
                        start_node = self.model.nodes.get(bar.start_node)
                        end_node = self.model.nodes.get(bar.end_node)
                        if start_node is None or end_node is None:
                            continue
                        start = (start_node.x, start_node.y, start_node.z)
                        end = (end_node.x, end_node.y, end_node.z)
                        world_length += math.dist(start, end)
                        if has_projection:
                            start_2d = self.project_sheet_workspace._project_world_point(view, start)
                            end_2d = self.project_sheet_workspace._project_world_point(view, end)
                            if start_2d is not None and end_2d is not None:
                                delta = (end_2d[0] - start_2d[0], end_2d[1] - start_2d[1])
                                projected_length += math.hypot(*delta)
                                if axis_direction is None:
                                    axis_direction = delta
                    if not has_projection:
                        centered = coordinates - coordinates.mean(axis=0)
                        _eigenvalues, eigenvectors = np.linalg.eigh(centered.T @ centered)
                        direction = eigenvectors[:, -1]
                        axis_direction = (float(direction[0]), float(direction[1]))
                        projected = centered @ direction
                        projected_length = float(projected.max() - projected.min())
                    stacked = (
                        world_length > 1e-12
                        and projected_length / world_length < math.sqrt(0.5)
                    )
                    rotation = 0.0
                    if axis_direction is not None and not stacked and math.hypot(*axis_direction) > 1e-12:
                        rotation = math.degrees(math.atan2(-axis_direction[1], axis_direction[0]))
                        if rotation > 90:
                            rotation -= 180
                        elif rotation < -90:
                            rotation += 180
                    label = f"{element_label} {section_label}".strip()
                    identification["text"] = label
                    identification["text_lines"] = (
                        [element_label, section_label] if stacked and section_label else [label]
                    )
                    identification["text_runs"] = (
                        [
                            [{"text": element_label, "role": "element"}],
                            [{"text": section_label, "role": "section"}],
                        ]
                        if stacked and section_label else [
                            [{"text": element_label, "role": "element"}]
                            + ([{"text": f" {section_label}", "role": "section"}] if section_label else [])
                        ]
                    )
                    identification["text_rotation_degrees"] = 0.0 if stacked else rotation
                    denominator = max(1.0, float(view.get("scale_denominator", 100.0)))
                    text_height = float(
                        self.project_sheets_palette._project_settings.get(
                            "view_element_text_height_mm", 3.0,
                        )
                    )
                    gap = (text_height + 2.0) * denominator / 1000.0
                    point = ((minimum[0] + maximum[0]) / 2, maximum[1] + gap)
                    if not stacked and axis_direction is not None and math.hypot(*axis_direction) > 1e-12:
                        axis_length = math.hypot(*axis_direction)
                        axis_x, axis_y = axis_direction[0] / axis_length, axis_direction[1] / axis_length
                        normal_x, normal_y = -axis_y, axis_x
                        if normal_y < 0 or (abs(normal_y) <= 1e-9 and normal_x > 0):
                            normal_x, normal_y = -normal_x, -normal_y
                        normal_values = coordinates @ np.asarray((normal_x, normal_y))
                        axis_values = coordinates @ np.asarray((axis_x, axis_y))
                        normal_center = (float(normal_values.min()) + float(normal_values.max())) / 2
                        axis_center = (float(axis_values.min()) + float(axis_values.max())) / 2
                        offset = (float(normal_values.max()) - float(normal_values.min())) / 2 + gap
                        point = (
                            axis_center * axis_x + (normal_center + offset) * normal_x,
                            axis_center * axis_y + (normal_center + offset) * normal_y,
                        )
                    identification["projected_point"] = point
                    identification["layout_version"] = 3
                    changed = True
        return changed

    def _set_model_display_name(self, name: str) -> None:
        self.scene.set_model_name(name)
        if hasattr(self, "project_sheet_workspace"):
            self.project_sheet_workspace.set_model_name(self.scene.model_name)
        self._update_verification_model_info()

    def confirm_remove_project_sheet(self, name: str) -> bool:
        dialog = RemoveProjectSheetDialog(name, self)
        dialog.move(self.geometry().center() - dialog.rect().center())
        return dialog.exec() == QDialog.DialogCode.Accepted

    def _manage_project_sheets_from_settings(self, operation: str, sheet_label: str) -> dict:
        palette = self.project_sheets_palette
        if sheet_label in palette._sheet_names:
            palette.sheet_selector.setCurrentText(sheet_label)
        if operation == "add":
            palette._add_sheet()
        elif operation == "remove":
            palette._remove_sheet()
        return {"names": list(palette._sheet_names), "settings": palette._sheet_settings,
                "active": palette.sheet_selector.currentText()}

    def open_project_sheet_settings(self) -> None:
        sheet_name = self.project_sheets_palette.sheet_selector.currentText()
        settings = self.project_sheets_palette._sheet_settings.get(sheet_name)
        if settings is None:
            settings = default_project_sheet_settings("")
        dialog = ProjectSheetSettingsDialog(
            sheet_name,
            settings,
            self.project_sheets_palette._project_settings,
            self.project_sheets_palette.sheet_selector.count(),
            self,
            rename_sheet_callback=self.project_sheets_palette._rename_sheet,
            sheet_settings=self.project_sheets_palette._sheet_settings,
            sheet_names=self.project_sheets_palette._sheet_names,
            manage_sheets_callback=self._manage_project_sheets_from_settings,
        )
        dialog.move(self.geometry().center() - dialog.rect().center())
        if (
            dialog.exec() == QDialog.DialogCode.Accepted
            and dialog.result_settings is not None
            and dialog.result_project_settings is not None
        ):
            self.project_sheets_palette._sheet_settings.update(dialog.result_sheet_settings or {})
            self.project_sheets_palette._project_settings = dialog.result_project_settings
            sheet_name = dialog._active_sheet_label
            if not sheet_name:
                self.project_sheets_palette._on_sheet_selected("")
                self._store_detailing_state()
                return
            self.project_sheet_workspace.set_sheet_settings(
                sheet_name,
                self.project_sheets_palette._sheet_settings[sheet_name],
                self.project_sheets_palette._project_settings,
                len(self.project_sheets_palette._sheet_names),
            )
            self.project_sheets_palette.reorder_sheet(
                sheet_name, dialog.result_settings.get("sheet_number", "01"),
            )

    def open_memorial_settings(self) -> None:
        palette = self.project_sheets_palette
        dialog = MemorialSettingsDialog(
            palette._project_settings, self._memorial_cover_settings, self, model=self.model,
        )
        dialog.move(self.geometry().center() - dialog.rect().center())
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.result_project_settings is None:
            return
        project_settings_changed = dialog.result_project_settings != palette._project_settings
        cover_settings_changed = bool(dialog.cover_settings_changed)
        palette._project_settings = dialog.result_project_settings
        self._memorial_cover_settings = dialog.result_cover_settings or self._memorial_cover_settings
        sheet_name = palette.sheet_selector.currentText()
        if sheet_name and sheet_name in palette._sheet_settings:
            self.project_sheet_workspace.set_sheet_settings(
                sheet_name,
                palette._sheet_settings[sheet_name],
                palette._project_settings,
                len(palette._sheet_names),
            )
        self._store_detailing_state()
        if (
            (cover_settings_changed or project_settings_changed)
            and self.palette.active_group == "Memorial"
            and self._verification_memorial_mode
        ):
            self._ensure_structure_report_preview()

    def open_detailing_views(self) -> None:
        if self._detailing_views_dialog_open:
            return
        self._detailing_views_dialog_open = True
        dialog = None
        cancel_action = getattr(self, "_cancel_placement_action", None)
        cancel_action_was_enabled = cancel_action.isEnabled() if cancel_action is not None else None
        try:
            if cancel_action is not None:
                cancel_action.setEnabled(False)
            dialog = DetailingViewsDialog(self)
            self._detailing_views_dialog = dialog
            dialog._add_plane_requested = False
            dialog._add_view_requested = False
            dialog.move(self.geometry().center() - dialog.rect().center())
            dialog.exec()
            add_plane_requested = dialog._add_plane_requested
            add_view_requested = dialog._add_view_requested
            requested_sheet_view = dialog._requested_sheet_view
        finally:
            self._detailing_views_dialog_open = False
            self._detailing_views_dialog = None
            if dialog is not None:
                dialog._preview.shutdown()
                dialog.deleteLater()
            if cancel_action is not None:
                cancel_action.setEnabled(cancel_action_was_enabled)
        self._store_detailing_state()
        if add_view_requested and requested_sheet_view is not None:
            self.project_sheets_palette.add_view_to_active_sheet(requested_sheet_view)
        elif add_plane_requested:
            self._detail_plane_return_to_project = self._detailing_project_mode
            if self._detail_plane_return_to_project:
                self.detailing_mode_palette._buttons[0].click()
            self._start_detail_plane_placement()

    def open_component_details(self) -> None:
        if getattr(self, "_component_details_dialog_open", False):
            return
        self._component_details_dialog_open = True
        dialog = None
        cancel_action = getattr(self, "_cancel_placement_action", None)
        cancel_action_was_enabled = cancel_action.isEnabled() if cancel_action is not None else None
        try:
            if cancel_action is not None:
                cancel_action.setEnabled(False)
            dialog = ComponentDetailsDialog(self)
            dialog.move(self.geometry().center() - dialog.rect().center())
            if dialog.exec() == QDialog.DialogCode.Accepted and dialog.result_views:
                palette = self.project_sheets_palette
                sheet_name = palette.sheet_selector.currentText()
                if sheet_name:
                    sheet_views = palette._sheet_views.setdefault(sheet_name, [])
                    sheet_views.extend(dialog.result_views)
                    self.project_sheet_workspace.set_sheet_views(sheet_views)
                    self.project_sheet_workspace.select_view(len(sheet_views) - 1)
                    self._store_detailing_state()
        finally:
            self._component_details_dialog_open = False
            if dialog is not None:
                dialog.deleteLater()
            if cancel_action is not None:
                cancel_action.setEnabled(cancel_action_was_enabled)

    def apply_selected_project_sheet_view_settings(self, settings: dict) -> None:
        if not self._detailing_project_mode or not isinstance(settings, dict):
            return
        index = self.project_sheet_workspace._selected_view_index
        views = self.project_sheet_workspace._sheet_views
        if index is None or not 0 <= index < len(views):
            return
        view = views[index]
        projection = view.get("projection")
        if not isinstance(projection, dict):
            return
        updated_projection = {**projection, **settings}
        self._transform_projected_view_annotations(view, projection, updated_projection)
        projection.update(settings)
        view["model_revision"] = None
        self.project_sheet_view_panel.show_for(view)
        sheet_name = self.project_sheets_palette.sheet_selector.currentText()
        hidden_owners = tuple(sorted({
            str(owner) for owner in view.get("hidden_owners", ())
        }))
        self._queue_sheet_linework_upgrade([(
            sheet_name,
            view,
            copy.deepcopy(projection),
            bool(view.get("segments")),
            hidden_owners,
        )])
        self._store_detailing_state()

    @staticmethod
    def _projected_view_axes(projection: dict) -> tuple[np.ndarray, np.ndarray] | None:
        plane = str(projection.get("plane", ""))
        if plane == "custom":
            try:
                points = np.asarray(projection.get("coordinate"), dtype=float)
                if points.shape != (3, 3):
                    return None
                origin = points[0]
                right = points[1] - origin
                right_length = float(np.linalg.norm(right))
                if right_length <= 1e-12:
                    return None
                right /= right_length
                normal = np.cross(right, points[2] - origin)
                normal_length = float(np.linalg.norm(normal))
                if normal_length <= 1e-12:
                    return None
                normal /= normal_length
                base_up = np.cross(normal, right)
            except (TypeError, ValueError):
                return None
        elif plane in DetailingViewPreview._isometric_directions:
            normal = np.asarray(DetailingViewPreview._isometric_directions[plane], dtype=float)
            normal /= np.linalg.norm(normal)
            base_up = np.asarray((0.0, 0.0, 1.0), dtype=float)
            base_up -= np.dot(base_up, normal) * normal
            length = float(np.linalg.norm(base_up))
            if length <= 1e-12:
                return None
            base_up /= length
        else:
            plane_data = DetailingViewPreview._plane_data.get(plane)
            if plane_data is None:
                return None
            normal = np.asarray(plane_data[0], dtype=float)
            base_up = np.asarray(plane_data[2], dtype=float)

        if projection.get("orientation") == "Inferior para superior":
            camera_direction = -normal
        else:
            camera_direction = normal
        view_direction = -camera_direction
        angle = math.radians(-float(projection.get("rotation_degrees", 0.0)))
        rotated_up = (
            base_up * math.cos(angle)
            + np.cross(view_direction, base_up) * math.sin(angle)
            + view_direction * np.dot(view_direction, base_up) * (1.0 - math.cos(angle))
        )
        right_axis = np.cross(view_direction, rotated_up)
        right_length = float(np.linalg.norm(right_axis))
        up_length = float(np.linalg.norm(rotated_up))
        if right_length <= 1e-12 or up_length <= 1e-12:
            return None
        return right_axis / right_length, rotated_up / up_length

    @classmethod
    def _transform_projected_view_annotations(
        cls, view: dict, old_projection: dict, new_projection: dict,
    ) -> None:
        old_axes = cls._projected_view_axes(old_projection)
        new_axes = cls._projected_view_axes(new_projection)
        if old_axes is None or new_axes is None:
            return
        old_right, old_up = old_axes
        new_right, new_up = new_axes
        transform = np.asarray((
            (np.dot(new_right, old_right), np.dot(new_right, old_up)),
            (np.dot(new_up, old_right), np.dot(new_up, old_up)),
        ), dtype=float)
        if np.allclose(transform, np.eye(2), rtol=0.0, atol=1e-10):
            return

        def point(value):
            try:
                result = transform @ np.asarray(value, dtype=float)
                if result.shape != (2,):
                    return value
                return tuple(float(component) for component in result)
            except (TypeError, ValueError):
                return value

        for dimension in view.get("dimensions", ()):
            if not isinstance(dimension, dict):
                continue
            old_start = dimension.get("start")
            old_end = dimension.get("end")
            axis = dimension.get("orthogonal_axis")
            direction = None
            if axis in {"x", "y"}:
                try:
                    delta = np.asarray(old_end, dtype=float) - np.asarray(old_start, dtype=float)
                    direction = np.asarray((delta[0], 0.0) if axis == "x" else (0.0, delta[1]))
                except (TypeError, ValueError, IndexError):
                    direction = None
            if old_start is not None:
                dimension["start"] = point(old_start)
            if old_end is not None:
                dimension["end"] = point(old_end)
            if dimension.get("offset") is not None:
                dimension["offset"] = point(dimension["offset"])
            if direction is not None:
                transformed_direction = transform @ direction
                dimension["orthogonal_axis"] = (
                    "x" if abs(transformed_direction[0]) >= abs(transformed_direction[1]) else "y"
                )
        for identification in view.get("identifications", ()):
            if not isinstance(identification, dict):
                continue
            if identification.get("projected_point") is not None:
                identification["projected_point"] = point(identification["projected_point"])
        for detail_identifier in view.get("detail_identifiers", ()):
            if not isinstance(detail_identifier, dict):
                continue
            for key in ("center", "label_position"):
                if detail_identifier.get(key) is not None:
                    detail_identifier[key] = point(detail_identifier[key])
        for section in view.get("sections", ()):
            if not isinstance(section, dict):
                continue
            for key in ("start", "end"):
                if section.get(key) is not None:
                    section[key] = point(section[key])

    def _detailing_group_member_names(self, member_name: str) -> tuple[str, ...]:
        """Expand a picked bar to its group only while detailing is active."""
        group = (
            self.model.verification_group_for(member_name)
            if self.palette.active_group == "Detalhamento" else None
        )
        if group is not None:
            return tuple(name for name in group["members"] if name in self.model.bars)
        return (member_name,) if member_name in self.model.bars else ()

    def start_member_endpoint_alignment(self) -> None:
        """Start the two-step command for aligning a bar end or plate edge to a face."""
        if self._command_mode is not None:
            self.cancel_member_placement()
        self.command_session.cancel()
        self.scene.set_member_placement_mode(False)
        self._endpoint_alignment_source = None
        if not self.scene._solid_members_visible:
            self._apply_mcp_view_change("solid_members_visible", True)
        self.clear_selection()
        self.properties.close_color_palette()
        self.properties.hide()
        self.close_section_panel()
        self.close_displacement_panel()
        self.axes_panel.hide()
        self.reference_panel.hide()
        self._command_mode = "endpoint_alignment_bar_selection"
        self.scene.set_node_component_pick_through(True)
        self.scene.set_endpoint_alignment_target(None)
        self.history.append(
            "> <b>Alinhar extremidade</b> "
            "<span style='color:#57606a'>(Selecione a barra ou placa que será ajustada; Esc cancela)</span>"
        )
        self.scene.plotter.setFocus()

    def start_detail_subtraction(self) -> None:
        """Start a target-then-cutter detailing subtraction command."""
        if self._command_mode is not None:
            self.cancel_member_placement()
        self.command_session.cancel()
        self.scene.set_member_placement_mode(False)
        self._detail_subtraction_target = None
        if not self.scene._solid_members_visible:
            self._apply_mcp_view_change("solid_members_visible", True)
        self.clear_selection()
        self.properties.close_color_palette()
        self.properties.hide()
        self.close_section_panel()
        self.close_displacement_panel()
        self.axes_panel.hide()
        self.reference_panel.hide()
        self._command_mode = "detail_subtraction_target_selection"
        self.scene.set_node_component_pick_through(True)
        self.history.append(
            "> <b>Subtrair trecho</b> "
            "<span style='color:#57606a'>(Selecione a barra ou placa que será cortada; Esc cancela)</span>"
        )
        self.scene.plotter.setFocus()

    def start_detail_end_cut(self) -> None:
        """Start a bar selection followed by a reference face for an end cut."""
        if self._command_mode is not None:
            self.cancel_member_placement()
        self.command_session.cancel()
        self.scene.set_member_placement_mode(False)
        self._detail_end_cut_target = None
        self._detail_end_cut_reference_faces = []
        if not self.scene._solid_members_visible:
            self._apply_mcp_view_change("solid_members_visible", True)
        self.clear_selection()
        self.properties.close_color_palette()
        self.properties.hide()
        self.close_section_panel()
        self.close_displacement_panel()
        self.axes_panel.hide()
        self.reference_panel.hide()
        self._command_mode = "detail_end_cut_target_selection"
        self.scene.set_node_component_pick_through(True)
        self.scene.set_detail_end_cut_target(None)
        self.history.append(
            "> <b>Subtrair extremidade</b> "
            "<span style='color:#57606a'>(Selecione a barra; depois escolha uma face, "
            "use Ctrl+clique para adicionar outras e pressione Enter para aplicar; Esc cancela)</span>"
        )
        self.scene.plotter.setFocus()

    def _apply_detail_end_cut_face(self, hit: object, add_face: bool = False) -> None:
        """Collect reference faces; Ctrl-click adds to the pending intersection."""
        if self._command_mode != "detail_end_cut_face_selection":
            return
        try:
            face_kind, face_name, cell_id, face_point, face_normal = hit
            face_point = np.asarray(face_point, dtype=float)
            face_normal = np.asarray(face_normal, dtype=float)
        except (TypeError, ValueError):
            return
        target_name = self._detail_end_cut_target
        if target_name not in self.model.bars:
            return
        if face_kind not in {"bar", "plate", "component"}:
            self.history.append(
                "> <b>Subtrair extremidade</b> "
                "<span style='color:#8c959f'>(Selecione uma face de barra, placa, chapa de base ou degrau)</span>"
            )
            return
        if face_kind == "bar" and face_name == target_name:
            self.history.append(
                "> <b>Subtrair extremidade</b> "
                "<span style='color:#8c959f'>(Selecione a face de outro elemento como referência)</span>"
            )
            return
        normal_length = float(np.linalg.norm(face_normal))
        if normal_length <= 1e-12 or not np.isfinite(face_point).all():
            return
        face_normal /= normal_length
        selected_face = (
            str(face_kind), str(face_name), int(cell_id),
            tuple(float(value) for value in face_point),
            tuple(float(value) for value in face_normal),
        )
        if add_face:
            if selected_face not in self._detail_end_cut_reference_faces:
                self._detail_end_cut_reference_faces.append(selected_face)
        else:
            # A plain click starts a new face selection; Ctrl-click extends it.
            self._detail_end_cut_reference_faces = [selected_face]
        count = len(self._detail_end_cut_reference_faces)
        self.history.append(
            "> <b>Subtrair extremidade</b> <span style='color:#57606a'>"
            f"({count} face{'s' if count != 1 else ''} selecionada{'s' if count != 1 else ''}; "
            "Ctrl+clique adiciona faces; pressione Enter para aplicar)</span>"
        )

    @staticmethod
    def _detail_end_cut_face_label(face) -> str:
        kind, name = face[0], face[1]
        if kind == "bar":
            return f"Barra {name}"
        if kind == "plate":
            return f"Placa {name}"
        return f"Chapa de base/topo no nó {name}"

    def _commit_detail_end_cut_faces(self) -> None:
        """Apply one face plane or the intersection of the selected face planes."""
        target_name = self._detail_end_cut_target
        faces = tuple(self._detail_end_cut_reference_faces)
        if target_name not in self.model.bars or not faces:
            self.history.append(
                "> <b>Subtrair extremidade</b> "
                "<span style='color:#8c959f'>(Selecione pelo menos uma face e pressione Enter)</span>"
            )
            return
        member = self.model.bars[target_name]
        start_node = self.model.nodes[member.start_node]
        end_node = self.model.nodes[member.end_node]
        basis = LocalAxesRenderer.basis(start_node, end_node, rotation=member.rotation)
        if basis is None:
            return
        start = np.asarray((start_node.x, start_node.y, start_node.z), dtype=float)
        end = np.asarray((end_node.x, end_node.y, end_node.z), dtype=float)
        section_offset = LocalAxesRenderer.section_offset(member, start_node, end_node)
        rendered_start = start - basis[0] * float(member.solid_face_offsets[0]) + section_offset
        rendered_end = end + basis[0] * float(member.solid_face_offsets[1]) + section_offset
        face_points = np.asarray([face[3] for face in faces], dtype=float)
        face_normals = np.asarray([face[4] for face in faces], dtype=float)
        axis_direction = np.asarray(basis[0], dtype=float)
        removal_planes = ()

        if len(faces) == 1:
            face_point, face_normal = face_points[0], face_normals[0]
            signed_distances = (
                float(np.dot(rendered_start - face_point, face_normal)),
                float(np.dot(rendered_end - face_point, face_normal)),
            )
            if signed_distances[0] * signed_distances[1] > 1e-10:
                self.history.append(
                    "> <b>Subtrair extremidade</b> "
                    "<span style='color:#8c959f'>(A face de referência não cruza a barra)</span>"
                )
                return
            endpoint_index = min(range(2), key=lambda index: abs(signed_distances[index]))
            side = signed_distances[endpoint_index]
            if abs(side) <= 1e-8:
                outward = -axis_direction if endpoint_index == 0 else axis_direction
                side = float(np.dot(outward, face_normal))
            if abs(side) <= 1e-8:
                self.history.append(
                    "> <b>Subtrair extremidade</b> "
                    "<span style='color:#8c959f'>(Não foi possível identificar o lado da extremidade; "
                    "selecione outra face)</span>"
                )
                return
            cut_point = face_point
            removal_normal = face_normal if side > 0.0 else -face_normal
        else:
            # Find the common line/point of the selected infinite face planes.
            offsets = np.einsum("ij,ij->i", face_normals, face_points)
            intersection_point, _, rank, _ = np.linalg.lstsq(
                face_normals, offsets, rcond=None,
            )
            _, _, right_vectors = np.linalg.svd(face_normals, full_matrices=True)
            residual = np.abs(face_normals @ intersection_point - offsets)
            scale = max(1.0, float(np.linalg.norm(rendered_end - rendered_start)))
            if rank < 2 or float(np.max(residual, initial=0.0)) > scale * 1e-6:
                self.history.append(
                    "> <b>Subtrair extremidade</b> "
                    "<span style='color:#8c959f'>(As faces selecionadas não formam uma interseção comum)</span>"
                )
                return
            axis_length = float(np.linalg.norm(rendered_end - rendered_start))
            if axis_length <= 1e-12:
                return
            axis_direction = (rendered_end - rendered_start) / axis_length
            if rank == 2:
                line_direction = right_vectors[-1]
                line_direction /= max(float(np.linalg.norm(line_direction)), 1e-12)
                # Closest approach between the face-intersection line and the
                # target member axis gives the station at which to cut.
                parameters, *_ = np.linalg.lstsq(
                    np.column_stack((line_direction, -axis_direction)),
                    rendered_start - intersection_point,
                    rcond=None,
                )
                axis_parameter = float(parameters[1])
            else:
                axis_parameter = float(np.dot(intersection_point - rendered_start, axis_direction))
            tolerance = max(1e-8, axis_length * 1e-7)
            if axis_parameter < -tolerance or axis_parameter > axis_length + tolerance:
                self.history.append(
                    "> <b>Subtrair extremidade</b> "
                    "<span style='color:#8c959f'>(A interseção das faces está fora da barra)</span>"
                )
                return
            axis_parameter = min(axis_length, max(0.0, axis_parameter))
            cut_point = rendered_start + axis_direction * axis_parameter
            removing_start = axis_parameter <= axis_length / 2
            removal_normal = -axis_direction if removing_start else axis_direction
            selected_end = rendered_start if removing_start else rendered_end
            removal_planes_list = []
            for plane_point, plane_normal in zip(face_points, face_normals):
                side = float(np.dot(selected_end - plane_point, plane_normal))
                if abs(side) <= 1e-8:
                    outward = -axis_direction if removing_start else axis_direction
                    side = float(np.dot(outward, plane_normal))
                oriented_normal = plane_normal if side >= 0.0 else -plane_normal
                removal_planes_list.append((
                    tuple(float(value) for value in plane_point),
                    tuple(float(value) for value in oriented_normal),
                ))
            removal_planes = tuple(removal_planes_list)

        labels = tuple(dict.fromkeys(self._detail_end_cut_face_label(face) for face in faces))
        reference_label = labels[0] if len(labels) == 1 else "Interseção das faces: " + ", ".join(labels)
        cut_id = str(uuid.uuid4())
        try:
            self.model.add_detail_end_cut(
                target_name, cut_id, cut_point, removal_normal, reference_label,
                planes=removal_planes,
            )
        except ValueError as error:
            self.history.append(
                f"> <b>Subtrair extremidade</b> <span style='color:#8c959f'>({escape(str(error))})</span>"
            )
            return
        self.refresh_scene()
        cut_reference = ("end_cut", cut_id)
        if ("bar", target_name, *cut_reference) in self.scene._detail_subtraction_failures:
            member = self.model.bars[target_name]
            self.model.update_detail_end_cuts(
                target_name,
                tuple(cut for cut in member.detail_end_cuts if cut.identifier != cut_id),
            )
            self.refresh_scene()
            self.history.append(
                "> <b>Subtrair extremidade</b> "
                "<span style='color:#8c959f'>(Não foi possível gerar um corte válido; "
                "a geometria original foi preservada)</span>"
            )
            self.scene.plotter.setFocus()
            return
        self._detail_end_cut_target = None
        self._detail_end_cut_reference_faces = []
        self._command_mode = "detail_end_cut_target_selection"
        self.scene.set_detail_end_cut_target(None)
        self.clear_selection()
        self.history.append(
            "> <b>Subtrair extremidade</b> <span style='color:#57606a'>"
            f"(Extremidade de {escape(target_name)} cortada por {escape(reference_label)}; "
            "selecione outra barra ou pressione Esc)</span>"
        )
        self.scene.plotter.setFocus()

    def start_face_alignment(self) -> None:
        """Start a two-step command to align one picked face with another."""
        if self._command_mode is not None:
            self.cancel_member_placement()
        self.command_session.cancel()
        self.scene.set_member_placement_mode(False)
        self._face_alignment_source = None
        self._face_alignment_source_hit = None
        if not self.scene._solid_members_visible:
            self._apply_mcp_view_change("solid_members_visible", True)
        self.clear_selection()
        self.properties.close_color_palette()
        self.properties.hide()
        self.close_section_panel()
        self.close_displacement_panel()
        self.axes_panel.hide()
        self.reference_panel.hide()
        self._command_mode = "face_alignment_source_selection"
        self.scene.set_node_component_pick_through(False)
        self.scene.set_face_alignment_mode(True)
        self.history.append(
            "> <b>Alinhar faces</b> "
            "<span style='color:#57606a'>(Selecione a face que será movida; Esc cancela)</span>"
        )
        self.scene.plotter.setFocus()

    def _align_element_face_to_reference(self, hit: object) -> None:
        """Use two picked faces to translate a bar or plate onto its reference plane."""
        try:
            target_kind, target_name, _cell_id, target_point, target_normal = hit
            target_point = np.asarray(target_point, dtype=float)
            target_normal = np.asarray(target_normal, dtype=float)
        except (TypeError, ValueError):
            return
        if self._command_mode == "face_alignment_source_selection":
            if target_kind not in {"bar", "plate"}:
                self.history.append(
                    "> <b>Alinhar faces</b> "
                    "<span style='color:#8c959f'>(Selecione uma face de barra ou placa que será movida)</span>"
                )
                return
            self._face_alignment_source = (target_kind, target_name)
            self._face_alignment_source_hit = (
                target_kind, target_name, _cell_id, target_point.copy(), target_normal.copy(),
            )
            self._command_mode = "face_alignment_reference_selection"
            self.scene.set_face_alignment_mode(True, self._face_alignment_source)
            self.history.append(
                "> <b>Alinhar faces</b> "
                "<span style='color:#57606a'>(Selecione a face que servirá como referência; Esc cancela)</span>"
            )
            self.scene.plotter.setFocus()
            return
        if self._command_mode != "face_alignment_reference_selection":
            return
        source = self._face_alignment_source
        source_hit = self._face_alignment_source_hit
        if source is None or source_hit is None:
            return
        source_kind, source_name = source
        if target_kind not in {"bar", "plate", "component"}:
            return
        if (target_kind, target_name) == source:
            self.history.append(
                "> <b>Alinhar faces</b> "
                "<span style='color:#8c959f'>(Escolha uma face de outro elemento como referência)</span>"
            )
            return
        _source_kind, _source_name, source_cell, source_point, source_normal = source_hit
        source_point = np.asarray(source_point, dtype=float)
        source_normal = np.asarray(source_normal, dtype=float)
        normal_length = float(np.linalg.norm(target_normal))
        source_normal_length = float(np.linalg.norm(source_normal))
        if (
            normal_length <= 1e-12 or source_normal_length <= 1e-12
            or not np.isfinite(target_point).all() or not np.isfinite(source_point).all()
        ):
            return
        target_normal /= normal_length
        source_normal /= source_normal_length
        if source_kind == "plate" and source_cell >= 2:
            try:
                edge_name, offset_mm, angle_degrees = self._plate_edge_alignment_values(
                    self.model.plates[source_name], source_cell - 2,
                    target_point, target_normal,
                )
                plate = self.model.plates[source_name]
                saved = {
                    name: (offset, angle)
                    for name, offset, angle in plate.edge_positioning
                }
                saved[edge_name] = (offset_mm, angle_degrees)
                edge_values = tuple((name, *value) for name, value in saved.items())
                self.model_service.update_plate_edge_positioning(source_name, edge_values)
                self.scene.update_plate_rendering(source_name)
            except (KeyError, ValueError) as error:
                self.history.append(
                    f"> <b>Alinhar faces</b> <span style='color:#8c959f'>({escape(str(error))})</span>"
                )
                return
            self._face_alignment_source = None
            self._face_alignment_source_hit = None
            self._command_mode = "face_alignment_source_selection"
            self.scene.set_face_alignment_mode(True)
            self.clear_selection()
            self.history.append(
                "> <b>Alinhar faces</b> "
                f"<span style='color:#57606a'>(Face da aresta {escape(edge_name)} alinhada por "
                f"YZ = {offset_mm:.2f} mm e α = {angle_degrees:.2f}°. "
                "Selecione outra face para continuar; Esc encerra)</span>"
            )
            self.scene.plotter.setFocus()
            return
        if abs(float(np.dot(source_normal, target_normal))) < 1.0 - 1e-6:
            self.history.append(
                "> <b>Alinhar faces</b> "
                "<span style='color:#8c959f'>(As faces selecionadas precisam ser paralelas)</span>"
            )
            return
        gap = float(np.dot(target_normal, source_point - target_point))
        translation = -gap * target_normal
        source_names = (
            self._detailing_group_member_names(source_name)
            if source_kind == "bar" else (source_name,)
        )
        try:
            if source_kind == "plate":
                plate = self.model.plates[source_name]
                points = np.asarray(plate.contour, dtype=float)
                _, _, basis = np.linalg.svd(points - points[0], full_matrices=False)
                plate_normal = basis[-1]
                if plate_normal[np.argmax(np.abs(plate_normal))] < 0:
                    plate_normal = -plate_normal
                if abs(float(np.dot(plate_normal, target_normal))) < 1.0 - 1e-6:
                    raise ValueError("A placa só pode ser movida perpendicularmente ao seu plano.")
                displacement = plate.positioning_displacement + float(np.dot(translation, plate_normal))
                self.model_service.update_plate_positioning_displacement(source_name, displacement)
                self.scene.update_plate_rendering(source_name)
                self.properties.update_positioning_status(source_name)
            elif source_kind == "bar":
                self._translate_bar_positioning(source_names, translation)
                for name in source_names:
                    self.refresh_member_positioning(name)
                    self.properties.update_positioning_status(name)
            else:
                raise ValueError("Alinhar faces funciona com barras e placas.")
        except (KeyError, ValueError) as error:
            self.history.append(
                f"> <b>Alinhar faces</b> <span style='color:#8c959f'>({escape(str(error))})</span>"
            )
            return

        distance_mm = abs(gap) * 1000.0
        self._face_alignment_source = None
        self._face_alignment_source_hit = None
        self._command_mode = "face_alignment_source_selection"
        self.scene.set_face_alignment_mode(True)
        self.clear_selection()
        self.history.append(
            "> <b>Alinhar faces</b> "
            f"<span style='color:#57606a'>(Faces alinhadas; deslocamento de {distance_mm:.2f} mm. "
            "Selecione outra face para continuar; Esc encerra)</span>"
        )
        self.scene.plotter.setFocus()

    def _plate_support_for_edge(self, plate, edge_index: int) -> str | None:
        points = np.asarray(plate.contour, dtype=float)
        if edge_index < 0 or edge_index >= len(points):
            return None
        edge = points[[edge_index, (edge_index + 1) % len(points)]]
        for kind, name in plate.supports:
            member = (
                self.model.bars.get(name) if kind == "bar"
                else self.model.rigid_bars.get(name)
            )
            if member is None:
                continue
            start_node = self.model.nodes[member.start_node]
            end_node = self.model.nodes[member.end_node]
            endpoints = np.asarray((
                (start_node.x, start_node.y, start_node.z),
                (end_node.x, end_node.y, end_node.z),
            ), dtype=float)
            direct = max(np.linalg.norm(endpoints[0] - edge[0]),
                         np.linalg.norm(endpoints[1] - edge[1]))
            reverse = max(np.linalg.norm(endpoints[0] - edge[1]),
                          np.linalg.norm(endpoints[1] - edge[0]))
            if min(direct, reverse) <= 1e-7:
                return name
        return None

    def _plate_positioning_edge_name(self, plate, edge_index: int) -> str:
        """Identify a contour edge even when it has no associated member."""
        return self._plate_support_for_edge(plate, edge_index) or f"Aresta {edge_index + 1}"

    def _plate_edge_alignment_values(
        self, plate, edge_index: int, target_point: np.ndarray, target_normal: np.ndarray,
    ) -> tuple[str, float, float]:
        """Solve the stored edge offset and inclination for a picked reference plane."""
        points = np.asarray(plate.contour, dtype=float)
        if edge_index < 0 or edge_index >= len(points):
            raise ValueError("A face selecionada não corresponde a uma aresta da placa.")
        edge = points[[edge_index, (edge_index + 1) % len(points)]]
        edge_name = self._plate_positioning_edge_name(plate, edge_index)

        centered = points - points[0]
        _u, singular, basis = np.linalg.svd(centered, full_matrices=False)
        if len(singular) < 2 or singular[1] <= 1e-12:
            raise ValueError("Não foi possível calcular o plano da placa.")
        normal = basis[-1]
        if normal[np.argmax(np.abs(normal))] < 0:
            normal = -normal
        tangent = edge[1] - edge[0]
        tangent_length = float(np.linalg.norm(tangent))
        if tangent_length <= 1e-12:
            raise ValueError("A aresta da placa possui comprimento nulo.")
        tangent /= tangent_length
        axis_u = points[1] - points[0]
        axis_u /= max(float(np.linalg.norm(axis_u)), 1e-12)
        axis_v = np.cross(normal, axis_u)
        local = np.column_stack((centered @ axis_u, centered @ axis_v))
        signed_area = 0.5 * float(np.sum(
            local[:, 0] * np.roll(local[:, 1], -1)
            - local[:, 1] * np.roll(local[:, 0], -1)
        ))
        winding = 1.0 if signed_area >= 0 else -1.0
        inward = winding * np.cross(normal, tangent)
        target_normal = target_normal / max(float(np.linalg.norm(target_normal)), 1e-12)
        if abs(float(np.dot(target_normal, tangent))) > 1e-5:
            raise ValueError("A face de referência precisa ser paralela à aresta da placa.")
        if float(np.dot(target_normal, inward)) > 0:
            target_normal = -target_normal
        angle = math.degrees(math.atan2(
            float(np.dot(target_normal, normal)),
            -float(np.dot(target_normal, inward)),
        ))
        limit = self.solid_face_angle_limit_degrees
        if abs(angle) > limit + 1e-9:
            raise ValueError(f"A inclinação excede o limite de {limit:.1f}°.")
        cosine = math.cos(math.radians(angle))
        if abs(cosine) <= 1e-8:
            raise ValueError("A inclinação da face é muito próxima de 90°.")
        base_point = edge[0] + normal * float(plate.positioning_displacement)
        geometric_offset = -float(
            np.dot(target_normal, target_point - base_point)
        ) / cosine
        # The UI convention is positive outward, opposite the inward line offset.
        offset_mm = -geometric_offset * 1000.0
        return edge_name, offset_mm, angle

    def _plate_edge_offset_to_face(
        self, plate, target_point: np.ndarray, target_normal: np.ndarray,
    ) -> tuple[str, float]:
        """Find the nearest plate edge parallel to a picked face and solve YZ."""
        points = np.asarray(plate.contour, dtype=float)
        if len(points) < 3:
            raise ValueError("A placa não possui arestas suficientes para alinhamento.")
        centered = points - points[0]
        _u, singular, basis = np.linalg.svd(centered, full_matrices=False)
        if len(singular) < 2 or singular[1] <= 1e-12:
            raise ValueError("Não foi possível calcular o plano da placa.")
        plate_normal = basis[-1]
        if plate_normal[np.argmax(np.abs(plate_normal))] < 0:
            plate_normal = -plate_normal
        axis_u = points[1] - points[0]
        axis_u_length = float(np.linalg.norm(axis_u))
        if axis_u_length <= 1e-12:
            raise ValueError("A placa possui uma aresta de comprimento nulo.")
        axis_u /= axis_u_length
        axis_v = np.cross(plate_normal, axis_u)
        local = np.column_stack((centered @ axis_u, centered @ axis_v))
        signed_area = 0.5 * float(np.sum(
            local[:, 0] * np.roll(local[:, 1], -1)
            - local[:, 1] * np.roll(local[:, 0], -1)
        ))
        winding = 1.0 if signed_area >= 0 else -1.0
        target_normal = np.asarray(target_normal, dtype=float)
        target_length = float(np.linalg.norm(target_normal))
        if target_length <= 1e-12:
            raise ValueError("Não foi possível calcular a normal da face selecionada.")
        target_normal = target_normal / target_length
        target_point = np.asarray(target_point, dtype=float)
        if not np.isfinite(target_point).all() or not np.isfinite(target_normal).all():
            raise ValueError("A face selecionada possui uma geometria inválida.")

        candidates = []
        for edge_index in range(len(points)):
            edge = points[[edge_index, (edge_index + 1) % len(points)]]
            tangent = edge[1] - edge[0]
            edge_length = float(np.linalg.norm(tangent))
            if edge_length <= 1e-12 or abs(float(np.dot(target_normal, tangent / edge_length))) > 1e-5:
                continue
            edge_name = self._plate_positioning_edge_name(plate, edge_index)
            inward = winding * np.cross(plate_normal, tangent / edge_length)
            normal_component = float(np.dot(target_normal, inward))
            if abs(normal_component) <= 1e-8:
                continue
            midpoint = 0.5 * (edge[0] + edge[1])
            base_point = midpoint + plate_normal * float(plate.positioning_displacement)
            signed_distance = float(np.dot(target_normal, base_point - target_point))
            # The mesh applies inward * (-YZ), so solve the target plane using
            # target_normal · (base - target) = YZ * target_normal · inward.
            offset_mm = signed_distance / normal_component * 1000.0
            candidates.append((abs(signed_distance), edge_index, edge_name, offset_mm))
        if not candidates:
            raise ValueError("A face selecionada não é paralela a uma aresta da placa.")
        _distance, _edge_index, edge_name, offset_mm = min(candidates)
        return edge_name, offset_mm

    def _align_plate_endpoint_to_face(
        self, plate_name: str, target_point: np.ndarray, target_normal: np.ndarray,
    ) -> None:
        plate = self.model.plates.get(plate_name)
        if plate is None:
            return
        try:
            edge_name, offset_mm = self._plate_edge_offset_to_face(
                plate, target_point, target_normal,
            )
            saved = {
                name: (float(offset), float(angle))
                for name, offset, angle in plate.edge_positioning
            }
            old_angle = saved.get(edge_name, (0.0, 0.0))[1]
            saved[edge_name] = (offset_mm, old_angle)
            edge_values = tuple((name, *value) for name, value in saved.items())
            self.model_service.update_plate_edge_positioning(plate_name, edge_values)
            self.scene.update_plate_rendering(plate_name)
        except (KeyError, ValueError) as error:
            self.history.append(
                f"> <b>Alinhar extremidade</b> <span style='color:#8c959f'>({escape(str(error))})</span>"
            )
            return
        self._command_mode = "endpoint_alignment_bar_selection"
        self._endpoint_alignment_source = None
        self.scene.set_endpoint_alignment_target(None)
        self.refresh_selected_property_panel(self.palette.active_group)
        self.history.append(
            "> <b>Alinhar extremidade</b> "
            f"<span style='color:#57606a'>(Aresta {escape(edge_name)} alinhada; "
            f"YZ = {offset_mm:.2f} mm. Selecione outra barra ou placa; Esc encerra)</span>"
        )
        self.scene.plotter.setFocus()

    def _translate_bar_positioning(self, names: tuple[str, ...], translation: np.ndarray) -> None:
        for name in names:
            bar = self.model.bars[name]
            start_node = self.model.nodes[bar.start_node]
            end_node = self.model.nodes[bar.end_node]
            basis = LocalAxesRenderer.basis(start_node, end_node, rotation=bar.rotation)
            base_basis = LocalAxesRenderer.basis(start_node, end_node, rotation=0)
            if basis is None or base_basis is None:
                raise ValueError(f"Não foi possível calcular os eixos locais da barra {name}.")
            delta_x = float(np.dot(translation, basis[0]))
            delta_y = float(np.dot(translation, base_basis[1]))
            delta_z = float(np.dot(translation, base_basis[2]))
            face_offsets = list(bar.solid_face_offsets)
            face_offsets[0] -= delta_x
            face_offsets[1] += delta_x
            section_offsets = list(bar.solid_section_offsets)
            section_offsets[0] += delta_y
            section_offsets[1] += delta_z
            self.model_service.update_member_solid_face_offsets(name, tuple(face_offsets))
            self.model_service.update_member_solid_section_offsets(name, tuple(section_offsets))

    def _align_member_endpoint_to_face(self, hit: object) -> None:
        """Match a connected bar end face to the clicked solid face plane."""
        if self._command_mode != "endpoint_alignment_face_selection":
            return
        try:
            target_kind, target_name, target_cell_id, face_point, face_normal = hit
            face_point = np.asarray(face_point, dtype=float)
            face_normal = np.asarray(face_normal, dtype=float)
        except (TypeError, ValueError):
            return
        source = self._endpoint_alignment_source
        if source is None or target_kind not in {"bar", "plate", "component"}:
            return
        source_kind, source_name = source
        if source_kind == "plate":
            if target_kind == "plate" and target_name == source_name:
                self.history.append(
                    "> <b>Alinhar extremidade</b> "
                    "<span style='color:#8c959f'>(Selecione a face de outro elemento)</span>"
                )
                return
            self._align_plate_endpoint_to_face(source_name, face_point, face_normal)
            return
        source_names = self._detailing_group_member_names(source_name)
        if target_kind == "bar" and target_name in source_names:
            self.history.append(
                "> <b>Alinhar extremidade</b> "
                "<span style='color:#8c959f'>(Selecione uma face de outra barra conectada)</span>"
            )
            return

        outer_faces = group_endpoint_faces(self.model, source_names)
        outer_nodes = {
            (member_name, self.model.bars[member_name].start_node if endpoint_index == 0
             else self.model.bars[member_name].end_node)
            for member_name, endpoint_index in outer_faces.values()
        }
        if target_kind == "bar":
            target_group_names = self._detailing_group_member_names(target_name)
            target_outer_nodes = {
                (member_name, self.model.bars[member_name].start_node if endpoint_index == 0
                 else self.model.bars[member_name].end_node)
                for member_name, endpoint_index in group_endpoint_faces(
                    self.model, target_group_names,
                ).values()
            }
            target_members = [
                ("bar", name, self.model.bars[name])
                for name in target_group_names if name in self.model.bars
            ]
        elif target_kind == "plate":
            plate = self.model.plates.get(target_name)
            if plate is None:
                return
            if target_cell_id >= 2:
                edge_name = self._plate_support_for_edge(plate, target_cell_id - 2)
                target_supports = tuple(
                    (kind, name) for kind, name in plate.supports if name == edge_name
                ) if edge_name is not None else ()
            else:
                target_supports = plate.supports
            target_members = [
                (kind, name, self.model.bars[name] if kind == "bar"
                 else self.model.rigid_bars[name])
                for kind, name in target_supports
                if name in (self.model.bars if kind == "bar" else self.model.rigid_bars)
            ]
            target_outer_nodes = {
                (name, node_name)
                for _kind, name, member in target_members
                for node_name in (member.start_node, member.end_node)
            }
        else:
            node_name = target_name
            target_members = [
                ("bar", name, member)
                for name, member in self.model.bars.items()
                if node_name in (member.start_node, member.end_node)
            ]
            target_outer_nodes = {(name, node_name) for _kind, name, _member in target_members}
        candidates = []
        for candidate_name in source_names:
            source_candidate = self.model.bars.get(candidate_name)
            if source_candidate is None:
                continue
            endpoints = (source_candidate.start_node, source_candidate.end_node)
            for source_node in endpoints:
                if (candidate_name, source_node) not in outer_nodes:
                    continue
                for target_bar_kind, target_bar_name, target_bar in target_members:
                    if target_bar_kind == "bar" and target_bar_name in source_names:
                        continue
                    target_endpoints = (target_bar.start_node, target_bar.end_node)
                    shared_nodes = set(endpoints).intersection(target_endpoints)
                    if (
                        source_node in shared_nodes and len(shared_nodes) == 1
                        and (target_bar_name, source_node) in target_outer_nodes
                    ):
                        candidates.append((source_candidate, (source_node, source_node)))
                        continue
                    # A rigid bar connects distinct nodes at the ends of two bars.
                    for rigid in self.model.rigid_bars.values():
                        if (
                            rigid.start_node == source_node and rigid.end_node in target_endpoints
                            and (target_bar_name, rigid.end_node) in target_outer_nodes
                        ):
                            candidates.append((source_candidate, (source_node, rigid.end_node)))
                        elif (
                            rigid.end_node == source_node and rigid.start_node in target_endpoints
                            and (target_bar_name, rigid.start_node) in target_outer_nodes
                        ):
                            candidates.append((source_candidate, (source_node, rigid.start_node)))
        if len(candidates) != 1:
            self.history.append(
                "> <b>Alinhar extremidade</b> "
                "<span style='color:#8c959f'>(Selecione uma face de barra, placa, chapa de base ou degrau "
                "conectada a uma barra ligada à extremidade externa do grupo)</span>"
            )
            return
        source, endpoint_pair = candidates[0]
        source_endpoint_node, _target_endpoint_node = endpoint_pair
        endpoint_index = 0 if source_endpoint_node == source.start_node else 1
        start_node = self.model.nodes[source.start_node]
        end_node = self.model.nodes[source.end_node]
        basis = LocalAxesRenderer.basis(start_node, end_node, rotation=source.rotation)
        base_basis = LocalAxesRenderer.basis(start_node, end_node, rotation=0)
        if basis is None or base_basis is None:
            return
        start = np.asarray((start_node.x, start_node.y, start_node.z), dtype=float)
        end = np.asarray((end_node.x, end_node.y, end_node.z), dtype=float)
        length = float(np.linalg.norm(end - start))
        normal_length = float(np.linalg.norm(face_normal))
        if length <= 1e-12 or normal_length <= 1e-12:
            return
        face_normal /= normal_length
        normal_x = float(np.dot(face_normal, basis[0]))
        if abs(normal_x) <= 1e-8:
            self.history.append(
                "> <b>Alinhar extremidade</b> "
                "<span style='color:#8c959f'>(Essa face é paralela ao eixo da barra e não pode formar a face da extremidade)</span>"
            )
            return

        # alphaY is rotation about local Y, so it is determined by the normal's
        # local Z component; alphaZ is rotation about local Z and uses local Y.
        # Then solve A/B for the plane's position through the hit.
        if normal_x < 0.0:
            face_normal = -face_normal
            normal_x = -normal_x
        alpha_y = math.degrees(math.atan(float(np.dot(face_normal, basis[2])) / normal_x))
        alpha_z = math.degrees(math.atan(float(np.dot(face_normal, basis[1])) / normal_x))
        limit = self.solid_face_angle_limit_degrees
        if abs(alpha_y) > limit + 1e-9 or abs(alpha_z) > limit + 1e-9:
            self.history.append(
                "> <b>Alinhar extremidade</b> "
                f"<span style='color:#8c959f'>(O corte exige inclinações acima do limite de {limit:.1f}°)</span>"
            )
            return

        endpoint = "A" if endpoint_index == 0 else "B"
        endpoint_point = start if endpoint_index == 0 else end
        offset_sign = -1.0 if endpoint_index == 0 else 1.0
        section_translation = (
            base_basis[1] * float(source.solid_section_offsets[0])
            + base_basis[2] * float(source.solid_section_offsets[1])
        )
        offset = float(
            np.dot(face_normal, face_point - endpoint_point - section_translation)
            / (offset_sign * normal_x)
        )
        offsets = list(source.solid_face_offsets)
        offsets[endpoint_index] = offset
        if length + offsets[0] + offsets[1] <= 1e-9:
            self.history.append(
                "> <b>Alinhar extremidade</b> "
                "<span style='color:#8c959f'>(O alinhamento resultaria em uma barra sem comprimento)</span>"
            )
            return
        angles = list(source.solid_face_angles)
        angle_index = endpoint_index * 2
        angles[angle_index:angle_index + 2] = alpha_y, alpha_z
        try:
            self.model_service.update_member_solid_face_offsets(source.name, tuple(offsets))
            self.model_service.update_member_solid_face_angles(source.name, tuple(angles))
        except ValueError as error:
            self.history.append(
                f"> <b>Alinhar extremidade</b> <span style='color:#8c959f'>({escape(str(error))})</span>"
            )
            return

        self._command_mode = "endpoint_alignment_bar_selection"
        self._endpoint_alignment_source = None
        self.scene.set_endpoint_alignment_target(None)
        self.refresh_member_positioning(source.name)
        self.properties.update_positioning_status(source.name)
        offset_mm = offset * 1000.0
        self.history.append(
            "> <b>Alinhar extremidade</b> "
            f"<span style='color:#57606a'>(Extremidade {endpoint} alinhada; "
            f"{endpoint} = {offset_mm:.2f} mm; αY/αZ = {alpha_y:.2f}°/{alpha_z:.2f}°. "
            "Selecione outra barra ou placa para continuar; Esc encerra)</span>"
        )
        self.scene.plotter.setFocus()

    def start_connect_member_ends(self) -> None:
        """Start the two-bar command that makes their connected faces coplanar."""
        if self._command_mode is not None:
            self.cancel_member_placement()
        self.command_session.cancel()
        self.scene.set_member_placement_mode(False)
        self._connect_member_ends_first_bar = None
        if not self.scene._solid_members_visible:
            self._apply_mcp_view_change("solid_members_visible", True)
        self.clear_selection()
        self.properties.close_color_palette()
        self.properties.hide()
        self.close_section_panel()
        self.close_displacement_panel()
        self.axes_panel.hide()
        self.reference_panel.hide()
        self.scene.set_endpoint_alignment_target(None)
        self._command_mode = "connect_member_ends_selection"
        self.scene.set_node_component_pick_through(True)
        self.history.append(
            "> <b>Conectar extremidades</b> "
            "<span style='color:#57606a'>(Selecione a primeira barra; Esc cancela)</span>"
        )
        self.scene.plotter.setFocus()

    def _connect_member_end_faces(self, first_name: str, second_name: str) -> bool:
        """Create a shared miter plane at the common node of two bars."""
        first = self.model.bars.get(first_name)
        second = self.model.bars.get(second_name)
        if first is None or second is None:
            return False
        shared_nodes = {
            node_name for node_name in (first.start_node, first.end_node)
            if node_name in {second.start_node, second.end_node}
        }
        if len(shared_nodes) != 1:
            self.history.append(
                "> <b>Conectar extremidades</b> "
                "<span style='color:#8c959f'>(As barras devem compartilhar exatamente uma extremidade)</span>"
            )
            return False

        shared_node = next(iter(shared_nodes))
        node = self.model.nodes[shared_node]
        node_point = np.asarray((node.x, node.y, node.z), dtype=float)

        def endpoint_data(member):
            start_node = self.model.nodes[member.start_node]
            end_node = self.model.nodes[member.end_node]
            basis = LocalAxesRenderer.basis(
                start_node, end_node, rotation=member.rotation,
            )
            base_basis = LocalAxesRenderer.basis(start_node, end_node, rotation=0)
            if basis is None or base_basis is None:
                return None
            endpoint_index = 0 if shared_node == member.start_node else 1
            # The offset sign follows the rendered face center: A moves along
            # -local-X and B along +local-X. The ray points into the bar.
            offset_sign = -1.0 if endpoint_index == 0 else 1.0
            ray = -offset_sign * basis[0]
            section_translation = (
                base_basis[1] * float(member.solid_section_offsets[0])
                + base_basis[2] * float(member.solid_section_offsets[1])
            )
            length = float(np.linalg.norm(
                np.asarray((end_node.x, end_node.y, end_node.z), dtype=float)
                - np.asarray((start_node.x, start_node.y, start_node.z), dtype=float)
            ))
            return endpoint_index, offset_sign, basis, section_translation, ray, length

        first_data = endpoint_data(first)
        second_data = endpoint_data(second)
        if first_data is None or second_data is None:
            self.history.append(
                "> <b>Conectar extremidades</b> "
                "<span style='color:#8c959f'>(Não foi possível determinar os eixos locais das barras)</span>"
            )
            return False

        first_ray, second_ray = first_data[4], second_data[4]
        ray_cosine = min(1.0, max(-1.0, float(np.dot(first_ray, second_ray))))
        transverse_sine = float(np.linalg.norm(second_ray - ray_cosine * first_ray))
        profile_midpoints = (0.0, 0.0)
        first_transverse = second_transverse = None
        if transverse_sine > 1e-8:
            first_transverse = (
                second_ray - ray_cosine * first_ray
            ) / transverse_sine
            second_transverse = (
                first_ray - ray_cosine * second_ray
            ) / transverse_sine

            def profile_extent(member, basis, direction):
                try:
                    shape = section_shape(
                        member.section,
                        member.geometry_dict(),
                        arc_steps=24,
                        mirror_z=member.section_mirrored,
                    )
                except (KeyError, TypeError, ValueError):
                    shape = None
                if shape is None or not shape.loops:
                    return None
                points = np.asarray(
                    [point for loop in shape.loops for point in loop], dtype=float,
                )
                world_points = (
                    points[:, 0, None] * basis[1]
                    + points[:, 1, None] * basis[2]
                ) * 1e-3
                projections = world_points @ direction
                minimum, maximum = float(np.min(projections)), float(np.max(projections))
                return max(maximum - minimum, 1e-9), (minimum + maximum) / 2.0

            first_extent = profile_extent(
                first, first_data[2], first_transverse,
            )
            second_extent = profile_extent(
                second, second_data[2], second_transverse,
            )
            if first_extent is None or second_extent is None:
                self.history.append(
                    "> <b>Conectar extremidades</b> "
                    "<span style='color:#8c959f'>(Não foi possível obter as dimensões das seções para calcular o ângulo de conexão)</span>"
                )
                return False
            first_width, first_midpoint = first_extent
            second_width, second_midpoint = second_extent
            # The miter angle follows the projected section depths. This makes
            # the two cut spans equal; equal depths give 45° at a right angle.
            transverse_factor = (
                -second_width / first_width - ray_cosine
            ) / transverse_sine
            plane_normal = first_ray + transverse_factor * first_transverse
            plane_normal /= float(np.linalg.norm(plane_normal))
            profile_midpoints = (first_midpoint, second_midpoint)
        else:
            # Parallel or collinear bars have no unique joint plane from their
            # section heights; keep the cut perpendicular to their axes.
            plane_normal = first_ray.copy()
        limit = self.solid_face_angle_limit_degrees
        face_data = []
        for member, data, transverse, midpoint in (
            (first, first_data, first_transverse if transverse_sine > 1e-8 else None, profile_midpoints[0]),
            (second, second_data, second_transverse if transverse_sine > 1e-8 else None, profile_midpoints[1]),
        ):
            endpoint_index, offset_sign, basis, section_translation, _ray, length = data
            normal_x = float(np.dot(plane_normal, basis[0]))
            if abs(normal_x) <= 1e-8:
                self.history.append(
                    "> <b>Conectar extremidades</b> "
                    "<span style='color:#8c959f'>(O ângulo entre as barras exige um corte paralelo ao eixo de uma delas)</span>"
                )
                return False
            alpha_y = math.degrees(
                math.atan(float(np.dot(plane_normal, basis[2])) / normal_x)
            )
            alpha_z = math.degrees(
                math.atan(float(np.dot(plane_normal, basis[1])) / normal_x)
            )
            if abs(alpha_y) > limit + 1e-9 or abs(alpha_z) > limit + 1e-9:
                self.history.append(
                    "> <b>Conectar extremidades</b> "
                    f"<span style='color:#8c959f'>(O corte exige inclinações acima do limite de {limit:.1f}°)</span>"
                )
                return False

            old_offset = float(member.solid_face_offsets[endpoint_index])
            profile_center_offset = (
                np.zeros(3, dtype=float) if transverse is None
                else transverse * midpoint
            )
            current_plane_position = (
                float(np.dot(plane_normal, section_translation + profile_center_offset))
                + offset_sign * normal_x * old_offset
            )
            face_data.append((
                member, endpoint_index, offset_sign, normal_x, data[4],
                section_translation, length, alpha_y, alpha_z,
                section_translation + profile_center_offset, current_plane_position,
            ))

        if transverse_sine > 1e-8:
            joint_normal = np.cross(first_ray, second_ray)
            joint_normal /= float(np.linalg.norm(joint_normal))
            plane_tangent = np.cross(joint_normal, plane_normal)
            plane_tangent /= float(np.linalg.norm(plane_tangent))

            def cut_center_terms(data):
                (
                    _member, _endpoint_index, _offset_sign, _normal_x, ray,
                    _section_translation, _length, _alpha_y, _alpha_z,
                    center_offset, _current_plane_position,
                ) = data
                normal_ray = float(np.dot(plane_normal, ray))
                tangent_ray = float(np.dot(plane_tangent, ray))
                ratio = tangent_ray / normal_ray
                base = (
                    float(np.dot(plane_tangent, center_offset))
                    - ratio * float(np.dot(plane_normal, center_offset))
                )
                return base, ratio

            first_base, first_ratio = cut_center_terms(face_data[0])
            second_base, second_ratio = cut_center_terms(face_data[1])
            coefficient = first_ratio - second_ratio
            if abs(coefficient) > 1e-10:
                # Set the cut so the centers of the two projected profile
                # extents meet along the common face, including Y/Z offsets.
                plane_position = (second_base - first_base) / coefficient
            else:
                plane_position = sum(item[8] for item in face_data) / len(face_data)
        else:
            # Collinear bars use the midpoint of their current end planes.
            plane_position = sum(item[8] for item in face_data) / len(face_data)

        updates = []
        for (
            member, endpoint_index, offset_sign, normal_x, _ray, section_translation,
            length, alpha_y, alpha_z, _center_offset, _current_plane_position,
        ) in face_data:
            offset = (
                plane_position - float(np.dot(plane_normal, section_translation))
            ) / (offset_sign * normal_x)
            offsets = list(member.solid_face_offsets)
            offsets[endpoint_index] = offset
            if length + offsets[0] + offsets[1] <= 1e-9:
                self.history.append(
                    "> <b>Conectar extremidades</b> "
                    f"<span style='color:#8c959f'>(O corte deixaria a barra {escape(member.name)} sem comprimento)</span>"
                )
                return False
            angles = list(member.solid_face_angles)
            angle_index = endpoint_index * 2
            angles[angle_index:angle_index + 2] = alpha_y, alpha_z
            updates.append((member.name, endpoint_index, tuple(offsets), tuple(angles), alpha_y, alpha_z))

        try:
            for name, _index, offsets, angles, _alpha_y, _alpha_z in updates:
                self.model_service.update_member_solid_face_offsets(name, offsets)
                self.model_service.update_member_solid_face_angles(name, angles)
        except ValueError as error:
            self.history.append(
                f"> <b>Conectar extremidades</b> <span style='color:#8c959f'>({escape(str(error))})</span>"
            )
            return False

        self._command_mode = "connect_member_ends_selection"
        self._connect_member_ends_first_bar = None
        self.clear_selection()
        for name, endpoint_index, _offsets, _angles, _alpha_y, _alpha_z in updates:
            self.refresh_member_positioning(name)
            self.properties.update_positioning_status(name)
        first_update, second_update = updates
        self.history.append(
            "> <b>Conectar extremidades</b> "
            f"<span style='color:#57606a'>(Faces {('A', 'B')[first_update[1]]} e "
            f"{('A', 'B')[second_update[1]]} ajustadas para compartilhar o corte; "
            f"αY/αZ = {first_update[4]:.2f}°/{first_update[5]:.2f}° e "
            f"{second_update[4]:.2f}°/{second_update[5]:.2f}°. Selecione outras barras para continuar; Esc encerra)</span>"
        )
        self.scene.plotter.setFocus()
        return True

    def _start_detail_plane_placement(self) -> None:
        """Collect three 3D points to define a custom detailing plane."""
        self._detail_plane_points = []
        self._command_mode = "detail_plane_placement"
        self.scene.set_detail_plane_point_mode(True)
        self.history.append(
            "> <b>Adicionar plano</b> "
            "<span style='color:#57606a'>(Clique em 3 pontos não colineares no modelo; Esc cancela)</span>"
        )
        self.scene.plotter.setFocus()

    def _handle_detail_plane_placement_point(self, point: object) -> None:
        if self._command_mode != "detail_plane_placement":
            return
        coordinates = np.asarray(tuple(float(value) for value in point), dtype=float)
        if not hasattr(self, "_detail_plane_points"):
            self._detail_plane_points = []
        if self._detail_plane_points:
            if float(np.linalg.norm(coordinates - self._detail_plane_points[-1])) <= 1e-6:
                self.history.append(
                    "> <b>Adicionar plano</b> "
                    "<span style='color:#8c959f'>(Escolha pontos diferentes)</span>"
                )
                return
        self._detail_plane_points.append(coordinates)
        if len(self._detail_plane_points) < 3:
            self.history.append(
                "> <b>Adicionar plano</b> "
                f"<span style='color:#57606a'>(Ponto {len(self._detail_plane_points)} de 3 selecionado; "
                "clique no próximo)</span>"
            )
            return

        first, second, third = self._detail_plane_points
        first_direction = second - first
        second_direction = third - first
        cross = np.cross(first_direction, second_direction)
        scale = float(np.linalg.norm(first_direction) * np.linalg.norm(second_direction))
        if scale <= 1e-12 or float(np.linalg.norm(cross)) <= scale * 1e-6:
            self._detail_plane_points.pop()
            self.history.append(
                "> <b>Adicionar plano</b> "
                "<span style='color:#8c959f'>(Os três pontos ficaram alinhados; escolha outro terceiro ponto)</span>"
            )
            return

        model_key = id(self.model)
        custom_planes = getattr(self, "_detailing_custom_planes", None)
        if custom_planes is None:
            custom_planes = self._detailing_custom_planes = {}
        records = custom_planes.setdefault(model_key, [])
        record_id = uuid.uuid4().hex
        record = {
            "id": record_id,
            "name": f"Plano personalizado {len(records) + 1}",
            "points": tuple(tuple(float(value) for value in coordinates) for coordinates in self._detail_plane_points),
        }
        records.append(record)
        self._detailing_preferred_view_key = (model_key, f"custom:{record_id}")
        self._detail_plane_points = []
        self._command_mode = None
        self.scene.set_detail_plane_point_mode(False)
        self.history.append(
            f"> <b>Adicionar plano</b> <span style='color:#57606a'>({record['name']} criado)</span>"
        )
        self._store_detailing_state()
        QTimer.singleShot(0, self._finish_detail_plane_placement)

    def _finish_detail_plane_placement(self) -> None:
        dialog = self._detailing_views_dialog
        self._detailing_views_dialog = None
        if dialog is not None:
            dialog.deleteLater()
        self.refresh_scene()
        self._restore_project_mode_after_detail_plane()
        QTimer.singleShot(0, self.open_detailing_views)

    def _restore_project_mode_after_detail_plane(self) -> None:
        if not self._detail_plane_return_to_project:
            return
        self._detail_plane_return_to_project = False
        if not self._detailing_project_mode:
            self.detailing_mode_palette._buttons[1].click()

    def open_about(self) -> None:
        dialog = AboutDialog(self)
        dialog.move(self.geometry().center() - dialog.rect().center())
        dialog.exec()

    @property
    def mcp_enabled(self) -> bool:
        """Indica se o servidor MCP foi ativado nesta execução do OpenSA."""
        return self._mcp_enabled

    @property
    def mcp_endpoint(self) -> str:
        return self._mcp_server.endpoint

    def set_mcp_enabled(self, enabled: bool) -> None:
        """Ativa ou desativa o servidor MCP a partir das configurações."""
        enabled = bool(enabled)
        if enabled == self._mcp_enabled:
            return
        if enabled:
            try:
                self._mcp_integration.ensure_installed()
                self._register_claude_plugin()
                self._mcp_dispatcher.resume()
                self._mcp_server.start()
            except (OSError, RuntimeError) as error:
                self._mcp_dispatcher.suspend()
                self._mcp_enabled = False
                raise RuntimeError(f"Não foi possível ativar o servidor MCP: {error}") from error
            self._mcp_enabled = True
            return
        self._mcp_dispatcher.suspend()
        self._mcp_server.stop()
        self._mcp_enabled = False

    def _register_claude_plugin(self) -> None:
        """Instala o plugin do Claude Code, quando houver CLI; nunca bloqueia o servidor."""
        try:
            self._claude_plugin_registered = self._claude_integration.ensure_installed()
        except OSError:
            self._claude_plugin_registered = False

    def _claude_status_lines(self) -> str:
        if self._claude_plugin_registered:
            code = (
                "Claude Code e aba Code do Claude Desktop: plugin mcp-opensa instalado. "
                "Abra uma nova sessão para carregar as ferramentas."
            )
        else:
            code = "Claude Code: CLI não encontrado; consulte docs/claude-mcp.md para configurar."
        return f"{code}\nClaude Desktop Chat: use a ponte --mcp-stdio. Consulte docs/claude-mcp.md."

    def mcp_status(self) -> dict[str, str]:
        """Retorna o estado que deve ser apresentado na página MCP."""
        if not self._mcp_enabled:
            return {
                "state": "disabled",
                "text": "Servidor MCP desativado",
                "detail": "Ative esta opção para permitir que um cliente MCP acesse o modelo aberto.",
            }
        if self._mcp_server.last_error:
            return {
                "state": "error",
                "text": "Não foi possível iniciar o servidor MCP",
                "detail": self._mcp_server.last_error,
            }
        if not self._mcp_server.is_running:
            return {
                "state": "starting",
                "text": "Iniciando servidor MCP…",
                "detail": "O OpenSA está preparando o endpoint local.",
            }
        if not self._mcp_server.is_listening():
            return {
                "state": "error",
                "text": "O endpoint MCP não está acessível",
                "detail": self._mcp_server.endpoint,
            }
        if self._mcp_integration.is_installed():
            return {
                "state": "ready",
                "text": "Servidor MCP acessível",
                "detail": (
                    "ChatGPT Desktop: plugin registrado. Reinicie o cliente e selecione OpenSA em um chat Work.\n"
                    f"Endpoint local: {self._mcp_server.endpoint}\n"
                    f"{self._claude_status_lines()}"
                ),
            }
        return {
            "state": "ready",
            "text": "Servidor MCP acessível",
            "detail": (
                "ChatGPT Desktop: registro não confirmado.\n"
                f"Endpoint local: {self._mcp_server.endpoint}\n"
                f"{self._claude_status_lines()}"
            ),
        }

    @property
    def member_direction_normalization_enabled(self) -> bool:
        return True

    def set_member_direction_normalization_enabled(self, enabled: bool) -> None:
        """Keep canonical member orientation enabled as a fixed program behavior."""
        self._member_direction_normalization_enabled = True
        changed = self.normalize_member_directions_if_enabled()
        if changed:
            self.refresh_selected_property_panel(self.palette.active_group)
            self.refresh_scene()

    @property
    def member_intermediate_snap_split_mode(self) -> str:
        return self._member_intermediate_snap_split_mode

    @property
    def plate_closure_mode(self) -> str:
        return self._plate_closure_mode

    def set_plate_closure_mode(self, mode: str) -> None:
        if mode not in {"perguntar", "automatico"}:
            raise ValueError("Opção inválida para fechamento da placa.")
        self._plate_closure_mode = mode
        self._program_settings.setValue("plates/closure", mode)
        self._program_settings.sync()

    @property
    def face_intersection_edges_enabled(self) -> bool:
        return self._face_intersection_edges_enabled

    def set_face_intersection_edges_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled == self._face_intersection_edges_enabled:
            return
        self._face_intersection_edges_enabled = enabled
        self._program_settings.setValue("video/showFaceIntersectionEdges", enabled)
        self._program_settings.sync()
        self.scene.set_face_intersection_edges_enabled(enabled)

    @property
    def plate_result_display_mode(self) -> str:
        return self._plate_result_display_mode

    def set_plate_result_display_mode(self, mode: str) -> None:
        if not is_plate_result_display_mode(mode):
            raise ValueError("Opção inválida para a visualização dos resultados das placas.")
        if mode == self._plate_result_display_mode:
            return
        self._plate_result_display_mode = mode
        self._program_settings.setValue("plates/resultDisplayMode", mode)
        self._program_settings.sync()
        self.scene.set_plate_result_display_mode(mode)

    @property
    def minimum_bar_restraint_angle_degrees(self) -> float:
        return self._minimum_bar_restraint_angle_degrees

    @property
    def solid_face_angle_limit_degrees(self) -> float:
        return self._solid_face_angle_limit_degrees

    def _read_solid_face_angle_limit(self) -> float:
        value = self._program_settings.value("members/solidFaceAngleLimitDegrees", 75.0)
        try:
            angle = float(value)
        except (TypeError, ValueError):
            angle = 75.0
        return round(min(89.9, max(0.0, angle)), 1)

    def set_solid_face_angle_limit_degrees(self, angle: float) -> None:
        angle = round(min(89.9, max(0.0, float(angle))), 1)
        if angle == self._solid_face_angle_limit_degrees:
            return
        self._solid_face_angle_limit_degrees = angle
        self._program_settings.setValue("members/solidFaceAngleLimitDegrees", angle)
        self._program_settings.sync()
        for name, member in tuple(self.model.bars.items()):
            current = member.solid_face_angles
            if len(current) != 4:
                current = (0.0, 0.0, 0.0, 0.0)
            limited = tuple(min(angle, max(-angle, float(value))) for value in current)
            if limited != tuple(current):
                self.model_service.update_member_solid_face_angles(name, limited)
                self.refresh_member_positioning(name)
        panel = getattr(self, "displacement_panel", None)
        if panel is not None:
            panel.set_solid_face_angle_limit(angle)

    def _read_minimum_bar_restraint_angle(self) -> float:
        value = self._program_settings.value("members/minimumBraceRestraintAngleDegrees", 30.0)
        try:
            angle = float(value)
        except (TypeError, ValueError):
            angle = 30.0
        return min(90.0, max(1.0, angle))

    def set_minimum_bar_restraint_angle_degrees(self, angle: float) -> None:
        angle = min(90.0, max(1.0, float(angle)))
        if angle == self._minimum_bar_restraint_angle_degrees:
            return
        self._minimum_bar_restraint_angle_degrees = angle
        self.model.minimum_bar_restraint_angle_degrees = angle
        self.model._restraint_lengths_cache = None
        self._program_settings.setValue("members/minimumBraceRestraintAngleDegrees", angle)
        self._program_settings.sync()
        if self.model.verification_results:
            self.model.verification_results.clear()
            self.refresh_scene()
            self.refresh_selected_property_panel(self.palette.active_group)
            self.verification_panel.status.setText(
                "Ângulo de travamento alterado. Execute a verificação novamente."
            )
            self.verification_panel.summary.clear()

    def set_member_intermediate_snap_split_mode(self, mode: str) -> None:
        if mode not in {"sim", "perguntar", "nao"}:
            raise ValueError("Opção inválida para segmentação da barra.")
        self._member_intermediate_snap_split_mode = mode
        self._program_settings.setValue("members/intermediateSnapSplit", mode)
        self._program_settings.remove("members/perpendicularSplit")
        self._program_settings.sync()

    def normalize_member_directions_if_enabled(self) -> tuple[str, ...]:
        if not self._member_direction_normalization_enabled:
            return ()
        return self.model_service.normalize_member_directions()

    def open_action_groups(self) -> None:
        dialog = ActionGroupDialog(self)
        dialog.move(self.geometry().center() - dialog.rect().center())
        dialog.exec()
        self.refresh_action_palette()

    def open_combinations(self) -> None:
        dialog = CombinationsDialog(self)
        dialog.move(self.geometry().center() - dialog.rect().center())
        dialog.exec()
        self.refresh_analysis_palette()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and hasattr(self, "window_frame"):
            self.window_frame.update_state()
            maximized = self.isMaximized()
            self.title_bar.set_maximized(maximized)

    def _make_shortcuts(self) -> None:
        actions = (
            ("Novo modelo", QKeySequence.StandardKey.New, self.new_model),
            ("Abrir modelo", QKeySequence.StandardKey.Open, self.open_model),
            ("Importar modelo", "Ctrl+I", self.import_model),
            ("Salvar modelo", QKeySequence.StandardKey.Save, self.save_model),
            ("Excluir elemento selecionado", "Delete", self.delete_selected),
            ("Cancelar lançamento", "Escape", self.cancel_member_placement),
            ("Vista isométrica", "0", self.scene.view_isometric),
            ("Enquadrar estrutura", "F", self.scene.reset_camera),
        )
        for label, shortcut, callback in actions:
            action = QAction(label, self)
            action.setShortcut(shortcut)
            if label == "Cancelar lançamento":
                action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
                action.setAutoRepeat(False)
                self._cancel_placement_action = action
            action.triggered.connect(callback)
            self.addAction(action)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "member_placement_editor"):
            self.member_placement_editor.reposition()
        if hasattr(self, "plate_placement_editor") and self.plate_placement_editor.isVisible():
            self.plate_placement_editor.reposition()
        if hasattr(self, "palette"):
            self.palette.reposition()
        if hasattr(self, "top_icon_palette"):
            self.top_icon_palette.reposition()
            self.verification_top_palette.reposition()
        if hasattr(self, "calculator_top_palette"):
            self.calculator_top_palette.reposition()
        if hasattr(self, "member_property_copy_panel") and self.member_property_copy_panel.isVisible():
            self.member_property_copy_panel.reposition()
        if hasattr(self, "action_top_palette"):
            self.action_top_palette.reposition()
        if hasattr(self, "analysis_top_palette"):
            self.analysis_top_palette.reposition()
        if hasattr(self, "detailing_top_palette"):
            self.detailing_top_palette.reposition()
        if hasattr(self, "verification_mode_palette") and self.verification_mode_palette.isVisible():
            self.verification_mode_palette.reposition()
        if hasattr(self, "memorial_top_palette") and self.memorial_top_palette.isVisible():
            self.memorial_top_palette.reposition()
        if hasattr(self, "detailing_mode_palette"):
            self.detailing_mode_palette.reposition()
        if hasattr(self, "project_sheets_palette") and self.project_sheets_palette.isVisible():
            self.project_sheets_palette.reposition()
        if hasattr(self, "project_sheet_line_panel") and self.project_sheet_line_panel.isVisible():
            self.project_sheet_line_panel.reposition()
        if hasattr(self, "project_sheet_dimension_panel") and self.project_sheet_dimension_panel.isVisible():
            self.project_sheet_dimension_panel.reposition()
        if hasattr(self, "project_sheet_view_panel") and self.project_sheet_view_panel.isVisible():
            self.project_sheet_view_panel.reposition()
        if (
            hasattr(self, "project_sheet_identification_panel")
            and self.project_sheet_identification_panel.isVisible()
        ):
            self.project_sheet_identification_panel.reposition()
        if (
            hasattr(self, "project_sheet_detail_identifier_panel")
            and self.project_sheet_detail_identifier_panel.isVisible()
        ):
            self.project_sheet_detail_identifier_panel.reposition()
        if (
            hasattr(self, "project_sheet_section_panel")
            and self.project_sheet_section_panel.isVisible()
        ):
            self.project_sheet_section_panel.reposition()
        if (
            hasattr(self, "project_sheet_elevation_identifier_panel")
            and self.project_sheet_elevation_identifier_panel.isVisible()
        ):
            self.project_sheet_elevation_identifier_panel.reposition()
        if hasattr(self, "navigation_button"):
            self._reposition_navigation_button()
        if hasattr(self, "properties"):
            self.properties.reposition()
            if self.properties._color_palette.isVisible():
                self.properties.reposition_color_palette()
        if hasattr(self, "axes_panel") and self.axes_panel.isVisible():
            self.axes_panel.reposition()
        if hasattr(self, "reference_panel") and self.reference_panel.isVisible():
            self.reference_panel.reposition()
        if hasattr(self, "split_member_dialog") and self.split_member_dialog.isVisible():
            self.split_member_dialog.reposition()
        if hasattr(self, "command_bar"):
            self.command_bar.reposition()
        if hasattr(self, "history"):
            self.history.reposition()
        if hasattr(self, "section_panel") and self.section_panel.isVisible():
            self.section_panel.reposition()
        if hasattr(self, "plate_section_panel") and self.plate_section_panel.isVisible():
            self.plate_section_panel.reposition()
        if hasattr(self, "subtractions_panel") and self.subtractions_panel.isVisible():
            self.subtractions_panel.reposition()
        if hasattr(self, "displacement_panel") and self.displacement_panel.isVisible():
            self.displacement_panel.reposition()
        if hasattr(self, "calculation_properties_panel") and self.calculation_properties_panel.isVisible():
            self.calculation_properties_panel.reposition()
        if hasattr(self, "processing_panel") and self.processing_panel.isVisible():
            self.processing_panel.reposition()
        if hasattr(self, "verification_panel") and self.verification_panel.isVisible():
            self.verification_panel.reposition()
        if hasattr(self, "verification_calculator"):
            self.verification_calculator.update_content_margins()

    def toggle_section_panel(self, section: str = "", button=None) -> None:
        if section in ("", "Indefinido"):
            if button is not None: button.setChecked(False)
            return
        active_panel = self.section_panel
        if active_panel.isVisible() and getattr(active_panel, "_section_family", "") == section:
            active_panel.hide()
            if button is not None: button.setChecked(False)
        else:
            self.show_section_panel(section, button)

    def toggle_plate_section_panel(self, button=None) -> None:
        if self.plate_section_panel.isVisible():
            self.close_plate_section_panel(button)
            return
        selected = self.selected
        if selected is None or selected[0] != "plate" or selected[1] not in self.model.plates:
            if button is not None:
                button.setChecked(False)
            return
        self.properties.close_color_palette()
        self.close_section_panel(self.properties._section_settings_button)
        self.close_displacement_panel(self.properties._displacement_settings_button)
        self.close_calculation_properties_panel(self.properties._calculation_properties_button)
        self.plate_section_panel.configure_for_plate(selected[1])
        self.plate_section_panel.layout().activate()
        self.plate_section_panel.adjustSize()
        self.plate_section_panel.reposition()
        self.plate_section_panel.show()
        self.plate_section_panel.raise_()
        if button is not None:
            button.setChecked(True)

    def close_plate_section_panel(self, button=None) -> None:
        self.plate_section_panel.hide()
        if button is not None:
            button.setChecked(False)

    def toggle_displacement_panel(self, button=None) -> None:
        """Show or hide the selected member's positioning editor."""
        if self.displacement_panel.isVisible():
            self.close_displacement_panel(button)
            return
        self.properties.close_color_palette()
        self.close_calculation_properties_panel(self.properties._calculation_properties_button)
        self.close_section_panel(self.properties._section_settings_button)
        selected = self.selected
        if selected is not None and selected[0] == "plate":
            self.displacement_panel.configure_for_plate(selected[1])
        else:
            member_name = selected[1] if selected and selected[0] == "bar" else ""
            self.displacement_panel.configure_for(member_name)
        self.displacement_panel.reposition()
        self.displacement_panel.show()
        self.displacement_panel.raise_()
        if button is not None:
            button.setChecked(True)

    def _reposition_navigation_button(self) -> None:
        margin = 0 if self.isMaximized() else WindowFrame.MARGIN
        self.navigation_button.move(
            margin + 24,
            self.height() - margin - self.navigation_button.height() - 24,
        )
        self.navigation_button.raise_()
        if hasattr(self, "sloped_plane_button"):
            self.sloped_plane_button.move(
                self.navigation_button.x(),
                self.navigation_button.y() - self.sloped_plane_button.height() - 8,
            )
            self.sloped_plane_button.raise_()
        if hasattr(self, "sloped_plane_right_button"):
            self.sloped_plane_right_button.move(
                self.navigation_button.x() + self.navigation_button.width() + 8,
                self.navigation_button.y(),
            )
            self.sloped_plane_right_button.raise_()
        if hasattr(self, "plane_change_button"):
            self.plane_change_button.move(
                self.sloped_plane_right_button.x() + self.sloped_plane_right_button.width() + 80,
                self.navigation_button.y(),
            )
            self.plane_change_button.raise_()
        if hasattr(self, "previous_plane_button"):
            self.previous_plane_button.move(
                self.plane_change_button.x() - self.previous_plane_button.width() - 8,
                self.navigation_button.y(),
            )
            self.previous_plane_button.raise_()
        if hasattr(self, "next_plane_button"):
            self.next_plane_button.move(
                self.plane_change_button.x() + self.plane_change_button.width() + 8,
                self.navigation_button.y(),
            )
            self.next_plane_button.raise_()

    def _cycle_navigation_plane(self) -> None:
        self._navigation_plane_index = (self._navigation_plane_index + 1) % len(self._navigation_plane_icons)
        self.scene.set_reference_plane_mode(self._navigation_plane_modes[self._navigation_plane_index])
        self._update_navigation_button_icon()

    def _update_navigation_button_icon(self) -> None:
        icon = self._navigation_plane_icons[self._navigation_plane_index]
        self.plane_change_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / icon))
        )

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            event.type() == QEvent.Type.KeyPress
            and getattr(self, "_command_mode", None) == "project_sheet_member_break"
            and event.key() in (Qt.Key.Key_Escape, Qt.Key.Key_Return, Qt.Key.Key_Enter)
        ):
            if event.key() == Qt.Key.Key_Escape:
                self._finish_project_member_break(canceled=True)
            event.accept()
            return True
        scene = getattr(self, "scene", None)
        command_bar = getattr(self, "command_bar", None)
        if (
            command_bar is not None and watched is command_bar.input
            and event.type() == QEvent.Type.KeyPress
            and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and self._command_mode == "move_elements_selection"
            and not command_bar.input.text().strip()
        ):
            self._confirm_copy_elements()
            event.accept()
            return True
        if (
            event.type() == QEvent.Type.KeyPress
            and event.key() == Qt.Key.Key_Escape
            and self._command_mode in {"project_sheet_text", "project_sheet_line", "project_sheet_rectangle", "project_sheet_circle", "project_sheet_image"}
        ):
            if self._command_mode == "project_sheet_text":
                dialog = getattr(self, "_active_sheet_text_dialog", None)
                if dialog is not None and dialog.isVisible():
                    dialog.reject()
                    event.accept()
                    return True
                self.project_sheet_workspace.set_sheet_text_mode(False)
                self.project_sheet_workspace.annotation_finished.emit("text", True)
            else:
                kind = self.project_sheet_workspace._annotation_mode
                self.project_sheet_workspace.set_sheet_line_mode(False)
                if kind in {"line", "rectangle", "circle", "image"}:
                    self.project_sheet_workspace.annotation_finished.emit(kind, True)
            event.accept()
            return True
        if (
            event.type() == QEvent.Type.KeyPress
            and event.key() == Qt.Key.Key_Escape
            and self._command_mode == "project_sheet_elevation_identifier"
        ):
            self.project_sheet_workspace._finish_elevation_identifier_mode(True)
            event.accept()
            return True
        if (
            scene is not None
            and command_bar is not None
            and watched in (scene.plotter, command_bar.input)
            and event.type() == QEvent.Type.KeyPress
            and event.key() == Qt.Key.Key_Escape
            and self._command_mode == "stair_custom_geometry_placement"
        ):
            self._cancel_stair_custom_geometry_capture()
            event.accept()
            return True
        if (
            scene is not None
            and command_bar is not None
            and watched in (scene.plotter, command_bar.input)
            and event.type() == QEvent.Type.KeyPress
            and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and self._command_mode == "stair_custom_geometry_placement"
        ):
            self._finish_stair_custom_geometry_capture()
            event.accept()
            return True
        if (command_bar is not None and watched is command_bar.input
                and event.type() == QEvent.Type.KeyPress
                and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and self._command_mode == "plate_selection"
                and not command_bar.input.text().strip()):
            self._confirm_command_selection()
            return True
        if (
            scene is not None
            and command_bar is not None
            and watched in (scene.plotter, command_bar.input)
            and event.type() == QEvent.Type.KeyPress
            and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and self._command_mode == "project_sheet_identification"
        ):
            self._finish_project_view_identification()
            return True
        if (
            scene is not None
            and command_bar is not None
            and watched in (scene.plotter, command_bar.input)
            and event.type() == QEvent.Type.KeyPress
            and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and self.view_stack.currentWidget() is self.scene
            and self._command_mode is None
            and self.command_session.pending is None
        ):
            if watched is command_bar.input and command_bar.input.text().strip():
                return super().eventFilter(watched, event)
            if self._last_command_callback is not None:
                self._last_command_callback()
                return True

        navigation_tooltips = {
            getattr(self, "navigation_button", None): "Enquadrar modelo",
            getattr(self, "sloped_plane_button", None): "Rotacionar +90°",
            getattr(self, "sloped_plane_right_button", None): "Rotacionar -90°",
            getattr(self, "previous_plane_button", None): "Plano anterior",
            getattr(self, "plane_change_button", None): "Alterar plano",
            getattr(self, "next_plane_button", None): "Próximo plano",
        }
        if watched in navigation_tooltips:
            if event.type() == QEvent.Type.Enter:
                if watched in (
                    self.previous_plane_button,
                    self.plane_change_button,
                    self.next_plane_button,
                ):
                    self._navigation_tooltip.schedule_above(
                        self.plane_change_button,
                        navigation_tooltips[watched],
                    )
                else:
                    self._navigation_tooltip.schedule_upper_right(
                        self.navigation_button,
                        navigation_tooltips[watched],
                    )
            elif event.type() in (QEvent.Type.Leave, QEvent.Type.Hide):
                self._navigation_tooltip.dismiss()
            elif event.type() == QEvent.Type.ToolTip:
                return True
        return super().eventFilter(watched, event)

    def close_section_panel(self, button=None) -> None:
        """Hide the geometry editor and restore its trigger button state."""
        self.section_panel.hide()
        if button is not None:
            button.setChecked(False)
        if hasattr(self, "plate_section_panel") and self.plate_section_panel.isVisible():
            self.close_plate_section_panel(
                self.properties._plate_section_settings_button,
            )

    def close_displacement_panel(self, button=None) -> None:
        """Hide the displacement editor and restore its trigger state."""
        self.displacement_panel.hide()
        if button is not None:
            button.setChecked(False)

    def close_calculation_properties_panel(self, button=None) -> None:
        self.calculation_properties_panel.hide()
        if button is not None:
            button.setChecked(False)

    def close_subtractions_panel(self, button=None) -> None:
        self.subtractions_panel.hide()
        if self._detail_subtraction_visible_refs:
            self._detail_subtraction_visible_refs.clear()
            self.scene.set_detail_subtraction_previews(())
        trigger = button if button is not None else self.properties._subtractions_button
        if trigger is not None:
            trigger.setChecked(False)

    def toggle_subtractions_panel(self, kind: str, name: str, button=None) -> None:
        panel = self.subtractions_panel
        if panel.isVisible() and panel._target == (kind, name):
            self.close_subtractions_panel(button)
            return
        self.properties.close_color_palette()
        self.close_displacement_panel(self.properties._displacement_settings_button)
        self.close_section_panel(self.properties._section_settings_button)
        self.close_calculation_properties_panel(self.properties._calculation_properties_button)
        if panel.isVisible():
            self.close_subtractions_panel()
        panel.configure_for(kind, name)
        panel.reposition()
        panel.show()
        panel.raise_()
        if button is not None:
            button.setChecked(True)

    def set_detail_subtraction_preview(
        self, target: tuple[str, str], cutter: tuple[str, str], visible: bool,
    ) -> None:
        key = (*target, *cutter)
        if visible:
            self._detail_subtraction_visible_refs.add(key)
        else:
            self._detail_subtraction_visible_refs.discard(key)
        self.scene.set_detail_subtraction_previews(self._detail_subtraction_visible_refs)

    def remove_detail_subtraction(
        self, target: tuple[str, str], cutter: tuple[str, str],
    ) -> None:
        target_kind, target_name = target
        elements = self.model.bars if target_kind == "bar" else self.model.plates
        element = elements.get(target_name)
        if element is None:
            return
        if cutter[0] == "end_cut":
            cuts = getattr(element, "detail_end_cuts", ())
            if not any(cut.identifier == cutter[1] for cut in cuts):
                return
        elif cutter not in element.detail_subtractions:
            return
        was_open = self.subtractions_panel.isVisible()
        self._detail_subtraction_visible_refs.discard((*target, *cutter))
        self.scene.set_detail_subtraction_previews(self._detail_subtraction_visible_refs)
        if cutter[0] == "end_cut":
            self.model.update_detail_end_cuts(
                target_name,
                tuple(cut for cut in element.detail_end_cuts if cut.identifier != cutter[1]),
            )
        else:
            self.model.update_detail_subtractions(
                target_kind, target_name,
                tuple(reference for reference in element.detail_subtractions if reference != cutter),
            )
        self.refresh_scene()
        self.properties.update_subtractions_status(*target)
        if was_open:
            self.subtractions_panel.configure_for(*target)
            self.subtractions_panel.reposition()
            self.subtractions_panel.show()
            self.subtractions_panel.raise_()
            if self.properties._subtractions_button is not None:
                self.properties._subtractions_button.setChecked(True)
            self.scene.set_detail_subtraction_previews(self._detail_subtraction_visible_refs)

    def toggle_calculation_properties_panel(self, button=None) -> None:
        if self.calculation_properties_panel.isVisible():
            self.close_calculation_properties_panel(button)
            return
        names = self.properties._selected_names("bar")
        if not names:
            if button is not None:
                button.setChecked(False)
            return
        self.properties.close_color_palette()
        self.close_section_panel(self.properties._section_settings_button)
        self.close_displacement_panel(self.properties._displacement_settings_button)
        self.calculation_properties_panel.configure_for(names)
        self.calculation_properties_panel.reposition()
        self.calculation_properties_panel.show()
        self.calculation_properties_panel.raise_()
        if button is not None:
            button.setChecked(True)

    def show_node_components_dialog(self, node_name: str) -> None:
        """Open the component catalog for one selected node."""
        if node_name not in self.model.nodes or self.palette.active_group != "Geometria":
            return
        dialog = NodeComponentsDialog(self, node_name, self)
        self.node_components_dialog = dialog
        dialog.finished.connect(
            lambda _result, current=dialog: self._node_components_dialog_finished(current)
        )
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _node_components_dialog_finished(self, dialog) -> None:
        if self.node_components_dialog is dialog:
            self.node_components_dialog = None
        dialog.deleteLater()

    def start_stair_custom_geometry_capture(self, dialog) -> bool:
        """Temporarily return to the 3D scene to capture a planar tread outline."""
        if (
            self._command_mode is not None
            or dialog._draft_component_id != "stair_plate"
            or dialog.node_name not in self.model.nodes
        ):
            return False
        self._stair_geometry_capture_dialog = dialog
        self._stair_geometry_capture_node = dialog.node_name
        self._stair_geometry_capture_points = []
        node = self.model.nodes[dialog.node_name]
        self._command_mode = "stair_custom_geometry_placement"
        self.scene.set_stair_polygon_capture_plane(node.z)
        self.scene.set_stair_polygon_preview(())
        self.scene.set_member_preview_start(None)
        self.scene.set_member_placement_mode(True)
        self.history.append(
            "> <b>Geometria personalizada do degrau</b> "
            "<span style='color:#57606a'>(Clique nos vértices do plano; clique no primeiro ponto "
            "ou pressione Enter para fechar; Esc cancela)</span>"
        )
        self.scene.plotter.setFocus()
        return True

    def _handle_stair_custom_geometry_point(self, point: object) -> None:
        coordinates = np.asarray(tuple(float(value) for value in point), dtype=float)
        if self._stair_geometry_capture_points:
            first = np.asarray(self._stair_geometry_capture_points[0], dtype=float)
            first_screen, first_visible = self.scene._world_to_screen(first)
            point_screen, point_visible = self.scene._world_to_screen(coordinates)
            if first_visible and point_visible and float(np.linalg.norm(first_screen - point_screen)) <= 9.0:
                if len(self._stair_geometry_capture_points) >= 3:
                    self._finish_stair_custom_geometry_capture()
                else:
                    self.history.append(
                        "> <b>Geometria personalizada do degrau</b> "
                        "<span style='color:#8c959f'>(Defina ao menos três vértices antes de fechar)</span>"
                    )
                return
        if self._stair_geometry_capture_points:
            previous = np.asarray(self._stair_geometry_capture_points[-1], dtype=float)
            if float(np.linalg.norm(coordinates - previous)) <= 1e-4:
                return
        self._stair_geometry_capture_points.append(tuple(float(value) for value in coordinates))
        self.scene.set_stair_polygon_preview(self._stair_geometry_capture_points)
        self.scene.set_member_preview_start(coordinates)
        self.scene.plotter.render()

    def _finish_stair_custom_geometry_capture(self) -> None:
        points = self._stair_geometry_capture_points
        if len(points) < 3:
            self.history.append(
                "> <b>Geometria personalizada do degrau</b> "
                "<span style='color:#8c959f'>(Defina ao menos três vértices antes de fechar)</span>"
            )
            return
        node_name = self._stair_geometry_capture_node
        dialog = self._stair_geometry_capture_dialog
        node = self.model.nodes.get(node_name) if node_name is not None else None
        if node is None or dialog is None:
            self._cancel_stair_custom_geometry_capture()
            return
        parameters = dialog._draft_parameters
        angle = math.radians(float(parameters.get("rotacao_deg", 0.0)))
        cosine, sine = math.cos(angle), math.sin(angle)
        displacement_a = float(parameters.get("madeira_deslocamento_a_mm", 0.0))
        displacement_b = float(parameters.get("madeira_deslocamento_b_mm", 0.0))
        outline_mm = []
        for x, y, _z in points:
            dx, dy = x - node.x, y - node.y
            local_x = (dx * cosine + dy * sine) * 1000.0 - displacement_a
            local_y = (-dx * sine + dy * cosine) * 1000.0 - displacement_b
            outline_mm.append((local_x, local_y))
        if not self._stair_outline_is_simple(outline_mm):
            self._cancel_stair_custom_geometry_capture(
                "o contorno se cruza ou repete vértices; reinicie o desenho"
            )
            return
        area_twice = sum(
            first[0] * second[1] - second[0] * first[1]
            for first, second in zip(outline_mm, (*outline_mm[1:], outline_mm[0]))
        )
        if abs(area_twice) <= 1e-3:
            self._cancel_stair_custom_geometry_capture(
                "A geometria capturada não delimita uma área. Desenhe vértices diferentes."
            )
            return
        self._end_stair_custom_geometry_capture()
        dialog._stair_custom_geometry_captured(outline_mm)
        self.history.append(
            f"> <b>Geometria personalizada do degrau</b> "
            f"<span style='color:#57606a'>({len(outline_mm)} vértices capturados)</span>"
        )

    @staticmethod
    def _stair_outline_is_simple(points: list[tuple[float, float]]) -> bool:
        """Reject self-crossing outlines before passing them to VTK tessellation."""
        if len(points) < 3 or not np.isfinite(np.asarray(points, dtype=float)).all():
            return False

        def orientation(a, b, c) -> float:
            return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

        def on_segment(a, b, point, epsilon) -> bool:
            return (
                min(a[0], b[0]) - epsilon <= point[0] <= max(a[0], b[0]) + epsilon
                and min(a[1], b[1]) - epsilon <= point[1] <= max(a[1], b[1]) + epsilon
            )

        def intersects(a, b, c, d, epsilon) -> bool:
            ab_c, ab_d = orientation(a, b, c), orientation(a, b, d)
            cd_a, cd_b = orientation(c, d, a), orientation(c, d, b)
            if (
                ((ab_c > epsilon and ab_d < -epsilon) or (ab_c < -epsilon and ab_d > epsilon))
                and ((cd_a > epsilon and cd_b < -epsilon) or (cd_a < -epsilon and cd_b > epsilon))
            ):
                return True
            return (
                abs(ab_c) <= epsilon and on_segment(a, b, c, epsilon)
                or abs(ab_d) <= epsilon and on_segment(a, b, d, epsilon)
                or abs(cd_a) <= epsilon and on_segment(c, d, a, epsilon)
                or abs(cd_b) <= epsilon and on_segment(c, d, b, epsilon)
            )

        count = len(points)
        scale = max(1.0, *(abs(value) for point in points for value in point))
        epsilon = 1e-10 * scale * scale
        for first in range(count):
            a, b = points[first], points[(first + 1) % count]
            if math.dist(a, b) <= 1e-7:
                return False
            for second in range(first + 1, count):
                if second == first or second == (first + 1) % count or first == (second + 1) % count:
                    continue
                c, d = points[second], points[(second + 1) % count]
                if intersects(a, b, c, d, epsilon):
                    return False
        return True

    def _cancel_stair_custom_geometry_capture(self, message: str | None = None) -> None:
        dialog = self._stair_geometry_capture_dialog
        self._end_stair_custom_geometry_capture()
        if dialog is not None:
            dialog.show()
            dialog.raise_()
        self.history.append(
            "> <b>Geometria personalizada do degrau</b> "
            f"<span style='color:#8c959f'>({message or 'Lançamento cancelado'})</span>"
        )

    def _end_stair_custom_geometry_capture(self) -> None:
        self.scene.set_member_preview_start(None)
        self.scene.set_member_placement_mode(False)
        self.scene.set_stair_polygon_capture_plane(None)
        self.scene.set_stair_polygon_preview(())
        self._command_mode = None
        self._stair_geometry_capture_dialog = None
        self._stair_geometry_capture_node = None
        self._stair_geometry_capture_points = []
        self.scene.plotter.render()

    def show_section_panel(self, section: str, button=None) -> None:
        """Show the geometry panel that corresponds to a section family."""
        panel = self.section_panels.get(section)
        if panel is None:
            if button is not None:
                button.setChecked(False)
            return
        self.properties.close_color_palette()
        self.close_plate_section_panel(self.properties._plate_section_settings_button)
        self.close_calculation_properties_panel(self.properties._calculation_properties_button)
        self.close_displacement_panel(self.properties._displacement_settings_button)
        for candidate in self.section_panels.values():
            candidate.hide()
        self.section_panel = panel
        panel.configure_for(
            self.selected[1] if self.selected and self.selected[0] == "bar" else "",
            section,
        )
        panel.reposition()
        panel.show()
        panel.raise_()
        if button is not None:
            button.setChecked(True)

    def toggle_axes_panel(self) -> None:
        if self._command_mode in {"member_placement", "reference_axis_placement"}:
            self.cancel_member_placement()
        self.reference_panel.hide()
        if self.axes_panel.isVisible():
            self.axes_panel.hide()
            return
        self.properties.close_color_palette()
        self.properties.hide()
        self.close_section_panel()
        self.axes_panel.reposition()
        self.axes_panel.show()
        self.axes_panel.raise_()

    def start_reference_axis_placement(self, direction: str) -> None:
        """Capture consecutive 3D points as axes in the selected direction list."""
        if direction not in {"X", "Y", "Z"}:
            return
        if self._command_mode is not None:
            self.cancel_member_placement()
        self.command_session.cancel()
        self._member_placement_start = None
        self._reference_axis_placement_direction = direction
        self._command_mode = "reference_axis_placement"
        self.scene.set_node_placement_mode(True)
        self.history.append(
            f"> <b>Definir eixos {direction}</b> "
            "<span style='color:#57606a'>(Clique no modelo 3D para definir o próximo eixo; Esc cancela)</span>"
        )
        self.scene.plotter.setFocus()

    def toggle_reference_panel(self) -> None:
        if self._command_mode in {"member_placement", "reference_axis_placement"}:
            self.cancel_member_placement()
        if self.reference_panel.isVisible():
            self.reference_panel.hide()
            return
        self.axes_panel.hide()
        self.properties.close_color_palette()
        self.properties.hide()
        self.close_section_panel()
        self.close_displacement_panel()
        self.reference_panel.reposition()
        self.reference_panel.show()
        self.reference_panel.raise_()

    def import_reference(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(
            self, "Importar referência", "",
            "Desenhos CAD (*.dxf *.DXF *.dwg *.DWG);;Desenhos DXF (*.dxf *.DXF);;Desenhos DWG (*.dwg *.DWG)",
        )
        if not filename:
            return
        dialog = ReferenceImportDialog(self, filename)
        dialog.exec()
        if dialog.error:
            QMessageBox.warning(self, "Não foi possível importar a referência", dialog.error)
            dialog.deleteLater()
            return
        result = dialog.result_data
        dialog.deleteLater()
        if result is None:
            return
        with self._model_access_lock:
            self.model.add_reference(result.reference)
            self.scene.refresh_drawing_references(self.model, fit_camera=True)
        if not self.reference_panel.isVisible():
            self.toggle_reference_panel()
        self.reference_panel.reload(result.reference.id)
        if result.warnings:
            QMessageBox.information(self, "Referência importada com avisos", "\n\n".join(result.warnings))

    def _remember_last_command(self, callback) -> None:
        """Keep the most recently started graphical command for Enter to repeat."""
        self.member_placement_editor.hide()
        self.plate_placement_editor.hide()
        self._last_command_callback = callback

    def start_member_placement(self) -> None:
        """Start the graphical member-placement flow from the geometry palette."""
        self._remember_last_command(self.start_member_placement)
        self.command_session.cancel()
        self._member_placement_start = None
        self._member_placement_start_snap_member_name = None
        self._member_placement_start_snap_target = None
        self._command_mode = "member_placement"
        self.clear_selection()
        self.member_placement_editor.show()
        self.scene.set_member_placement_mode(True, point_mode=self.member_placement_editor.point_mode)
        self._show_member_placement_prompt()
        self.scene.plotter.setFocus()

    def _member_point_mode_changed(self, mode: str) -> None:
        """Change how the next endpoint is captured, preserving a defined start."""
        if self._command_mode != "member_placement" or mode == self.scene._member_point_mode:
            return
        self.scene._cancel_coordinate_edit(update=False)
        self.scene.set_member_placement_mode(True, point_mode=mode)
        self._show_member_placement_prompt()
        self.scene.plotter.setFocus()

    def _member_midpoint_pending(self) -> None:
        if self._command_mode == "member_placement":
            self._show_member_placement_prompt(second_point=True)

    def _show_member_placement_prompt(self, *, second_point: bool = False) -> None:
        endpoint = "inicial" if self._member_placement_start is None else "final"
        if self.member_placement_editor.point_mode == "midpoint":
            point = "segundo" if second_point else "primeiro"
            message = f"Clique no {point} ponto para definir a extremidade {endpoint} pelo ponto médio"
        else:
            message = f"Clique na posição {endpoint} da barra"
        self.history.append(
            f"> <b>Adicionar barra</b> <span style='color:#57606a'>({message})</span>"
        )

    def start_measurement(self) -> None:
        """Start a transient two-point distance measurement in the viewport."""
        self._remember_last_command(self.start_measurement)
        self.command_session.cancel()
        self._member_placement_start = None
        self._command_mode = "measurement"
        self.scene.set_measurement_mode(True)
        self.history.append(
            "> <b>Medir</b> "
            "<span style='color:#57606a'>(Clique no ponto inicial da medição)</span>"
        )
        self.scene.plotter.setFocus()

    def start_node_placement(self) -> None:
        """Start the single-click graphical node-placement flow."""
        self._remember_last_command(self.start_node_placement)
        self.command_session.cancel()
        self._member_placement_start = None
        self._command_mode = "node_placement"
        self.scene.set_node_placement_mode(True)
        self.history.append(
            "> <b>Adicionar nó</b> <span style='color:#57606a'>(Clique na posição do nó)</span>"
        )
        self.scene.plotter.setFocus()

    def start_rigid_bar_placement(self) -> None:
        """Start the graphical two-click rigid-bar placement flow."""
        self._remember_last_command(self.start_rigid_bar_placement)
        self.command_session.cancel()
        self._member_placement_start = None
        self._member_placement_start_snap_member_name = None
        self._member_placement_start_snap_target = None
        self._command_mode = "rigid_bar_placement"
        self.scene.set_member_placement_mode(True)
        self.history.append(
            "> <b>Adicionar barra rígida</b> "
            "<span style='color:#57606a'>(Clique na posição inicial da barra rígida)</span>"
        )
        self.scene.plotter.setFocus()

    def start_load_command(self) -> None:
        """Open the graphical action launcher instead of the text command flow."""
        self._remember_last_command(self.start_load_command)
        load_case = self.selected_action_name or ""
        if not load_case:
            self.show_error("Selecione uma ação ativa antes de lançar um carregamento.")
            return
        if self.action_service.has_selfweight(load_case):
            self.show_error("A ação atual está restrita apenas a cargas de peso próprio.")
            return
        self._member_placement_start = None
        self.scene.set_member_placement_mode(False)
        self.command_session.cancel()
        self._command_mode = None
        self._pending_action_launch = None
        dialog = ActionDialog(self)
        dialog.move(self.geometry().center() - dialog.rect().center())
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._pending_action_launch = dialog.launch_data()
        target_label = {"node": "nós", "bar": "barras", "plate": "placas"}[self._pending_action_launch[0]]
        self._command_mode = "action_selection"
        self.history.append(
            "> <b>Adicionar ação</b> "
            f"<span style='color:#57606a'>(Selecione {target_label}; use Ctrl e ENTER para multiseleção; Esc para encerrar)</span>"
        )
        targets = tuple(target for target in self.selected_elements if target[0] == self._pending_action_launch[0])
        self.clear_selection()
        if targets:
            self.scene.set_selection_highlight(targets)
            self._selection_changed(targets)
            self._confirm_command_selection()
        self.scene.plotter.setFocus()

    def start_selfweight_command(self) -> None:
        """Open the material picker and apply selfweight to the active action."""
        self.command_session.cancel()
        self._command_mode = None
        self._member_placement_start = None
        self.scene.set_member_placement_mode(False)
        load_case = self.selected_action_name or ""

        # Keep the command's existing toggle behavior: clicking while the
        # active action already contains selfweight removes those loads.
        if self.action_service.has_selfweight(load_case):
            self.action_service.remove_selfweight(load_case)
            self.history.append(
                "> <b>Aplicar peso próprio</b> "
                "<span style='color:#57606a'>(Pesos próprios removidos; ação liberada.)</span>"
            )
            self.refresh_action_palette()
            self.refresh_scene()
            return

        if not self.model.bars and not self.model.plates:
            self.show_error("Não há barras ou placas no modelo para aplicar o peso próprio.")
            return
        if not self.model.materials:
            self.show_error("Não há materiais cadastrados para aplicar o peso próprio.")
            return

        dialog = SelfweightDialog(self)
        dialog.move(self.geometry().center() - dialog.rect().center())
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        weights: list[tuple[str, float]] = []
        try:
            selected_types = set(dialog.selected_material_types)
            materials = dict.fromkeys(
                material
                for material in [
                    *(member.material for member in self.model.bars.values()),
                    *(plate.material for plate in self.model.plates.values()),
                ]
                if self.model.material_types.get(material, "Aço") in selected_types
            )
            for material in materials:
                weights.extend(self.model_service.selfweights(material))
        except ValueError as error:
            self.show_error(str(error))
            return

        if not weights:
            self.show_error(
                "Não há barras ou placas associadas aos tipos de material selecionados "
                "para aplicar o peso próprio."
            )
            return

        self.action_service.replace_action_with_selfweight(load_case, tuple(weights))
        material_types = ", ".join(dialog.selected_material_types)
        self.history.append(
            "> <b>Adicionar peso próprio</b> "
            f"<span style='color:#57606a'>(Tipos de material: {escape(material_types)})</span>"
        )
        self.refresh_action_palette()
        self.refresh_scene()

    def start_split_member(self) -> None:
        """Open the modal split window for the selected member or request one."""
        self._remember_last_command(self.start_split_member)
        self.command_session.cancel()
        self._member_placement_start = None
        self.scene.set_member_placement_mode(False)
        self.properties.close_color_palette()
        self.properties.hide()
        self.close_section_panel()
        self.close_displacement_panel()
        self.axes_panel.hide()
        self.reference_panel.hide()
        members = self._selected_command_members()
        if len(members) == 1:
            self._command_mode = None
            self.split_member_dialog.open_for_member(members[0])
            return

        self._command_mode = "split_member_selection"
        self.history.append(
            "> <b>Dividir barra</b> "
            "<span style='color:#57606a'>(Selecione apenas uma barra para dividir)</span>"
        )
        self.scene.plotter.setFocus()

    def start_split_plate(self) -> None:
        """Select a plate, then define the two boundary points of its split."""
        self._remember_last_command(self.start_split_plate)
        self.command_session.cancel()
        self.member_placement_editor.hide()
        self.plate_placement_editor.hide()
        self.properties.hide()
        self._restore_plate_snap()
        self._plate_split_saved_snap_types = None
        self._plate_split_source = None
        self._plate_split_points = []
        self._command_mode = "split_plate_selection"
        self.scene.set_member_placement_mode(False)
        self.scene.set_member_preview_start(None)
        self.clear_selection()
        self.history.append(
            "> <b>Dividir placa</b> <span style='color:#57606a'>"
            "(Selecione a placa que será dividida; pressione ESC para cancelar)</span>"
        )
        self.scene.plotter.setFocus()

    def _begin_split_plate_points(self, plate_name: str) -> None:
        if plate_name not in self.model.plates:
            return
        self._plate_split_source = plate_name
        self._plate_split_points = []
        self._plate_split_saved_snap_types = dict(self.scene._snap_types)
        self._command_mode = "split_plate_placement"
        self.scene.set_snap_type_enabled("endpoint", True)
        self.scene.set_snap_type_enabled("center", True)
        self.scene.set_member_placement_mode(True)
        self.scene.set_member_preview_start(None)
        self.history.append(
            f"> <b>Dividir placa {escape(plate_name)}</b> "
            "<span style='color:#57606a'>(Clique em dois pontos da borda; os snaps estão ativos; ESC cancela)</span>"
        )
        self.scene.plotter.setFocus()

    def _plate_at_boundary_point(
        self, point, tolerance: float = 0.004, *, plate_name: str | None = None,
    ) -> str | None:
        """Find the plate boundary nearest a snapped point."""
        coordinates = tuple(float(value) for value in point)
        matches = []
        plates = (
            ((plate_name, self.model.plates[plate_name]),)
            if plate_name in self.model.plates else ()
        ) if plate_name is not None else self.model.plates.items()
        for name, plate in plates:
            for start, end in zip(plate.contour, (*plate.contour[1:], plate.contour[0])):
                vector = tuple(b - a for a, b in zip(start, end))
                length2 = sum(value * value for value in vector)
                if length2 <= 1e-24:
                    continue
                fraction = min(1.0, max(0.0, sum(
                    (value - a) * direction
                    for value, a, direction in zip(coordinates, start, vector)
                ) / length2))
                projected = tuple(a + fraction * direction for a, direction in zip(start, vector))
                distance = math.dist(coordinates, projected)
                if distance <= tolerance:
                    matches.append((distance, name))
        return min(matches)[1] if matches else None

    def _split_plate_placement_point(self, point) -> None:
        coordinates = tuple(float(value) for value in point)
        plate_name = self._plate_split_source
        if plate_name is None:
            return
        point_plate = self._plate_at_boundary_point(coordinates, plate_name=plate_name)
        if point_plate is None:
            self.history.append(
                "> <b>Dividir placa</b> <span style='color:#8c959f'>"
                "(Capture um vértice ou o meio de uma borda da placa selecionada)</span>"
            )
            return
        if not self._plate_split_points:
            self._plate_split_points = [coordinates]
            self.scene.set_member_preview_start(coordinates)
            self.history.append(
                f"> <b>Dividir placa {escape(plate_name)}</b> "
                "<span style='color:#57606a'>(Clique no segundo ponto da borda)</span>"
            )
            return
        try:
            first, second = self.model.split_plate(
                plate_name, self._plate_split_points[0], coordinates,
            )
        except ValueError as error:
            self.history.append(
                f"> <b>Dividir placa {escape(plate_name)}</b> "
                f"<span style='color:#8c959f'>({escape(str(error))})</span>"
            )
            return
        self._finish_split_plate_mode()
        self.clear_selection()
        self.history.append(
            f"> <b>Dividir placa</b> <span style='color:#57606a'>"
            f"({escape(first.name)} dividida; nova placa {escape(second.name)})</span>"
        )
        self.refresh_action_palette()
        self.refresh_analysis_palette()
        self.refresh_scene()

    def _finish_split_plate_mode(self) -> None:
        if self._plate_split_saved_snap_types is not None:
            for kind, enabled in self._plate_split_saved_snap_types.items():
                self.scene.set_snap_type_enabled(kind, enabled)
        self._plate_split_saved_snap_types = None
        self._plate_split_source = None
        self._plate_split_points = []
        self._command_mode = None
        self.scene.set_member_preview_start(None)
        self.scene.set_member_placement_mode(False)

    def start_join_plates(self) -> None:
        """Join exactly two selected adjacent plates, or request a selection."""
        self._remember_last_command(self.start_join_plates)
        self.command_session.cancel()
        self.scene.set_member_placement_mode(False)
        self._command_mode = "join_plate_selection"
        plates = tuple(dict.fromkeys(
            name for kind, name in self.selected_elements
            if kind == "plate" and name in self.model.plates
        ))
        if len(plates) == 2:
            self._join_plates(*plates)
            return
        self.selected_elements = []
        self.selected = None
        self.scene.set_selection_highlight(())
        self.properties.hide()
        self.history.append(
            "> <b>Unir placas</b> <span style='color:#57606a'>"
            "(Selecione duas placas com Ctrl e pressione ENTER)</span>"
        )
        self.scene.plotter.setFocus()

    def _join_plates(self, *plate_names: str) -> None:
        names = tuple(dict.fromkeys(plate_names))
        if len(names) != 2:
            self.history.append(
                "> <b>Unir placas</b> <span style='color:#8c959f'>"
                "(Selecione exatamente duas placas e pressione ENTER)</span>"
            )
            return
        try:
            merged = self.model.join_plates(*names)
        except ValueError as error:
            self.history.append(
                f"> <b>Unir placas</b> <span style='color:#8c959f'>({escape(str(error))})</span>"
            )
            return
        self._command_mode = None
        self.history.append(
            f"> <b>Unir placas</b> <span style='color:#57606a'>"
            f"(Placas unidas em {escape(merged.name)})</span>"
        )
        self.clear_selection()
        self.refresh_action_palette()
        self.refresh_analysis_palette()
        self.refresh_scene()

    def _selected_command_members(self) -> tuple[str, ...]:
        targets = self.selected_elements or ([self.selected] if self.selected is not None else [])
        return tuple(dict.fromkeys(name for kind, name in targets if kind == "bar" and name in self.model.bars))

    def apply_split_member(self) -> None:
        """Apply the segment lengths entered in the modal split window."""
        configuration = self.split_member_dialog.split_configuration()
        if configuration is None:
            return
        member_name, segment_lengths = configuration
        try:
            _node_names, member_names = self.model_service.split_member_by_lengths(
                member_name, segment_lengths,
            )
        except ValueError as error:
            self.show_error(str(error))
            return

        self.command_session.cancel()
        self._command_mode = None
        if self.selected == ("bar", member_name):
            self.clear_selection()
        self.history.append(
            f"> <b>Dividir barra</b> <span style='color:#57606a'>"
            f"(Barra {escape(member_name)} dividida em {len(member_names)} segmentos)</span>"
        )
        self.normalize_member_directions_if_enabled()
        self.refresh_action_palette()
        self.refresh_analysis_palette()
        self.refresh_scene()
        self.split_member_dialog.accept()

    def start_reverse_member(self) -> None:
        """Reverse the selected member or enter graphical member-selection mode."""
        if self.member_direction_normalization_enabled:
            return
        self._remember_last_command(self.start_reverse_member)
        self._member_placement_start = None
        self.scene.set_member_placement_mode(False)
        members = self._selected_command_members()
        if members:
            self._reverse_members(members)
            return

        self.command_session.cancel()
        self._command_mode = "reverse_member_selection"
        self.history.append(
            "> <b>Inverter barra</b> "
            "<span style='color:#57606a'>(Selecione uma barra ou use Ctrl para selecionar vários e ENTER para confirmar)</span>"
        )
        self.scene.plotter.setFocus()

    def _reverse_member(self, member_name: str) -> None:
        self._reverse_members((member_name,))

    def _reverse_members(self, member_names: tuple[str, ...]) -> None:
        if self.member_direction_normalization_enabled:
            return
        self.command_session.cancel()
        self._command_mode = None
        try:
            for member_name in member_names:
                self.model_service.reverse_member(member_name)
        except ValueError as error:
            self.history.append(
                f"> <b>Inverter barra</b> <span style='color:#8c959f'>({escape(str(error))})</span>"
            )
            return
        self.history.append(
            f"> <b>Inverter barra</b> <span style='color:#57606a'>"
            f"({len(member_names)} barra(s) invertida(s))</span>"
        )
        self.refresh_selected_property_panel(self.palette.active_group)
        self.refresh_scene()

    def start_join_members(self) -> None:
        """Join the selection or request connected collinear members."""
        self._remember_last_command(self.start_join_members)
        self.command_session.cancel()
        self._member_placement_start = None
        self.scene.set_member_placement_mode(False)
        self._command_mode = "join_member_selection"
        members = self._selected_command_members()
        self._join_member_first = (
            members[0]
            if len(members) == 1
            else None
        )
        if len(members) >= 2:
            self._join_members(*members)
            return
        if self._join_member_first is None:
            message = "Selecione barras na mesma reta com Ctrl e pressione ENTER"
        else:
            message = "Selecione outra barra ou use Ctrl e ENTER para unir vários na mesma reta"
        self.history.append(
            "> <b>Unir barras</b> "
            f"<span style='color:#57606a'>({message})</span>"
        )
        self.scene.plotter.setFocus()

    def _join_members(self, *member_names: str) -> None:
        try:
            joined = self.model_service.join_selected_members(member_names)
        except ValueError as error:
            self.history.append(
                f"> <b>Unir barras</b> <span style='color:#8c959f'>({escape(str(error))})</span>"
            )
            return
        self.normalize_member_directions_if_enabled()
        self._join_member_first = None
        self._command_mode = None
        self.history.append(
            f"> <b>Unir barras</b> <span style='color:#57606a'>"
            f"(Barras unidas em {escape(joined.name)})</span>"
        )
        self.clear_selection()
        self.refresh_action_palette()
        self.refresh_analysis_palette()
        self.refresh_scene()

    def start_group_verification_elements(self) -> None:
        """Select a collinear chain of bars and group it for verification."""
        self.command_session.cancel()
        self._member_placement_start = None
        self.scene.set_member_placement_mode(False)
        self._command_mode = "verification_group_selection"
        self.scene.set_selection_highlight(())
        self.selected_elements = []
        self.selected = None
        self.properties.hide()
        self.history.append("> <b>Agrupar barras</b> <span style='color:#57606a'>(Use Ctrl para selecionar barras alinhadas; ENTER confirma, ESC cancela)</span>")
        self.scene.plotter.setFocus()

    def start_ungroup_verification_elements(self) -> None:
        """Select a member of a verification group and remove that group."""
        self.command_session.cancel()
        self._member_placement_start = None
        self.scene.set_member_placement_mode(False)
        self._command_mode = "verification_ungroup_selection"
        self.scene.set_selection_highlight(())
        self.selected_elements = []
        self.selected = None
        self.properties.hide()
        self.history.append("> <b>Desagrupar barras</b> <span style='color:#57606a'>(Selecione uma barra do grupo; ESC cancela)</span>")
        self.scene.plotter.setFocus()

    def start_copy_member_properties(self) -> None:
        """Choose a reference member and then any number of destination members."""
        self._remember_last_command(self.start_copy_member_properties)
        self.command_session.cancel()
        self._member_placement_start = None
        self.scene.set_member_placement_mode(False)
        self._copy_elements_selection = []
        self._copy_elements_reference = None
        kind = self.member_property_copy_panel.kind
        targets = self.selected_elements or ([self.selected] if self.selected else [])
        members = tuple(name for target_kind, name in targets if target_kind == kind)
        self._copy_properties_reference = (
            members[0]
            if members
            else None
        )
        self._command_mode = "copy_member_properties_selection"
        targets = tuple((kind, name) for name in members[1:])
        self.scene.set_selection_highlight(targets)
        self.selected_elements = list(targets)
        self.selected = targets[-1] if targets else None
        self.member_property_copy_panel.begin(self.top_icon_palette.copy_properties_button)
        message = (
            f"Referência: {escape(self._copy_properties_reference)}; selecione destinos com Ctrl e pressione ENTER"
            if self._copy_properties_reference is not None
            else "Selecione o elemento de referência"
        )
        self.history.append(
            "> <b>Copiar propriedades</b> "
            f"<span style='color:#57606a'>({message})</span>"
        )
        self.scene.plotter.setFocus()

    def _copy_property_kind_changed(self) -> None:
        self._copy_properties_reference = None
        if self._command_mode == "copy_member_properties_selection":
            self.clear_selection()
            self.history.append("> <b>Copiar propriedades</b> (Selecione o elemento de referência)")
            self.scene.plotter.setFocus()

    def _confirm_property_copy_selection(self) -> None:
        kind = self.member_property_copy_panel.kind
        names = tuple(dict.fromkeys(name for target_kind, name in self.selected_elements if target_kind == kind))
        if self._copy_properties_reference is None:
            if len(names) != 1:
                self.history.append("> <b>Copiar propriedades</b> (Selecione apenas um elemento de referência)")
                return
            self._copy_properties_reference = names[0]
            self.clear_selection()
            self.history.append("> <b>Copiar propriedades</b> (Selecione os destinos; ENTER confirma)")
            return
        targets = tuple(name for name in names if name != self._copy_properties_reference)
        if not targets:
            self.history.append("> <b>Copiar propriedades</b> (Selecione destinos diferentes da referência)")
            return
        for name in targets:
            self._copy_member_properties(self._copy_properties_reference, name, refresh=False)
        self.clear_selection()
        self.refresh_scene()

    def _copy_member_properties(self, source_name: str, target_name: str, *, refresh: bool = True) -> None:
        properties = self.member_property_copy_panel.selected_properties()
        try:
            copied = self.model.copy_element_properties(
                self.member_property_copy_panel.kind, source_name, target_name, properties,
            )
        except ValueError as error:
            self.history.append(
                f"> <b>Copiar propriedades</b> <span style='color:#8c959f'>({escape(str(error))})</span>"
            )
            return
        if "section" in properties and self.member_property_copy_panel.kind == "bar":
            if copied.profile:
                self.section_profiles[target_name] = copied.profile
            else:
                self.section_profiles.pop(target_name, None)
            if copied.section_geometry:
                self.section_geometry[target_name] = copied.geometry_dict()
            else:
                self.section_geometry.pop(target_name, None)
        self.history.append(
            f"> <b>Copiar propriedades</b> <span style='color:#57606a'>"
            f"(Propriedades copiadas para {escape(target_name)}; "
            "selecione outro destino ou pressione ESC)</span>"
        )
        if refresh:
            self.refresh_selected_property_panel(self.palette.active_group)
            self.refresh_scene()

    def start_copy_elements(self) -> None:
        """Start selecting nodes and elements for a translated copy."""
        self._remember_last_command(self.start_copy_elements)
        self.command_session.cancel()
        self._member_placement_start = None
        targets = self.selected_elements or ([self.selected] if self.selected is not None else [])
        self._copy_elements_selection = [
            target for target in targets if target[0] in {"node", "bar", "rigid_bar", "plate"}
        ]
        self._copy_elements_reference = None
        self._copy_properties_reference = None
        self.member_property_copy_panel.hide()
        self._command_mode = "copy_elements_selection"
        self.scene.set_member_placement_mode(False)
        self.scene.set_selection_highlight(self._copy_elements_selection)
        self.selected_elements = list(self._copy_elements_selection)
        self.selected = self.selected_elements[-1] if self.selected_elements else None
        self.properties.hide()
        self.close_section_panel()
        self.close_displacement_panel()
        self.history.append(
            "> <b>Copiar</b> <span style='color:#57606a'>"
            "(Selecione nós, barras, barras rígidas e placas; use Ctrl para multiseleção e ENTER para confirmar)</span>"
        )
        self.scene.plotter.setFocus()

    def start_move_elements(self) -> None:
        """Select geometry, then pick reference and destination with existing snaps."""
        targets = list(self.selected_elements or ([self.selected] if self.selected else []))
        self.cancel_member_placement()
        self.command_session.cancel()
        self._remember_last_command(self.start_move_elements)
        self._move_elements_selection = [
            target for target in targets if target[0] in {"node", "bar", "rigid_bar", "plate"}
        ]
        self._move_elements_reference = None
        self._command_mode = "move_elements_selection"
        self.selected_elements = list(self._move_elements_selection)
        self.selected = self.selected_elements[-1] if self.selected_elements else None
        self.scene.set_selection_highlight(self.selected_elements)
        self.scene.set_member_placement_mode(False)
        self.properties.hide()
        self.history.append(
            "> <b>Mover</b> <span style='color:#57606a'>"
            "(Selecione nós, barras, barras rígidas e placas; Ctrl permite multiseleção; ENTER confirma; ESC cancela)</span>"
        )
        self.scene.plotter.setFocus()

    def select_scene_view(self, name: str) -> None:
        if name not in self.model.scene_views:
            return
        if self._command_mode in {"scene_hide_selection", "scene_reveal_selection"}:
            self.cancel_member_placement()
        self.model.select_scene_view(name)
        if self.top_icon_palette.scene_view_selector.currentText() != name:
            self.top_icon_palette.reload_scene_views()
        self.clear_selection()
        self.scene.render_model(self.model)

    def _start_scene_member_selection(self, mode: str) -> None:
        if self.model.active_scene_view == "Completo":
            return
        if self._command_mode is not None:
            self.cancel_member_placement()
        self.command_session.cancel()
        self.scene.set_member_placement_mode(False)
        self._command_mode = f"scene_{mode}_selection"
        self.clear_selection()
        self.scene.set_scene_selection_mode(mode)
        action = "Ocultar" if mode == "hide" else "Reexibir"
        self.history.append(
            f"> <b>{action}</b> <span style='color:#57606a'>"
            "(Selecione barras, barras rígidas e placas; use Ctrl para multiseleção e pressione ENTER para confirmar)</span>"
        )
        self.scene.plotter.setFocus()

    def start_scene_hide_selection(self) -> None:
        self._start_scene_member_selection("hide")

    def start_scene_reveal_selection(self) -> None:
        self._start_scene_member_selection("reveal")

    def _confirm_scene_view_selection(self) -> None:
        mode = self._command_mode
        if mode not in {"scene_hide_selection", "scene_reveal_selection"}:
            return
        member_names = {name for kind, name in self.selected_elements if kind == "bar"}
        rigid_bar_names = {name for kind, name in self.selected_elements if kind == "rigid_bar"}
        plate_names = {name for kind, name in self.selected_elements if kind == "plate"}
        if not member_names and not rigid_bar_names and not plate_names:
            self.history.append(
                "> <b>Cena</b> <span style='color:#8c959f'>"
                "(Selecione pelo menos um elemento e pressione ENTER)</span>"
            )
            return
        hidden = mode == "scene_hide_selection"
        self.model.set_scene_members_hidden(member_names, hidden)
        self.model.set_scene_rigid_bars_hidden(rigid_bar_names, hidden)
        self.model.set_scene_plates_hidden(plate_names, hidden)
        self._command_mode = None
        self.clear_selection()
        self.scene.set_scene_selection_mode(None)
        action = "ocultado(s)" if mode == "scene_hide_selection" else "reexibido(s)"
        self.history.append(
            f"> <b>Cena</b> <span style='color:#57606a'>"
            f"({len(member_names)} barra(s), {len(rigid_bar_names)} barra(s) rígida(s) e {len(plate_names)} placa(s) "
            f"{action})</span>"
        )

    def show_all_scene_members(self) -> None:
        if self.model.active_scene_view == "Completo":
            return
        if self._command_mode is not None:
            self.cancel_member_placement()
        self.model.show_all_scene_members()
        self.clear_selection()
        self.scene.render_model(self.model)
        self.history.append(
            "> <b>Reexibir tudo</b> <span style='color:#57606a'>"
            "(Todos os elementos da vista estão visíveis)</span>"
        )

    def _confirm_copy_elements(self) -> None:
        """Confirm the element set and begin the two-point copy placement."""
        if self._command_mode == "move_elements_selection":
            self._move_elements_selection = list(self.selected_elements)
            if not self._move_elements_selection:
                self.history.append("> <b>Mover</b> (Selecione pelo menos um nó ou elemento)")
                return
            self._command_mode = "move_elements_reference_placement"
            self.scene.set_member_placement_mode(True)
            self.history.append("> <b>Mover</b> (Selecione a posição de referência)")
            self.scene.plotter.setFocus()
            return
        if self._command_mode != "copy_elements_selection":
            return
        self._copy_elements_selection = [
            target for target in self.selected_elements
            if target[0] in {"node", "bar", "rigid_bar", "plate"}
        ]
        if not self._copy_elements_selection:
            self.history.append(
                "> <b>Copiar</b> <span style='color:#8c959f'>"
                "(Selecione pelo menos um nó ou elemento)</span>"
            )
            return
        self._copy_elements_reference = None
        self._command_mode = "copy_elements_reference_placement"
        self.scene.set_member_placement_mode(True)
        self.history.append(
            "> <b>Copiar</b> <span style='color:#57606a'>"
            "(Selecione a posição de referência)</span>"
        )
        self.scene.plotter.setFocus()

    def _confirm_command_selection(self) -> None:
        """Apply commands to the shared Ctrl selection when ENTER is pressed."""
        mode = self._command_mode
        if mode == "copy_member_properties_selection":
            self._confirm_property_copy_selection()
            return
        if mode == "detail_end_cut_face_selection":
            self._commit_detail_end_cut_faces()
            return
        if mode == "plate_selection":
            self._finish_plate_selection()
            return
        if mode == "plate_point_placement":
            self._finish_plate_point_contour()
            return
        if mode == "join_plate_selection":
            plates = tuple(dict.fromkeys(
                name for kind, name in self.selected_elements
                if kind == "plate" and name in self.model.plates
            ))
            self._join_plates(*plates)
            return
        if mode not in {
            "split_member_selection", "reverse_member_selection", "join_member_selection",
            "copy_member_properties_selection", "action_selection", "verification_group_selection",
        }:
            return
        members = self._selected_command_members()
        if mode == "verification_group_selection":
            if len(members) < 2:
                self.history.append("> <b>Agrupar barras</b> <span style='color:#8c959f'>(Selecione ao menos duas barras e pressione ENTER)</span>")
                return
            try:
                self.model.group_verification_elements(members)
            except ValueError as error:
                self.history.append(f"> <b>Agrupar barras</b> <span style='color:#8c959f'>({escape(str(error))})</span>")
                return
            self._command_mode = None
            self.history.append(f"> <b>Agrupar barras</b> <span style='color:#57606a'>({len(members)} barras agrupadas)</span>")
            self.clear_selection()
            self.refresh_scene()
            return
        if mode == "action_selection":
            if self._pending_action_launch is None:
                return
            targets = tuple(target for target in self.selected_elements if target[0] == self._pending_action_launch[0])
            if not targets:
                self.history.append(
                    "> <b>Adicionar ação</b> <span style='color:#8c959f'>(Selecione os elementos e pressione ENTER)</span>"
                )
                return
            for kind, name in targets:
                self._apply_pending_action(kind, name, refresh=False)
            self.clear_selection()
            self.refresh_action_palette()
            self.refresh_scene()
            return
        if not members:
            self.history.append(
                "> <span style='color:#8c959f'>(Selecione pelo menos uma barra e pressione ENTER)</span>"
            )
            return
        if mode == "split_member_selection":
            if len(members) != 1:
                self.history.append(
                    "> <b>Dividir barra</b> <span style='color:#8c959f'>(Selecione apenas uma barra para dividir)</span>"
                )
                return
            self._command_mode = None
            self.split_member_dialog.open_for_member(members[0])
        elif mode == "reverse_member_selection":
            self._reverse_members(members)
        elif mode == "join_member_selection":
            if len(members) < 2:
                self.history.append(
                    "> <b>Unir barras</b> <span style='color:#8c959f'>(Selecione pelo menos duas barras e pressione ENTER)</span>"
                )
                return
            self._join_members(*members)
        elif self._copy_properties_reference is None:
            if len(members) != 1:
                self.history.append(
                    "> <b>Copiar propriedades</b> <span style='color:#8c959f'>(Selecione apenas uma barra de referência)</span>"
                )
                return
            self._copy_properties_reference = members[0]
            self.clear_selection()
            self.history.append(
                "> <b>Copiar propriedades</b> <span style='color:#57606a'>"
                f"(Referência: {escape(members[0])}; selecione destinos com Ctrl e pressione ENTER)</span>"
            )
        else:
            targets = tuple(name for name in members if name != self._copy_properties_reference)
            if not targets:
                self.history.append(
                    "> <b>Copiar propriedades</b> <span style='color:#8c959f'>(Selecione destinos diferentes da referência)</span>"
                )
                return
            if not self.member_property_copy_panel.selected_properties():
                self.history.append(
                    "> <b>Copiar propriedades</b> <span style='color:#8c959f'>(Selecione pelo menos uma propriedade para copiar)</span>"
                )
                return
            for name in targets:
                self._copy_member_properties(self._copy_properties_reference, name, refresh=False)
            self.clear_selection()
            self.refresh_scene()

    def _handle_copy_placement_point(self, point: object) -> None:
        """Collect the reference/destination points and copy the selection."""
        if self._command_mode == "move_elements_reference_placement":
            self._move_elements_reference = tuple(float(value) for value in point)
            self._command_mode = "move_elements_destination_placement"
            self.scene.set_member_preview_start(self._move_elements_reference)
            self.history.append("> <b>Mover</b> (Selecione a posição de destino; ESC cancela)")
            return
        if self._command_mode == "move_elements_destination_placement":
            offset = tuple(float(value) - origin for value, origin in zip(point, self._move_elements_reference))
            try:
                moved = self.model.move_elements(self._move_elements_selection, offset)
            except ValueError as error:
                self.history.append(f"> <b>Mover</b> ({escape(str(error))})")
                return
            self._command_mode = None
            self._move_elements_selection = []
            self._move_elements_reference = None
            self.scene.set_member_preview_start(None)
            self.scene.set_member_placement_mode(False)
            self.clear_selection()
            self.normalize_member_directions_if_enabled()
            self.refresh_action_palette()
            self.refresh_analysis_palette()
            self.refresh_scene()
            self.history.append(f"> <b>Mover</b> ({len(moved)} nó(s) movido(s); elementos conectados atualizados)")
            return
        if self._command_mode == "copy_elements_reference_placement":
            self._copy_elements_reference = tuple(float(value) for value in point)
            self._command_mode = "copy_elements_destination_placement"
            self.scene.set_member_preview_start(self._copy_elements_reference)
            self.history.append(
                "> <b>Copiar</b> <span style='color:#57606a'>"
                "(Selecione a posição de destino; pressione ESC para encerrar)</span>"
            )
            return
        if self._command_mode != "copy_elements_destination_placement":
            return
        reference = self._copy_elements_reference
        if reference is None:
            return
        destination = tuple(float(value) for value in point)
        offset = tuple(
            destination[index] - reference[index]
            for index in range(3)
        )
        node_names = tuple(
            name for kind, name in self._copy_elements_selection if kind == "node"
        )
        member_names = tuple(
            name for kind, name in self._copy_elements_selection if kind == "bar"
        )
        rigid_bar_names = tuple(
            name for kind, name in self._copy_elements_selection if kind == "rigid_bar"
        )
        plate_names = tuple(
            name for kind, name in self._copy_elements_selection if kind == "plate"
        )
        rigid_bars_before = set(self.model.rigid_bars)
        try:
            copied_nodes, copied_members, copied_plates = self.model_service.copy_elements_with_plates(
                node_names, member_names, offset, rigid_bar_names, plate_names,
            )
        except ValueError as error:
            self.history.append(
                f"> <b>Copiar</b> <span style='color:#8c959f'>({escape(str(error))})</span>"
            )
            return
        copied_rigid_bars = tuple(set(self.model.rigid_bars) - rigid_bars_before)

        for member_name in copied_members:
            copied_member = self.model.bars[member_name]
            if copied_member.profile:
                self.section_profiles[member_name] = copied_member.profile
            if copied_member.section_geometry:
                self.section_geometry[member_name] = copied_member.geometry_dict()

        self._command_mode = "copy_elements_destination_placement"
        if copied_nodes or copied_members or copied_rigid_bars or copied_plates:
            self.history.append(
                "> <b>Copiar</b> <span style='color:#57606a'>"
                f"({len(copied_nodes)} nó(s), {len(copied_members)} barra(s) e "
                f"{len(copied_rigid_bars)} barra(s) rígida(s) e "
                f"{len(copied_plates)} placa(s) criada(s); "
                "selecione outro destino ou pressione ESC para encerrar)</span>"
            )
        else:
            self.history.append(
                "> <b>Copiar</b> <span style='color:#57606a'>"
                "(Nenhum elemento novo: os elementos já existiam na posição de destino; "
                "selecione outro destino ou pressione ESC para encerrar)</span>"
            )
        self.refresh_action_palette()
        self.refresh_analysis_palette()
        self.refresh_scene()

    def start_plate_placement(self) -> None:
        self.cancel_member_placement()
        self._remember_last_command(self.start_plate_placement)
        self.command_session.cancel()
        self.clear_selection()
        self._plate_selection = []
        self._plate_segments = []
        self._plate_manual_segments = []
        self._plate_manual_start = None
        self._plate_point_vertices = []
        self.plate_placement_editor.show_for_model(self.model)
        self._plate_placement_mode_changed(self.plate_placement_editor.placement_mode)
        self.scene.plotter.setFocus()

    def _plate_placement_mode_changed(self, mode: str) -> None:
        """Change the input method while keeping the plate's shared contour."""
        if self._command_mode not in {None, "plate_selection", "plate_point_placement", "plate_manual"}:
            return
        self.scene.set_member_preview_start(None)
        if mode == "exact":
            self._enable_plate_endpoint_snap()
            self._command_mode = "plate_point_placement"
            self.scene.set_member_placement_mode(True)
            if self._plate_manual_start is not None:
                self._plate_point_vertices = [self._plate_manual_start]
                self._plate_manual_start = None
            start = self._plate_point_vertices[-1] if self._plate_point_vertices else None
            self.scene.set_member_preview_start(start)
            prompt = "Clique nos vértices externos da placa; ENTER fecha o contorno"
        else:
            self._restore_plate_snap()
            self._command_mode = "plate_selection"
            self.scene.set_member_placement_mode(False)
            prompt = "Selecione as barras do contorno; ENTER conclui"
        self.scene.set_plate_manual_segments(self._plate_manual_segments)
        self.scene.set_selection_highlight(self._plate_selection)
        self.history.append(
            f"> <b>Adicionar placa</b> <span style='color:#57606a'>({prompt}; ESC cancela)</span>"
        )

    def _plate_point_placement_point(self, point) -> None:
        coordinates = tuple(float(value) for value in point)
        if self._plate_point_vertices:
            if math.dist(coordinates, self._plate_point_vertices[-1]) <= 1e-8:
                self.history.append(
                    "> <b>Adicionar placa</b> <span style='color:#8c959f'>"
                    "(Cada vértice precisa ser diferente do anterior)</span>"
                )
                return
            if len(self._plate_point_vertices) >= 3 and math.dist(
                coordinates, self._plate_point_vertices[0]
            ) <= 0.002:
                self._finish_plate_point_contour()
                return
        if self._plate_point_vertices:
            self._plate_manual_segments.append((self._plate_point_vertices[-1], coordinates))
        self._plate_point_vertices.append(coordinates)
        self.scene.set_plate_manual_segments(self._plate_manual_segments)
        self.scene.set_member_preview_start(coordinates)
        self.history.append(
            f"> <b>Adicionar placa</b> <span style='color:#57606a'>"
            f"(Vértice {len(self._plate_point_vertices)} definido; ENTER fecha o contorno)</span>"
        )
        try:
            plate_contour(self._plate_segments + self._plate_manual_segments)
        except ValueError:
            return
        self._finish_plate_point_contour()

    def _finish_plate_point_contour(self) -> None:
        segments = self._plate_segments + self._plate_manual_segments
        if len({point for segment in segments for point in segment}) < 3:
            self.history.append(
                "> <b>Adicionar placa</b> <span style='color:#8c959f'>"
                "(Defina pelo menos três vértices e pressione ENTER para fechar)</span>"
            )
            return
        try:
            contour = plate_contour(segments, close_automatically=True)
            contour = tuple(self.model.node_coordinates(*point) for point in contour)
            contour = plate_contour(zip(contour, (*contour[1:], contour[0])))
        except ValueError as error:
            self.history.append(
                f"> <b>Adicionar placa</b> <span style='color:#8c959f'>({escape(str(error))})</span>"
            )
            return
        self._create_plate(contour)

    def _plate_add_selection(self, kind: str, name: str) -> None:
        target = (kind, name)
        if kind not in {"bar", "rigid_bar"} or target in self._plate_selection:
            self.scene.set_selection_highlight(self._plate_selection)
            return
        element = (self.model.bars if kind == "bar" else self.model.rigid_bars).get(name)
        if element is None:
            return
        a, b = (self.model.nodes[element.start_node], self.model.nodes[element.end_node])
        segment = ((a.x, a.y, a.z), (b.x, b.y, b.z))
        segments = self._plate_segments + self._plate_manual_segments
        if any(
            all(math.dist(point, endpoint) < 1e-8 for point, endpoint in zip(segment, old))
            or all(math.dist(point, endpoint) < 1e-8 for point, endpoint in zip(segment, reversed(old)))
            for old in segments
        ) or any(
            sum(math.dist(point, endpoint) < 1e-8 for old in segments for endpoint in old) >= 2
            for point in segment
        ):
            self.history.append(
                "> <b>Adicionar placa</b> <span style='color:#8c959f'>"
                "(A barra repetiria uma aresta ou criaria uma ramificação)</span>"
            )
            self.scene.set_selection_highlight(self._plate_selection)
            return
        self._plate_selection.append(target)
        self._plate_segments.append(segment)
        # The next coordinate chain starts with a new click after selecting a bar.
        self._plate_point_vertices = []
        self._plate_manual_start = None
        self.selected_elements = list(self._plate_selection)
        self.selected = target
        self.scene.set_selection_highlight(self._plate_selection)
        self.history.append(
            f"> <b>Adicionar placa</b> <span style='color:#57606a'>"
            f"(Barra {escape(name)} selecionada; selecione a próxima ou pressione ENTER)</span>"
        )
        try:
            contour = plate_contour(self._plate_segments + self._plate_manual_segments)
        except ValueError:
            return
        self._create_plate(contour)

    def _finish_plate_selection(self) -> None:
        segments = self._plate_segments + self._plate_manual_segments
        if not segments:
            self.history.append(
                "> <b>Adicionar placa</b> <span style='color:#8c959f'>(Selecione as barras do contorno)</span>"
            )
            return
        if self.plate_closure_mode == "automatico":
            choice = "automatic"
        else:
            dialog = PlateClosureDialog(self)
            dialog.move(self.geometry().center() - dialog.rect().center())
            dialog.exec()
            choice = dialog.choice
        if choice == "automatic":
            try:
                contour = plate_contour(segments, close_automatically=True)
            except ValueError as error:
                self.history.append(f"> <b>Adicionar placa</b> <span style='color:#8c959f'>({escape(str(error))})</span>")
                return
            self._create_plate(contour)
        elif choice == "manual":
            self._command_mode = "plate_manual"
            self._enable_plate_endpoint_snap()
            self.scene.set_member_placement_mode(True)
            self.history.append(
                "> <b>Adicionar placa</b> <span style='color:#57606a'>"
                "(Clique em duas extremidades livres para ligá-las; ESC cancela)</span>"
            )
            self.scene.plotter.setFocus()
        else:
            self.cancel_member_placement()

    def _plate_manual_point(self, point) -> None:
        segments = self._plate_segments + self._plate_manual_segments
        points = [p for segment in segments for p in segment]
        free = [p for p in points if sum(math.dist(p, q) < 1e-8 for q in points) == 1]
        if not free:
            return
        nearest = min(free, key=lambda p: math.dist(p, point))
        if math.dist(nearest, point) > 0.002:
            self.history.append(
                "> <b>Adicionar placa</b> <span style='color:#8c959f'>(Selecione uma extremidade livre)</span>"
            )
            return
        if self._plate_manual_start is None:
            self._plate_manual_start = nearest
            self.scene.set_member_preview_start(nearest)
            self.history.append(
                "> <b>Adicionar placa</b> <span style='color:#57606a'>(Selecione outra extremidade livre)</span>"
            )
            return
        if math.dist(self._plate_manual_start, nearest) < 1e-8:
            return
        new_segment = (self._plate_manual_start, nearest)
        candidate = self._plate_segments + self._plate_manual_segments + [new_segment]
        remaining = len(free) - 2
        reachable = {self._plate_manual_start}
        while True:
            extended = reachable | {
                endpoint for a, b in segments for endpoint, other in ((a, b), (b, a))
                if any(math.dist(other, point) < 1e-8 for point in reachable)
            }
            if extended == reachable:
                break
            reachable = extended
        if remaining and any(math.dist(nearest, point) < 1e-8 for point in reachable):
            self.history.append(
                "> <b>Adicionar placa</b> <span style='color:#8c959f'>"
                "(Esta ligação fecharia apenas parte do contorno)</span>"
            )
            self.scene.set_member_preview_start(None)
            self._plate_manual_start = None
            return
        if remaining == 0:
            try:
                plate_contour(candidate)
            except ValueError as error:
                self.history.append(f"> <b>Adicionar placa</b> <span style='color:#8c959f'>({escape(str(error))})</span>")
                self.scene.set_member_preview_start(None)
                self._plate_manual_start = None
                return
        self._plate_manual_segments.append(new_segment)
        self._plate_manual_start = None
        self.scene.set_member_preview_start(None)
        self.scene.set_plate_manual_segments(self._plate_manual_segments)
        try:
            contour = plate_contour(self._plate_segments + self._plate_manual_segments)
        except ValueError as error:
            self.history.append(
                "> <b>Adicionar placa</b> <span style='color:#57606a'>"
                f"({escape(str(error))} Selecione outras extremidades livres)</span>"
            )
            return
        self._create_plate(contour)

    def _create_plate(self, contour) -> None:
        material = self.plate_placement_editor.material
        if not material:
            self.history.append(
                "> <b>Adicionar placa</b> <span style='color:#8c959f'>"
                "(Selecione um material)</span>"
            )
            return
        try:
            supports = self._plate_selection
            plate = self.model.add_plate(
                contour,
                supports=supports,
                material=material,
                thickness_mm=self.plate_placement_editor.thickness_mm.value(),
                restrictions=self.plate_placement_editor.restrictions,
                restriction_stiffness=(
                    self.plate_placement_editor.restriction_stiffness
                ),
                restriction_directions=(
                    self.plate_placement_editor.restriction_directions
                ),
            )
        except ValueError as error:
            self.history.append(f"> <b>Adicionar placa</b> <span style='color:#8c959f'>({escape(str(error))})</span>")
            return
        self._command_mode = None
        self.plate_placement_editor.hide()
        self._restore_plate_snap()
        self.scene.set_member_preview_start(None)
        self.scene.set_member_placement_mode(False)
        self.scene.set_plate_manual_segments([])
        self.clear_selection()
        self.scene.render_model(self.model)
        self.history.append(f"> <b>Adicionar placa</b> <span style='color:#57606a'>(Placa {escape(plate.name)} criada)</span>")

    def _restore_plate_snap(self) -> None:
        if self._plate_saved_endpoint_snap is not None:
            self.scene._snap_types["endpoint"] = self._plate_saved_endpoint_snap
            self._plate_saved_endpoint_snap = None
        if self._plate_split_saved_snap_types is not None:
            for kind, enabled in self._plate_split_saved_snap_types.items():
                self.scene.set_snap_type_enabled(kind, enabled)
            self._plate_split_saved_snap_types = None
            self._plate_split_source = None
            self._plate_split_points = []

    def _enable_plate_endpoint_snap(self) -> None:
        """Keep plate placement attached to existing structural vertices."""
        if self._plate_saved_endpoint_snap is None:
            self._plate_saved_endpoint_snap = self.scene._snap_types["endpoint"]
        self.scene._snap_types["endpoint"] = True

    def _handle_interface_command(self, command: str) -> bool:
        """Dispatch one-word commands that mirror visible interface buttons."""
        text = command.strip()
        parts = text.split()
        name = parts[0].casefold() if parts else ""
        if name not in self._interface_commands:
            return False
        if len(parts) != 1:
            self.history.append(
                f"> <b>{escape(text)}</b> "
                "<span style='color:#8c959f'>(Este comando não aceita argumentos.)</span>"
            )
            return True

        geometry_visibility = {
            "grid": "grid",
            "axes": "reference-axes",
            "nodelabels": "node",
            "memberlabels": "bar",
            "platelabels": "plate",
            "localaxes": "axes",
            "nodes": "nodes",
            "solids": "solid",
            "releases": "releases",
            "semirigid": "semirigid",
            "supports": "supports",
            "components": "components",
        }
        action_visibility = {
            "nodeforce": "node_forces",
            "nodemoment": "node_moments",
            "memberforce": "member_forces",
            "membermoment": "member_moments",
            "platepressure": "plate_pressures",
        }
        command_label = escape(name.upper())

        if name == "plate":
            self.palette.show_group("Geometria")
            self.start_plate_placement()
            return True

        if name == "scene":
            self.palette.show_group("Geometria")
            self.top_icon_palette.scene_button.toggle()
            self.history.append(f"> <b>{command_label}</b>")
            return True

        if name == "group" and self.palette.active_group == "Memorial":
            self.start_group_verification_elements()
            return True

        if name == "ungroup":
            self.palette.show_group("Memorial")
            self.start_ungroup_verification_elements()
            return True

        if name in geometry_visibility:
            self.palette.show_group("Geometria")
            self.top_icon_palette.toggle_visibility_command(geometry_visibility[name])
            self.history.append(f"> <b>{command_label}</b>")
            return True

        if name in action_visibility:
            self.palette.show_group("Ações")
            self.action_top_palette.toggle_action_visibility_command(action_visibility[name])
            self.history.append(f"> <b>{command_label}</b>")
            return True

        callbacks = {
            "bar": ("Geometria", self.start_member_placement),
            "split": ("Geometria", self.start_split_member),
            "splitplate": ("Geometria", self.start_split_plate),
            "joinplates": ("Geometria", self.start_join_plates),
            "join": ("Geometria", self.start_join_members),
            "rigid": ("Geometria", self.start_rigid_bar_placement),
            "copy": ("Geometria", self.start_copy_elements),
            "move": ("Geometria", self.start_move_elements),
            "cprop": ("Geometria", self.start_copy_member_properties),
            "measure": ("Geometria", self.start_measurement),
            "configaxes": ("Geometria", self.toggle_axes_panel),
            "configreference": ("Geometria", self.toggle_reference_panel),
            "group": ("Ações", self.open_action_groups),
            "action": ("Ações", self.start_load_command),
            "load": ("Ações", self.start_load_command),
            "selfweight": ("Ações", self.start_selfweight_command),
            "combinations": ("Análise", self.open_combinations),
            "analyze": ("Análise", self.process_analysis),
            "verify": ("Memorial", self.verify_model),
            "report": ("Memorial", self.open_structure_report),
        }
        target = callbacks.get(name)
        if target is None:
            return False
        self.palette.show_group(target[0])
        target[1]()
        if name in {"configaxes", "configreference", "group", "combinations", "analyze", "verify"}:
            self.history.append(f"> <b>{command_label}</b>")
        return True

    def handle_command(self, command: str) -> None:
        if self._handle_interface_command(command):
            return
        self.member_placement_editor.hide()
        had_model_geometry = bool(self.model.nodes)
        command_name = command.strip().casefold().split(maxsplit=1)[0] if command.strip() else ""
        split_source = self.command_session.split_member_name
        self._member_placement_start = None
        self.scene.set_member_placement_mode(False)
        if command.strip().casefold() in {"load", "selfweight"} and self.command_session.pending is None:
            self.palette.show_group("Ações")
        response = self.command_session.submit(command)
        self._command_mode = self.command_session.pending
        escaped = escape(response.command)
        if response.level == "instruction":
            self.history.append(
                f"> <b>{escaped}</b> <span style='color:#57606a'>({escape(response.message)})</span>"
            )
        elif response.level == "error":
            self.history.append(
                f"> <b>{escaped}</b> <span style='color:#8c959f'>({escape(response.message)})</span>"
            )
        elif response.split_member_names:
            self.history.append(
                f"> <b>{escaped}</b> <span style='color:#57606a'>({escape(response.message)})</span>"
            )
        else:
            self.history.append(f"> <b>{escaped}</b>")
        if response.remove_selfweight:
            self.action_service.remove_selfweight(self.selected_action_name or "")
            self.refresh_action_palette()
            self.refresh_scene()
        elif response.selfweights:
            self.action_service.replace_action_with_selfweight(
                self.selected_action_name or "",
                tuple((weight.target, weight.value) for weight in response.selfweights),
            )
            self.refresh_action_palette()
            self.refresh_scene()
        elif response.distributed_member_forces:
            for load in response.distributed_member_forces:
                self.action_service.add_member_distributed_force(
                    load.target, load.direction, load.initial, load.final,
                    self.selected_action_name or "", load.reference,
                )
            self.refresh_scene()
        elif response.member_moments:
            for moment in response.member_moments:
                self.action_service.add_member_moment(
                    moment.target, moment.direction, moment.value, self.selected_action_name or "",
                )
            self.refresh_scene()
        elif response.node_forces:
            for force in response.node_forces:
                self.action_service.add_node_force(
                    force.target, force.direction, force.value, self.selected_action_name or "",
                )
            self.refresh_scene()
        elif response.node_moments:
            for moment in response.node_moments:
                self.action_service.add_node_moment(
                    moment.target, moment.direction, moment.value, self.selected_action_name or "",
                )
            self.refresh_scene()
        elif response.model_changed:
            if split_source is not None and self.selected == ("bar", split_source):
                self.clear_selection()
            self.normalize_member_directions_if_enabled()
            self.refresh_action_palette()
            self.refresh_analysis_palette()
            self.refresh_scene(
                fit_camera=(
                    not had_model_geometry and command_name in self._initial_framing_commands
                ),
            )

    def _current_placement_snap_target(self) -> tuple[str, str] | None:
        target = self.scene._placement_snap_element
        if target is not None:
            return target
        # Preserve compatibility with member-only placement integrations.
        member_name = self.scene._placement_snap_member_name
        return ("bar", member_name) if member_name is not None else None

    def _split_snapped_element_at_point(
        self, target: tuple[str, str], coordinates: tuple[float, float, float],
    ) -> str | None:
        kind, name = target
        if kind == "rigid_bar":
            node_names, _rigid_names = self.model_service.split_rigid_bar_at_point(
                name, coordinates,
            )
        else:
            node_names, _member_names = self.model_service.split_member_at_point(
                name, coordinates,
            )
        return node_names[0] if node_names else self._node_at_coordinates(coordinates)

    def _handle_member_placement_point(self, point: object) -> None:
        """Advance the two-click graphical member placement flow."""
        if self._command_mode == "stair_custom_geometry_placement":
            self._handle_stair_custom_geometry_point(point)
            return
        if self._command_mode == "plate_manual":
            self._plate_manual_point(tuple(float(value) for value in point))
            return
        if self._command_mode == "plate_point_placement":
            self._plate_point_placement_point(tuple(float(value) for value in point))
            return
        if self._command_mode == "split_plate_placement":
            self._split_plate_placement_point(tuple(float(value) for value in point))
            return
        if self._command_mode != "member_placement":
            return
        coordinates = tuple(float(value) for value in point)
        if self._member_placement_start is None:
            self._member_placement_start = coordinates
            self._member_placement_start_snap_target = self._current_placement_snap_target()
            self._member_placement_start_snap_member_name = (
                self._member_placement_start_snap_target[1]
                if self._member_placement_start_snap_target is not None
                and self._member_placement_start_snap_target[0] == "bar" else None
            )
            self.scene.set_member_preview_start(coordinates)
            self._show_member_placement_prompt()
            return

        start = self._member_placement_start
        if self.model.node_coordinates(*start) == self.model.node_coordinates(*coordinates):
            self.history.append(
                "> <b>Adicionar barra</b> "
                "<span style='color:#8c959f'>(O segundo ponto deve ser diferente do ponto inicial.)</span>"
            )
            return

        snapped_points = (
            ("inicial", self._member_placement_start_snap_target, start),
            ("final", self._current_placement_snap_target(), coordinates),
        )
        split_mode = self.member_intermediate_snap_split_mode
        split_decisions: list[tuple[str, tuple[str, str], tuple[float, float, float]]] = []
        for node_label, target, snap_point in snapped_points:
            if target is None:
                continue
            should_split = split_mode == "sim"
            if split_mode == "perguntar":
                dialog = MemberSnapSplitDialog(target[1], node_label, self)
                dialog.move(self.geometry().center() - dialog.rect().center())
                should_split = dialog.exec() == QDialog.DialogCode.Accepted and dialog.should_split
            if should_split:
                split_decisions.append((node_label, target, snap_point))

        start_node_name = None
        end_node_name = None
        try:
            for node_label, target, snap_point in split_decisions:
                node_name = self._split_snapped_element_at_point(target, snap_point)
                if node_label == "inicial":
                    start_node_name = node_name
                else:
                    end_node_name = node_name
            start_name, end_name, member_name = self._create_graphical_member(
                start, coordinates,
                start_node_name=start_node_name, end_node_name=end_node_name,
            )
        except ValueError as error:
            self.history.append(
                f"> <b>Adicionar barra</b> <span style='color:#8c959f'>({escape(str(error))})</span>"
            )
            if self.member_placement_editor.point_mode == "midpoint":
                self._show_member_placement_prompt()
            return

        self._member_placement_start = None
        self._member_placement_start_snap_member_name = None
        self._member_placement_start_snap_target = None
        self.command_session.cancel()
        self._command_mode = "member_placement"
        self.scene.set_member_preview_start(None)
        self.scene.set_member_placement_mode(True, point_mode=self.member_placement_editor.point_mode)
        self.history.append(
            f"> <b>Adicionar barra</b> <span style='color:#57606a'>"
            f"(Barra {escape(member_name)} criada entre {escape(start_name)} e {escape(end_name)})</span>"
        )
        self._show_member_placement_prompt()
        self.refresh_action_palette()
        self.refresh_analysis_palette()
        # The point signal is deferred until VTK processes the mouse release.
        # Keep the scene rebuild queued as well so the next terrain orbit
        # always starts from a fully finished camera gesture.
        QTimer.singleShot(0, self.refresh_scene)

    def _handle_node_placement_point(self, point: object) -> None:
        """Create one node and keep the graphical node tool active."""
        if self._command_mode != "node_placement":
            return
        coordinates = tuple(float(value) for value in point)
        node_name = self._node_at_coordinates(coordinates)
        if node_name is not None:
            self.history.append(
                f"> <b>Adicionar nó</b> <span style='color:#8c959f'>"
                f"(O nó {escape(node_name)} já existe nessa posição)</span>"
            )
            return

        try:
            node_name = self.model_service.next_node_name()
            self.model_service.create_node(*coordinates, name=node_name)
        except ValueError as error:
            self.history.append(
                f"> <b>Adicionar nó</b> <span style='color:#8c959f'>({escape(str(error))})</span>"
            )
            return

        self.command_session.cancel()
        self._command_mode = "node_placement"
        self.scene.set_node_placement_mode(True)
        self.history.append(
            f"> <b>Adicionar nó</b> <span style='color:#57606a'>"
            f"(Nó {escape(node_name)} criado em "
            f"X {coordinates[0]:.3f} m, Y {coordinates[1]:.3f} m, Z {coordinates[2]:.3f} m)</span>"
        )
        self.history.append(
            "> <b>Adicionar nó</b> <span style='color:#57606a'>(Clique na posição do próximo nó)</span>"
        )
        self.refresh_action_palette()
        self.refresh_analysis_palette()
        QTimer.singleShot(0, self.refresh_scene)

    def _handle_reference_axis_placement_point(self, point: object) -> None:
        """Store the picked coordinate and keep requesting axes until cancelled."""
        if self._command_mode != "reference_axis_placement":
            return
        direction = self._reference_axis_placement_direction
        if direction is None:
            return
        coordinates = tuple(float(value) for value in point)
        if not self.axes_panel.add_axis_from_point(direction, coordinates):
            self.history.append(
                f"> <b>Definir eixos {direction}</b> "
                f"<span style='color:#8c959f'>(Já existe um eixo {direction} com essa coordenada ou rótulo; escolha outro ponto)</span>"
            )
            return
        value = round(coordinates[{"X": 0, "Y": 1, "Z": 2}[direction]], 3)
        self.history.append(
            f"> <b>Definir eixos {direction}</b> "
            f"<span style='color:#57606a'>(Eixo definido em {direction} = {value:.3f} m; clique para definir o próximo)</span>"
        )
        QTimer.singleShot(0, self.refresh_scene)

    def _handle_rigid_bar_placement_point(self, point: object) -> None:
        """Advance the two-click graphical rigid-bar placement flow."""
        if self._command_mode != "rigid_bar_placement":
            return
        coordinates = tuple(float(value) for value in point)
        if self._member_placement_start is None:
            self._member_placement_start = coordinates
            self._member_placement_start_snap_target = self._current_placement_snap_target()
            self._member_placement_start_snap_member_name = (
                self._member_placement_start_snap_target[1]
                if self._member_placement_start_snap_target is not None
                and self._member_placement_start_snap_target[0] == "bar" else None
            )
            self.scene.set_member_preview_start(coordinates)
            self.history.append(
                "> <b>Adicionar barra rígida</b> "
                "<span style='color:#57606a'>(Clique na posição final da barra rígida)</span>"
            )
            return

        start = self._member_placement_start
        if self.model.node_coordinates(*start) == self.model.node_coordinates(*coordinates):
            self.history.append(
                "> <b>Adicionar barra rígida</b> "
                "<span style='color:#8c959f'>(O segundo ponto deve ser diferente do ponto inicial.)</span>"
            )
            return
        snapped_points = (
            ("inicial", self._member_placement_start_snap_target, start),
            ("final", self._current_placement_snap_target(), coordinates),
        )
        split_decisions: list[tuple[str, tuple[str, str], tuple[float, float, float]]] = []
        split_mode = self.member_intermediate_snap_split_mode
        for node_label, target, snap_point in snapped_points:
            if target is None:
                continue
            should_split = split_mode == "sim"
            if split_mode == "perguntar":
                dialog = MemberSnapSplitDialog(target[1], node_label, self)
                dialog.move(self.geometry().center() - dialog.rect().center())
                should_split = dialog.exec() == QDialog.DialogCode.Accepted and dialog.should_split
            if should_split:
                split_decisions.append((node_label, target, snap_point))

        try:
            for _node_label, target, snap_point in split_decisions:
                self._split_snapped_element_at_point(target, snap_point)
            start_name, end_name, rigid_name = self._create_graphical_rigid_bar(start, coordinates)
        except ValueError as error:
            self.history.append(
                f"> <b>Adicionar barra rígida</b> "
                f"<span style='color:#8c959f'>({escape(str(error))})</span>"
            )
            return

        self._member_placement_start = None
        self._member_placement_start_snap_member_name = None
        self._member_placement_start_snap_target = None
        self.command_session.cancel()
        self._command_mode = "rigid_bar_placement"
        self.scene.set_member_preview_start(None)
        self.scene.set_member_placement_mode(True)
        self.history.append(
            f"> <b>Adicionar barra rígida</b> <span style='color:#57606a'>"
            f"(Barra rígida {escape(rigid_name)} criada entre "
            f"{escape(start_name)} e {escape(end_name)})</span>"
        )
        self.history.append(
            "> <b>Adicionar barra rígida</b> "
            "<span style='color:#57606a'>(Clique na posição inicial da próxima barra rígida)</span>"
        )
        self.refresh_action_palette()
        self.refresh_analysis_palette()
        QTimer.singleShot(0, self.refresh_scene)

    def _handle_measurement_point(self, point: object) -> None:
        """Collect two transient points and close the measurement tool."""
        if self._command_mode != "measurement":
            return
        coordinates = tuple(float(value) for value in point)
        if self.scene.measurement_start is None:
            self.scene.set_measurement_start(coordinates)
            self.history.append(
                "> <b>Medir</b> "
                "<span style='color:#57606a'>(Clique no ponto final da medição)</span>"
            )
            return

        start = self.scene.measurement_start
        if start is not None:
            delta = tuple(end - begin for begin, end in zip(start, coordinates))
            length = math.hypot(*delta)
            values = (length, *delta)
            formatted = tuple(
                f"{0.0 if abs(value) < 0.0005 else value:.3f} m"
                for value in values
            )
            self.history.append(
                "> <b>Medir</b> "
                "<span style='color:#57606a'>"
                f"(Δ: {formatted[0]}; ΔX: {formatted[1]}; "
                f"ΔY: {formatted[2]}; ΔZ: {formatted[3]})</span>"
            )
        self._command_mode = None
        self.scene.set_measurement_start(None)
        self.scene.set_measurement_mode(False)

    def cancel_member_placement(self) -> None:
        if getattr(self, "_command_mode", None) in {
            "move_elements_selection", "move_elements_reference_placement", "move_elements_destination_placement",
        }:
            self.command_session.cancel()
            self._command_mode = None
            self._move_elements_selection = []
            self._move_elements_reference = None
            self.scene.cancel_ctrl_selection()
            self.scene.set_member_preview_start(None)
            self.scene.set_member_placement_mode(False)
            self.clear_selection()
            self.history.append("> <b>Mover</b> (Operação cancelada)")
            return
        workspace = getattr(self, "project_sheet_workspace", None)
        if workspace is not None and workspace.cancel_identification_resize():
            return
        if workspace is not None and workspace.cancel_member_break_drag():
            return
        """Cancel the active graphical geometry launch."""
        workspace = self.project_sheet_workspace
        if workspace._annotation_mode is not None:
            kind = workspace._annotation_mode
            workspace.set_sheet_text_mode(False) if kind == "text" else workspace.set_sheet_line_mode(False)
            workspace.annotation_finished.emit(kind, True)
            return
        self.member_placement_editor.hide()
        self.plate_placement_editor.hide()
        if self._command_mode == "stair_custom_geometry_placement":
            self._cancel_stair_custom_geometry_capture()
            return
        if self._command_mode == "project_sheet_weld":
            self.project_weld_tool.finish()
            return
        if self._command_mode == "project_sheet_member_break":
            self._finish_project_member_break(canceled=True)
            return
        if self._command_mode == "project_sheet_detail_identifier":
            self.project_sheet_workspace.set_detail_identifier_mode(False)
            self._finish_project_detail_identifier(canceled=True)
        if self._command_mode == "project_sheet_section":
            self.project_sheet_workspace.set_section_mode(False)
            self._finish_project_section(canceled=True)
            return
        if self._command_mode == "project_sheet_elevation_identifier":
            self.project_sheet_workspace._finish_elevation_identifier_mode(True)
            return
        if self._command_mode in {
            "project_sheet_aligned_dimension", "project_sheet_orthogonal_dimension",
            "project_sheet_angular_dimension", "project_sheet_level_dimension",
        }:
            self.project_sheet_workspace.set_dimension_mode(False)
            self._finish_project_view_dimension(canceled=True)
            return
        if self._command_mode == "project_sheet_identification":
            self._finish_project_view_identification(canceled=True)
            return
        if self._command_mode in {
            "project_sheet_element_visibility_hide",
            "project_sheet_element_visibility_reveal",
            "project_sheet_element_visibility_reveal_all",
        }:
            self.project_sheet_workspace.set_element_visibility_mode(None)
            self._finish_project_sheet_visibility(canceled=True)
            return
        if self._command_mode in {"split_plate_selection", "split_plate_placement"}:
            self._finish_split_plate_mode()
            self.clear_selection()
            self.history.append(
                "> <b>Dividir placa</b> <span style='color:#8c959f'>(Operação cancelada)</span>"
            )
            return
        if self._command_mode == "join_plate_selection":
            self._command_mode = None
            self.clear_selection()
            self.history.append(
                "> <b>Unir placas</b> <span style='color:#8c959f'>(Operação cancelada)</span>"
            )
            return
        if self._command_mode in {"plate_selection", "plate_manual", "plate_point_placement"}:
            self._command_mode = None
            self._restore_plate_snap()
            self._plate_selection = []
            self._plate_segments = []
            self._plate_manual_segments = []
            self._plate_manual_start = None
            self._plate_point_vertices = []
            self.scene.set_member_preview_start(None)
            self.scene.set_member_placement_mode(False)
            self.scene.set_plate_manual_segments([])
            self.clear_selection()
            self.history.append(
                "> <b>Adicionar placa</b> <span style='color:#8c959f'>(Operação cancelada)</span>"
            )
            return
        if self._command_mode == "connect_member_ends_selection":
            self.scene.set_node_component_pick_through(False)
            self._command_mode = None
            self._connect_member_ends_first_bar = None
            self.clear_selection()
            self.history.append(
                "> <b>Conectar extremidades</b> "
                "<span style='color:#8c959f'>(Operação cancelada)</span>"
            )
            return
        if self._command_mode in {
            "detail_subtraction_target_selection", "detail_subtraction_cutter_selection",
        }:
            self.scene.set_node_component_pick_through(False)
            self._command_mode = None
            self._detail_subtraction_target = None
            self.clear_selection()
            self.history.append(
                "> <b>Subtrair trecho</b> "
                "<span style='color:#8c959f'>(Operação cancelada)</span>"
            )
            return
        if self._command_mode in {
            "detail_end_cut_target_selection", "detail_end_cut_face_selection",
        }:
            self.scene.set_node_component_pick_through(False)
            self.scene.set_detail_end_cut_target(None)
            self._detail_end_cut_target = None
            self._detail_end_cut_reference_faces = []
            self._command_mode = None
            self.clear_selection()
            self.history.append(
                "> <b>Subtrair extremidade</b> "
                "<span style='color:#8c959f'>(Operação cancelada)</span>"
            )
            return
        if self._command_mode in {
            "endpoint_alignment_bar_selection", "endpoint_alignment_face_selection",
        }:
            self.scene.set_node_component_pick_through(False)
            self._command_mode = None
            self._endpoint_alignment_source = None
            self.scene.set_endpoint_alignment_target(None)
            self.clear_selection()
            self.history.append(
                "> <b>Alinhar extremidade</b> "
                "<span style='color:#8c959f'>(Operação cancelada)</span>"
            )
            return
        if self._command_mode in {
            "face_alignment_source_selection", "face_alignment_reference_selection",
        }:
            self.scene.set_node_component_pick_through(False)
            self._command_mode = None
            self._face_alignment_source = None
            self._face_alignment_source_hit = None
            self.scene.set_face_alignment_mode(False)
            self.clear_selection()
            self.history.append(
                "> <b>Alinhar faces</b> <span style='color:#8c959f'>(Operação cancelada)</span>"
            )
            return
        if self._command_mode == "detail_plane_placement":
            self._command_mode = None
            self._detail_plane_points = []
            self.scene.set_detail_plane_point_mode(False)
            self.history.append(
                "> <b>Adicionar plano</b> <span style='color:#8c959f'>(Operação cancelada)</span>"
            )
            self._restore_project_mode_after_detail_plane()
            QTimer.singleShot(0, self.open_detailing_views)
            return
        if self._command_mode == "reference_axis_placement":
            self._command_mode = None
            self._reference_axis_placement_direction = None
            self.scene.set_node_placement_mode(False)
            self.history.append(
                "> <b>Definir eixos</b> <span style='color:#8c959f'>(Operação cancelada)</span>"
            )
            return
        if self._command_mode in {"scene_hide_selection", "scene_reveal_selection"}:
            self._command_mode = None
            self.scene.set_scene_selection_mode(None)
            self.clear_selection()
            self.history.append(
                "> <b>Cena</b> <span style='color:#8c959f'>(Seleção cancelada)</span>"
            )
            return
        if self._command_mode == "action_selection":
            self._pending_action_launch = None
            self._command_mode = None
            self.history.append(
                "> <b>Adicionar ação</b> "
                "<span style='color:#8c959f'>(Lançamento cancelado)</span>"
            )
            return
        if self._command_mode in {
            "split_member_selection", "reverse_member_selection", "join_member_selection",
            "copy_member_properties_selection", "copy_elements_selection",
            "copy_elements_reference_placement", "copy_elements_destination_placement",
            "verification_group_selection", "verification_ungroup_selection",
        }:
            labels = {
                "reverse_member_selection": "Inverter barra",
                "join_member_selection": "Unir barras",
                "copy_member_properties_selection": "Copiar propriedades",
                "verification_group_selection": "Agrupar barras",
                "verification_ungroup_selection": "Desagrupar barras",
                "copy_elements_selection": "Copiar",
                "copy_elements_reference_placement": "Copiar",
                "copy_elements_destination_placement": "Copiar",
            }
            copy_elements_active = self._command_mode.startswith("copy_elements_")
            split_member_active = self._command_mode == "split_member_selection"
            label = labels.get(self._command_mode, "Dividir barra")
            self.command_session.cancel()
            self._command_mode = None
            self._join_member_first = None
            self._copy_properties_reference = None
            self._copy_elements_selection = []
            self._copy_elements_reference = None
            self.member_property_copy_panel.hide()
            if split_member_active:
                self.split_member_dialog.hide()
            if copy_elements_active:
                self.scene.set_member_preview_start(None)
                self.scene.set_member_placement_mode(False)
                self.scene.set_selection_highlight(())
                self.clear_selection()
            if label in {"Agrupar barras", "Desagrupar barras"}:
                self.scene.cancel_ctrl_selection()
                self.clear_selection()
            result_message = (
                "Comando encerrado" if copy_elements_active else "Operação cancelada"
            )
            self.history.append(
                f"> <b>{label}</b> "
                f"<span style='color:#8c959f'>({result_message})</span>"
            )
            return
        if self._command_mode == "measurement":
            self._command_mode = None
            self.scene.set_measurement_start(None)
            self.scene.set_measurement_mode(False)
            self.history.append(
                "> <b>Medir</b> "
                "<span style='color:#8c959f'>(Medição cancelada)</span>"
            )
            return
        if self._command_mode not in {
            "member_placement", "node_placement", "rigid_bar_placement",
        }:
            return
        labels = {
            "member_placement": "Adicionar barra",
            "node_placement": "Adicionar nó",
            "rigid_bar_placement": "Adicionar barra rígida",
        }
        label = labels[self._command_mode]
        self._member_placement_start = None
        self._member_placement_start_snap_member_name = None
        self._member_placement_start_snap_target = None
        self._command_mode = None
        self.command_session.cancel()
        self.scene.set_member_placement_mode(False)
        self.history.append(
            f"> <b>{label}</b> "
            "<span style='color:#8c959f'>(Lançamento cancelado)</span>"
        )

    def _create_graphical_member(
        self,
        start: tuple[float, float, float],
        end: tuple[float, float, float],
        *,
        start_node_name: str | None = None,
        end_node_name: str | None = None,
    ) -> tuple[str, str, str]:
        start = self.model.node_coordinates(*start)
        end = self.model.node_coordinates(*end)
        tolerance = self.model.coordinate_tolerance
        if all(abs(start[index] - end[index]) <= tolerance for index in range(3)):
            raise ValueError("O segundo ponto deve ser diferente do ponto inicial.")

        # Resolve each endpoint against the model first, even when the caller
        # supplies a node created by an intermediate-snap split. This keeps
        # the launched member attached to an existing coincident node instead
        # of allowing an override name to bypass coordinate de-duplication.
        start_name = self._node_at_coordinates(start) or start_node_name
        end_name = self._node_at_coordinates(end) or end_node_name
        created_nodes: list[str] = []
        try:
            if start_name is None:
                start_name = self.model_service.next_node_name()
                self.model_service.create_node(*start, name=start_name)
                created_nodes.append(start_name)
            if end_name is None:
                end_name = self.model_service.next_node_name()
                self.model_service.create_node(*end, name=end_name)
                created_nodes.append(end_name)
            member_name = self.model_service.next_member_name()
            template = (
                self.member_placement_editor.template
                if self._command_mode == "member_placement" else None
            )
            self.model_service.create_member(start_name, end_name, name=member_name, template=template)
            self.normalize_member_directions_if_enabled()
        except ValueError:
            for node_name in reversed(created_nodes):
                self.model_service.remove_node(node_name)
            raise
        return start_name, end_name, member_name

    def _create_graphical_rigid_bar(
        self,
        start: tuple[float, float, float],
        end: tuple[float, float, float],
    ) -> tuple[str, str, str]:
        start = self.model.node_coordinates(*start)
        end = self.model.node_coordinates(*end)
        tolerance = self.model.coordinate_tolerance
        if all(abs(start[index] - end[index]) <= tolerance for index in range(3)):
            raise ValueError("O segundo ponto deve ser diferente do ponto inicial.")

        start_name = self._node_at_coordinates(start)
        end_name = self._node_at_coordinates(end)
        created_nodes: list[str] = []
        try:
            if start_name is None:
                start_name = self.model_service.next_node_name()
                self.model_service.create_node(*start, name=start_name)
                created_nodes.append(start_name)
            if end_name is None:
                end_name = self.model_service.next_node_name()
                self.model_service.create_node(*end, name=end_name)
                created_nodes.append(end_name)
            rigid = self.model_service.create_rigid_bar(start_name, end_name)
        except ValueError:
            for node_name in reversed(created_nodes):
                self.model_service.remove_node(node_name)
            raise
        return start_name, end_name, rigid.name

    def _node_at_coordinates(self, coordinates: tuple[float, float, float]) -> str | None:
        coordinates = self.model.node_coordinates(*coordinates)
        tolerance = self.model.coordinate_tolerance
        for name, node in self.model.nodes.items():
            if all(
                abs(coordinate - node_coordinate) <= tolerance
                for coordinate, node_coordinate in zip(coordinates, (node.x, node.y, node.z))
            ):
                return name
        return None


    def _apply_pending_action(self, kind: str, name: str, *, refresh: bool = True) -> None:
        launch = self._pending_action_launch
        if launch is None:
            return
        target_kind, reference, values = launch
        if kind != target_kind:
            expected = {"node": "nó", "bar": "barra", "plate": "placa"}[target_kind]
            self.history.append(
                "> <b>Adicionar ação</b> "
                f"<span style='color:#8c959f'>(Selecione apenas {expected})</span>"
            )
            return
        load_case = self.selected_action_name or ""
        if not load_case:
            self.cancel_member_placement()
            self.show_error("Selecione uma ação ativa antes de lançar um carregamento.")
            return
        if self.action_service.has_selfweight(load_case):
            self.cancel_member_placement()
            self.show_error("A ação atual está restrita apenas a cargas de peso próprio.")
            return

        try:
            if target_kind == "node":
                for label, components in values.items():
                    axis = label[-1]
                    value = components[0]
                    if label.startswith("F"):
                        self.action_service.add_node_force(name, axis, value, load_case)
                    else:
                        self.action_service.add_node_moment(name, axis, value, load_case)
            elif target_kind == "plate":
                x = values.get("PX", (0.0,))
                y = values.get("PY", (0.0,))
                self.action_service.add_plate_surface_pressure_profiles(
                    name, x[0], x[-1], y[0], y[-1], load_case,
                )
            else:
                for label, components in values.items():
                    axis = label[-1]
                    if label.startswith("F"):
                        initial, final = (
                            components if len(components) == 2
                            else (components[0], components[0])
                        )
                        self.action_service.add_member_distributed_force(
                            name, axis, initial, final, load_case, reference,
                        )
                    elif reference == "local":
                        self.action_service.add_member_moment(
                            name, axis, components[0], load_case,
                        )
        except ValueError as error:
            self.history.append(
                f"> <b>Adicionar ação</b> <span style='color:#8c959f'>({escape(str(error))})</span>"
            )
            return

        self.history.append(
            f"> <b>Adicionar ação</b> <span style='color:#57606a'>"
            f"(Ação lançada em {escape(name)})</span>"
        )
        if refresh:
            self.refresh_action_palette()
            self.refresh_scene()


    def select_element(self, kind: str, name: str, center: object) -> None:
        if self.palette.active_group == "Análise":
            return
        if self._command_mode == "plate_selection":
            self._plate_add_selection(kind, name)
            return
        if self._command_mode == "split_plate_selection":
            if kind != "plate" or name not in self.model.plates:
                self.history.append(
                    "> <b>Dividir placa</b> <span style='color:#8c959f'>"
                    "(Selecione uma placa)</span>"
                )
                return
            self.selected = (kind, name)
            self.selected_elements = [(kind, name)]
            self.scene.set_selection_highlight(self.selected_elements)
            self._begin_split_plate_points(name)
            return
        if self._command_mode == "join_plate_selection":
            targets = tuple(dict.fromkeys(
                target for target in (*self.selected_elements, (kind, name))
                if target[0] == "plate" and target[1] in self.model.plates
            ))
            self.selected_elements = list(targets)
            self.selected = targets[-1] if targets else None
            self.scene.set_selection_highlight(targets)
            self.properties.hide()
            self.history.append(
                "> <span style='color:#57606a'>"
                f"({len(targets)} placa(s) selecionada(s); pressione ENTER para unir)</span>"
            )
            return
        if self._command_mode == "detail_end_cut_target_selection":
            if kind != "bar":
                self.history.append(
                    "> <b>Subtrair extremidade</b> "
                    "<span style='color:#8c959f'>(Selecione uma barra)</span>"
                )
                self.clear_selection()
                return
            self._detail_end_cut_target = name
            self._detail_end_cut_reference_faces = []
            self._command_mode = "detail_end_cut_face_selection"
            self.clear_selection()
            self.scene.set_detail_end_cut_target(name)
            self.history.append(
                "> <b>Subtrair extremidade</b> "
                "<span style='color:#57606a'>(Selecione uma face; Ctrl+clique adiciona outras; "
                "pressione Enter para aplicar; Esc cancela)</span>"
            )
            self.scene.plotter.setFocus()
            return
        if self._command_mode in {
            "detail_subtraction_target_selection", "detail_subtraction_cutter_selection",
        }:
            if kind not in {"bar", "plate"}:
                self.history.append(
                    "> <b>Subtrair trecho</b> "
                    "<span style='color:#8c959f'>(Selecione uma barra ou placa)</span>"
                )
                self.clear_selection()
                return
            if self._command_mode == "detail_subtraction_target_selection":
                self._detail_subtraction_target = (kind, name)
                self._command_mode = "detail_subtraction_cutter_selection"
                self.clear_selection()
                self.history.append(
                    "> <b>Subtrair trecho</b> "
                    "<span style='color:#57606a'>(Selecione o elemento que servirá de cortador; "
                    "o alvo pode receber outros cortes; Esc encerra)</span>"
                )
                self.scene.plotter.setFocus()
                return
            target = self._detail_subtraction_target
            if target is None:
                self._command_mode = "detail_subtraction_target_selection"
                self.clear_selection()
                return
            if target == (kind, name):
                self.history.append(
                    "> <b>Subtrair trecho</b> "
                    "<span style='color:#8c959f'>(Escolha um elemento cortador diferente do alvo)</span>"
                )
                self.clear_selection()
                return
            try:
                self.model_service.add_detail_subtraction(*target, kind, name)
            except ValueError as error:
                self.history.append(
                    f"> <b>Subtrair trecho</b> "
                    f"<span style='color:#8c959f'>({escape(str(error))})</span>"
                )
                self.clear_selection()
                return
            self.refresh_scene()
            self.clear_selection()
            if (*target, kind, name) in self.scene._detail_subtraction_failures:
                target_element = (
                    self.model.bars[target[1]] if target[0] == "bar"
                    else self.model.plates[target[1]]
                )
                self.model.update_detail_subtractions(
                    *target,
                    tuple(
                        reference for reference in target_element.detail_subtractions
                        if reference != (kind, name)
                    ),
                )
                self.refresh_scene()
                self.history.append(
                    "> <b>Subtrair trecho</b> "
                    "<span style='color:#8c959f'>(Não foi possível gerar um corte válido; "
                    "a geometria original foi preservada)</span>"
                )
                self.scene.plotter.setFocus()
                return
            self.history.append(
                "> <b>Subtrair trecho</b> <span style='color:#57606a'>"
                f"(Corte de {escape(name)} aplicado em {escape(target[1])}; "
                "selecione outro cortador ou pressione Esc)</span>"
            )
            self.scene.plotter.setFocus()
            return
        self.axes_panel.hide()
        self.reference_panel.hide()
        self.selected = kind, name
        self.selected_elements = [(kind, name)]
        if self._command_mode == "connect_member_ends_selection":
            if kind != "bar":
                self.history.append(
                    "> <b>Conectar extremidades</b> "
                    "<span style='color:#8c959f'>(Selecione uma barra)</span>"
                )
                self.clear_selection()
                return
            if self._connect_member_ends_first_bar is None:
                self._connect_member_ends_first_bar = name
                self.clear_selection()
                self.history.append(
                    "> <b>Conectar extremidades</b> "
                    "<span style='color:#57606a'>(Selecione a segunda barra ou grupo ligado ao primeiro; Esc cancela)</span>"
                )
                self.scene.plotter.setFocus()
                return
            first_names = set(self._detailing_group_member_names(self._connect_member_ends_first_bar))
            second_names = set(self._detailing_group_member_names(name))
            if first_names.intersection(second_names):
                self.history.append(
                    "> <b>Conectar extremidades</b> "
                    "<span style='color:#8c959f'>(Selecione outra barra ou grupo)</span>"
                )
                self.clear_selection()
                return
            first_name = self._connect_member_ends_first_bar
            first_group = self._detailing_group_member_names(first_name)
            second_group = self._detailing_group_member_names(name)
            first_outer_faces = group_endpoint_faces(self.model, first_group).values()
            second_outer_faces = group_endpoint_faces(self.model, second_group).values()
            first_outer_nodes = {
                (member, self.model.bars[member].start_node if index == 0
                 else self.model.bars[member].end_node)
                for member, index in first_outer_faces
            }
            second_outer_nodes = {
                (member, self.model.bars[member].start_node if index == 0
                 else self.model.bars[member].end_node)
                for member, index in second_outer_faces
            }
            connected_pairs = []
            for first_member in first_group:
                first_bar = self.model.bars[first_member]
                for second_member in second_group:
                    second_bar = self.model.bars[second_member]
                    shared = set((first_bar.start_node, first_bar.end_node)).intersection(
                        (second_bar.start_node, second_bar.end_node)
                    )
                    if len(shared) != 1:
                        continue
                    shared_node = next(iter(shared))
                    if (
                        (first_member, shared_node) in first_outer_nodes
                        and (second_member, shared_node) in second_outer_nodes
                    ):
                        connected_pairs.append((first_member, second_member))
            if len(connected_pairs) != 1:
                self.history.append(
                    "> <b>Conectar extremidades</b> "
                    "<span style='color:#8c959f'>(Os elementos devem compartilhar uma única extremidade de conexão)</span>"
                )
                self.clear_selection()
                return
            if not self._connect_member_end_faces(*connected_pairs[0]):
                self.clear_selection()
            return
        if self._command_mode == "endpoint_alignment_bar_selection":
            if kind not in {"bar", "plate"}:
                self.history.append(
                    "> <b>Alinhar extremidade</b> "
                    "<span style='color:#8c959f'>(Selecione uma barra ou placa)</span>"
                )
                self.clear_selection()
                return
            self._endpoint_alignment_source = (kind, name)
            self._command_mode = "endpoint_alignment_face_selection"
            self.clear_selection()
            self.scene.set_endpoint_alignment_target(name)
            self.history.append(
                "> <b>Alinhar extremidade</b> "
                "<span style='color:#57606a'>(Selecione uma face de barra, placa, chapa de base ou degrau; Esc cancela)</span>"
            )
            self.scene.plotter.setFocus()
            return
        if self._command_mode == "verification_ungroup_selection":
            if kind != "bar":
                self.history.append("> <b>Desagrupar barras</b> <span style='color:#8c959f'>(Selecione uma barra que pertença a um grupo)</span>")
                return
            try:
                group = self.model.ungroup_verification_elements(name)
            except ValueError as error:
                self.history.append(f"> <b>Desagrupar barras</b> <span style='color:#8c959f'>({escape(str(error))})</span>")
                return
            self._command_mode = None
            self.history.append(
                "> <b>Desagrupar barras</b> <span style='color:#57606a'>"
                f"({len(group['members'])} barras desagrupadas)</span>"
            )
            self.clear_selection()
            self.refresh_scene()
            return
        if self._command_mode in {"scene_hide_selection", "scene_reveal_selection"}:
            return
        if self._command_mode == "action_selection":
            self._apply_pending_action(kind, name)
            self.clear_selection()
            return
        if self._command_mode == "verification_group_selection":
            self._selection_changed(self.scene._selected_elements)
            return
        if self._command_mode == "split_member_selection":
            if kind != "bar":
                self.history.append(
                    "> <b>Dividir barra</b> "
                    "<span style='color:#8c959f'>(Selecione uma barra, não um nó ou uma barra rígida)</span>"
                )
            else:
                self._command_mode = None
                self.split_member_dialog.open_for_member(name)
                return
        elif self._command_mode == "reverse_member_selection":
            if kind != "bar":
                self.history.append(
                    "> <b>Inverter barra</b> "
                    "<span style='color:#8c959f'>(Selecione uma barra, não um nó ou barra rígida)</span>"
                )
            else:
                self._reverse_member(name)
        elif self._command_mode == "join_member_selection":
            if kind != "bar":
                self.history.append(
                    "> <b>Unir barras</b> "
                    "<span style='color:#8c959f'>(Selecione uma barra, não um nó ou barra rígida)</span>"
                )
            elif self._join_member_first is None:
                self._join_member_first = name
                self.history.append(
                    "> <b>Unir barras</b> "
                    "<span style='color:#57606a'>(Selecione a segunda barra)</span>"
                )
            elif name == self._join_member_first:
                self.history.append(
                    "> <b>Unir barras</b> "
                    "<span style='color:#8c959f'>(Selecione uma segunda barra diferente)</span>"
                )
            else:
                self._join_members(self._join_member_first, name)
        elif self._command_mode in {"copy_elements_selection", "move_elements_selection"}:
            self._selection_changed(((kind, name),))
            return
        elif self._command_mode == "copy_member_properties_selection":
            if kind != self.member_property_copy_panel.kind:
                self.history.append("> <b>Copiar propriedades</b> (Selecione o tipo de elemento indicado no painel)")
            elif self._copy_properties_reference is None:
                self._copy_properties_reference = name
                self.clear_selection()
                self.history.append(
                    "> <b>Copiar propriedades</b> "
                    "<span style='color:#57606a'>(Selecione um destino ou use Ctrl e ENTER para vários destinos)</span>"
                )
            elif name == self._copy_properties_reference:
                self.history.append(
                    "> <b>Copiar propriedades</b> "
                    "<span style='color:#8c959f'>(Selecione um destino diferente)</span>"
                )
            else:
                self._copy_member_properties(self._copy_properties_reference, name)
                self.clear_selection()
        if self.selected is not None and self._command_mode != "split_member_selection":
            if kind == "bar" and self.palette.active_group in {"Memorial", "Detalhamento"}:
                group = self.model.verification_group_for(name)
                if group is not None:
                    self.selected_elements = [("bar", member) for member in group["members"]]
                    self.scene.set_selection_highlight(self.selected_elements)
            self.refresh_selected_property_panel(self.palette.active_group)

    def _selection_changed(self, elements: tuple[tuple[str, str], ...]) -> None:
        if self.palette.active_group == "Análise":
            self.clear_selection()
            return
        if self._command_mode == "plate_selection":
            for kind, name in elements:
                if self._command_mode == "plate_selection":
                    self._plate_add_selection(kind, name)
            return
        if self._command_mode == "join_plate_selection":
            targets = tuple(dict.fromkeys(
                (kind, name) for kind, name in elements
                if kind == "plate" and name in self.model.plates
            ))
            self.selected_elements = list(targets)
            self.selected = targets[-1] if targets else None
            self.scene.set_selection_highlight(targets)
            self.properties.hide()
            self.history.append(
                "> <span style='color:#57606a'>"
                f"({len(targets)} placa(s) selecionada(s); pressione ENTER para unir)</span>"
            )
            return
        if self.palette.active_group == "Detalhamento":
            expanded = list(elements)
            seen = set(expanded)
            for kind, member_name in elements:
                if kind != "bar":
                    continue
                group = self.model.verification_group_for(member_name)
                if group is None:
                    continue
                for group_member in group["members"]:
                    target = ("bar", group_member)
                    if target not in seen:
                        expanded.append(target)
                        seen.add(target)
            elements = tuple(expanded)
        if self._command_mode in {"scene_hide_selection", "scene_reveal_selection"}:
            self.selected_elements = [
                target for target in elements if target[0] in {"bar", "rigid_bar", "plate"}
            ]
            self.selected = self.selected_elements[-1] if self.selected_elements else None
            return
        if self._command_mode in {
            "copy_elements_selection", "move_elements_selection", "copy_member_properties_selection", "split_member_selection",
            "reverse_member_selection", "join_member_selection", "action_selection", "verification_group_selection",
            "verification_ungroup_selection",
        }:
            kinds = {"node", "bar", "rigid_bar", "plate"} if self._command_mode in {"copy_elements_selection", "move_elements_selection"} else {"bar"}
            if self._command_mode == "copy_member_properties_selection":
                kinds = {self.member_property_copy_panel.kind}
            if self._command_mode == "action_selection" and self._pending_action_launch is not None:
                kinds = {self._pending_action_launch[0]}
            targets = tuple(target for target in elements if target[0] in kinds)
            self.selected_elements = list(targets)
            self.selected = targets[-1] if targets else None
            if self._command_mode == "copy_elements_selection":
                self._copy_elements_selection = list(targets)
            self.scene.set_selection_highlight(targets)
            self.properties.hide()
            self.history.append(
                "> <span style='color:#57606a'>"
                f"({len(targets)} elemento(s) selecionado(s); pressione ENTER para confirmar)</span>"
            )
            return
        if self._command_mode is not None:
            return
        self.selected_elements = list(elements)
        self.selected = elements[-1] if elements else None
        if self.selected is None:
            self.clear_selection()
        else:
            self.axes_panel.hide()
            self.reference_panel.hide()
            self.refresh_selected_property_panel(self.palette.active_group)

    def refresh_selected_property_panel(self, section: str | None) -> None:
        """Rebuild the open inspector when the work section changes."""
        if self.view_stack.currentWidget() in (self.verification_calculator, self.structure_report_preview):
            self.properties.hide()
            return
        active_section = section or "Geometria"
        if active_section == "Análise":
            self.clear_selection()
            return
        if active_section != "Geometria" and hasattr(self, "section_panel") and self.section_panel.isVisible():
            self.close_section_panel()
        if active_section != "Geometria" and hasattr(self, "displacement_panel") and self.displacement_panel.isVisible():
            self.close_displacement_panel()
        if active_section != "Memorial" and hasattr(self, "calculation_properties_panel"):
            self.close_calculation_properties_panel(self.properties._calculation_properties_button)
        if self.selected is not None and hasattr(self, "properties"):
            self.properties.show_for(
                *self.selected, active_section,
                selection=self.selected_elements or [self.selected],
            )
            if active_section == "Geometria" and self.selected[0] == "bar":
                member_name = self.selected[1]
                if self.section_panel.isVisible():
                    family = self.section_panel._section_family
                    names = self.properties._selected_names("bar")
                    if names and all(self.model.bars[name].section == family for name in names):
                        self.section_panel.configure_for(member_name, family)
                        self.properties._section_settings_button.setChecked(True)
                    else:
                        self.close_section_panel()
                if self.displacement_panel.isVisible():
                    self.displacement_panel.configure_for(member_name)
                    self.properties._displacement_settings_button.setChecked(True)
            elif active_section == "Memorial" and self.selected[0] == "bar":
                if self.calculation_properties_panel.isVisible():
                    names = self.properties._selected_names("bar")
                    if names:
                        self.calculation_properties_panel.configure_for(names)
                        self.properties._calculation_properties_button.setChecked(True)
                    else:
                        self.close_calculation_properties_panel()
            elif active_section == "Detalhamento" and self.selected[0] == "plate":
                if self.displacement_panel.isVisible():
                    self.displacement_panel.configure_for_plate(self.selected[1])
                    self.properties._displacement_settings_button.setChecked(True)
            elif active_section == "Geometria":
                self.close_section_panel()
                self.close_displacement_panel()

    def _empty_scene_clicked(self) -> None:
        if self._command_mode == "plate_selection":
            self.scene.set_selection_highlight(self._plate_selection)
            return
        self.clear_selection()

    def clear_selection(self) -> None:
        self.selected = None
        self.selected_elements = []
        self.close_subtractions_panel()
        if self.scene._selected_elements:
            self.scene.set_selection_highlight(())
        self.properties.hide()
        self.section_panel.hide()
        self.displacement_panel.hide()
        self.calculation_properties_panel.hide()
        self.axes_panel.hide()
        self.reference_panel.hide()
        if self._command_mode == "copy_elements_selection":
            self._copy_elements_selection = []

    def delete_selected(self) -> None:
        """Delete selected elements, removing members before their endpoint nodes."""
        focus = QApplication.focusWidget()
        if isinstance(focus, (QLineEdit, QComboBox, QAbstractSpinBox)):
            return
        if (
            self._detailing_project_mode
            and self.project_sheet_workspace.delete_selected_dimension()
        ):
            return
        if self._detailing_project_mode:
            if self.project_sheet_workspace.delete_selected_sheet_table():
                return
            if self.project_sheet_workspace.delete_selected_sheet_text():
                return
            if self.project_sheet_workspace.delete_selected_sheet_line():
                return
            if self.project_sheet_workspace.delete_selected_elevation_identifier():
                return
            if self.project_sheet_workspace.delete_selected_detail_identifier():
                return
            if self.project_sheet_workspace.delete_selected_section():
                return
            if self.project_sheet_workspace.delete_selected_identification():
                return
            index = self.project_sheet_workspace._selected_view_index
            if index is not None:
                self.project_sheets_palette.remove_view_from_active_sheet(index)
            return
        if self.selected is None:
            return
        targets = self.selected_elements or [self.selected]
        ordered = sorted(targets, key=lambda item: item[0] == "node")
        for kind, name in ordered:
            if kind == "node" and any(
                member.start_node == name or member.end_node == name
                for member in self.model.bars.values()
            ):
                continue
            if kind == "node" and any(
                rigid.start_node == name or rigid.end_node == name
                for rigid in self.model.rigid_bars.values()
            ):
                continue
            try:
                if kind == "node":
                    self.model_service.remove_node(name)
                elif kind == "bar":
                    self.model_service.remove_member(name)
                elif kind == "rigid_bar":
                    self.model_service.remove_rigid_bar(name)
                elif kind == "plate":
                    self.model.remove_plate(name)
                else:
                    continue
            except ValueError as error:
                self.show_error(str(error))
                continue
            if kind == "plate":
                self.scene.render_model(self.model)
            else:
                self.scene.remove_element(kind, name)
        self.clear_selection()



    def new_model(self) -> None:
        if not self._confirm_pending_changes():
            return
        self._reset_model_state()
        self.show_editor()

    def close_project(self) -> None:
        """Fecha o modelo atual e retorna à Home, mantendo a aplicação aberta."""
        if not self._confirm_pending_changes():
            return
        self._reset_model_state()
        self.show_home()

    def _reset_model_state(self) -> None:
        self._restore_plate_snap()
        self._plate_selection = []
        self._plate_segments = []
        self._plate_manual_segments = []
        self._plate_manual_start = None
        self._plate_point_vertices = []
        self.plate_placement_editor.hide()
        self.member_placement_editor.reset()
        self.reference_panel.hide()
        self.split_member_dialog.hide()
        self.axes_panel.discard()
        self.model.clear()
        self._restore_memorial_preview()
        self.scene.apply_model_view_state(self.model.scene_visibility)
        self.verification_top_palette.sync_model_view_state()
        for option, visible in self.model.scene_visibility.items():
            self.top_icon_palette.set_view_option(option, visible)
        self.scene.set_scene_selection_mode(None)
        self.top_icon_palette.reload_scene_views()
        self.section_profiles.clear()
        self.section_geometry.clear()
        self.command_session.cancel()
        self._command_mode = None
        self._member_placement_start = None
        self._join_member_first = None
        self._copy_properties_reference = None
        self._copy_elements_selection = []
        self._copy_elements_reference = None
        self._pending_action_launch = None
        if hasattr(self, "member_property_copy_panel"):
            self.member_property_copy_panel.hide()
        self.scene.set_member_placement_mode(False)
        self.scene.set_selection_highlight(())
        self.clear_selection()
        self.current_path = None
        self._set_model_display_name("Novo modelo")
        self._restore_detailing_state()
        self._import_save_path = None
        self._saved_revision = self.model.revision
        self._saved_view_revision = self.model.view_revision
        self.refresh_action_palette()
        self.refresh_analysis_palette()
        self.refresh_scene(fit_camera=True)

    def save_model(self) -> None:
        if self.current_path is None:
            self.save_model_as()
            return
        self._save_model_to(self.current_path)

    def save_model_as(self) -> None:
        """Escolhe um novo caminho e salva o modelo nesse arquivo."""
        suggested_name = (
            str(self.current_path) if self.current_path else
            str(self._import_save_path) if self._import_save_path else "modelo.osa"
        )
        path, _ = QFileDialog.getSaveFileName(
            self, "Salvar modelo como", suggested_name, self._project_file_filter,
        )
        if not path:
            return
        selected_path = Path(path)
        if selected_path.suffix.casefold() != ".osa":
            selected_path = selected_path.with_suffix(".osa")
        self._save_model_to(selected_path)

    def export_project_pdf(self, *, preliminary: bool = False) -> None:
        workspace = self.project_sheet_workspace
        if not workspace._linework_update_label.isHidden():
            self.show_error("Aguarde a atualização das vistas antes de exportar a folha.")
            return
        directory = (self.current_path.parent if self.current_path else Path.home())
        directory = Path(self._program_settings.value("detailing/pdfDirectory", str(directory)))
        suffix = " - Preliminar" if preliminary else ""
        suggested = directory / f"{workspace._sheet_name}{suffix}.pdf"
        filename, _ = QFileDialog.getSaveFileName(
            self, "Exportar projeto preliminar para PDF" if preliminary else "Exportar projeto para PDF",
            str(suggested), "Arquivo PDF (*.pdf)",
        )
        if not filename:
            return
        path = Path(filename)
        if path.suffix.casefold() != ".pdf":
            path = path.with_suffix(".pdf")
            if path.exists() and QMessageBox.question(
                self, "Substituir arquivo", f"O arquivo {path.name} já existe. Deseja substituí-lo?",
            ) != QMessageBox.StandardButton.Yes:
                return
        try:
            from .project_sheet_pdf import export_sheet_pdf
            export_sheet_pdf(workspace, path, preliminary=preliminary)
        except (OSError, ValueError, RuntimeError) as error:
            self.show_error(f"Não foi possível exportar o PDF: {error}")
            return
        self._program_settings.setValue("detailing/pdfDirectory", str(path.parent))
        DetailingExportSuccessDialog(self, "Arquivo PDF exportado com sucesso").exec()

    def export_model_dxf(self) -> None:
        """Exporta o modelo unifilar para DXF, sem a geometria dos sólidos."""
        if not self.model.bars:
            QMessageBox.information(self, "Modelo sem barras", "O modelo não possui barras para exportar.")
            return
        suggested_name = f"{self.current_path.stem}.dxf" if self.current_path else "modelo.dxf"
        filename, _ = QFileDialog.getSaveFileName(
            self,
            "Exportar modelo para DXF",
            suggested_name,
            "Desenho DXF (*.dxf)",
        )
        if not filename:
            return
        path = Path(filename)
        if path.suffix.casefold() != ".dxf":
            path = path.with_suffix(".dxf")
        try:
            from osa.exporters.model_dxf import export_model_to_dxf

            export_model_to_dxf(path, self.model)
        except (OSError, ValueError) as error:
            QMessageBox.warning(
                self,
                "Falha ao exportar modelo",
                f"Não foi possível salvar o modelo em DXF:\n{error}",
            )
            return
        DetailingExportSuccessDialog(self, "Modelo exportado com sucesso").exec()

    def _save_model_to(self, path: str | Path) -> None:
        try:
            self._store_detailing_state()
            thumbnail = ThumbnailService.generate(self.model)
            self.project_service.save(path, thumbnail=thumbnail)
            self.current_path = Path(path)
            self._set_model_display_name(self.current_path.stem)
            self._saved_revision = self.model.revision
            self._saved_view_revision = self.model.view_revision
            self.home.store.add(self.current_path)
            self.home.refresh()
        except (OSError, ValueError) as error:
            self.show_error(f"Não foi possível salvar o arquivo: {error}")

    def open_model(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Abrir modelo", "", self._open_file_filter)
        if path:
            self._open_model_path(path)

    def _open_model_path(self, path: str | Path) -> None:
        path = Path(path)
        if path.suffix.casefold() != ".osa":
            self.show_error("Abrir modelo aceita arquivos .osa. Para projetos de outros softwares, use Importar modelo.")
            return
        self._load_model_path(path, importing=False)

    def import_model(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Importar modelo", "", self._import_file_filter)
        if path:
            self._import_model_path(path)

    def _import_model_path(self, path: str | Path) -> None:
        path = Path(path)
        if not is_import_path(path):
            self.show_error("Selecione um projeto PRJ .prj/.prj.zip. Para arquivos .osa, use Abrir modelo.")
            return
        self._load_model_path(path, importing=True)

    def _load_model_path(self, path: str | Path, *, importing: bool) -> None:
        if not self._confirm_pending_changes():
            return
        if self._project_load_thread is not None or self._project_loading_path is not None:
            return
        path = Path(path)
        import_options = None
        if importing:
            dialog = PrjImportDialog(path, self)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            import_options = dialog.options()

        thread = QThread(self)
        worker = ProjectLoadWorker(
            path,
            normalize_member_directions=self._member_direction_normalization_enabled,
            solid_members_visible=self.scene._solid_members_preference,
            solid_positioning_enabled=self.palette.active_group == "Detalhamento",
            reference_plane=self.scene._reference_plane_mode,
            preferred_plane_level=self.scene._reference_plane_z,
            import_options=import_options,
        )
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.loaded.connect(self._project_load_succeeded, Qt.ConnectionType.QueuedConnection)
        worker.failed.connect(self._project_load_failed, Qt.ConnectionType.QueuedConnection)
        worker.progress.connect(self._project_load_stage, Qt.ConnectionType.QueuedConnection)
        worker.loaded.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(self._project_load_thread_finished)
        self._project_load_thread = thread
        self._project_load_worker = worker
        self._project_loading_path = path
        self._project_loading_importing = importing
        self._project_loading_report = None
        self.centralWidget().setEnabled(False)
        self._project_loading_action_states = [(action, action.isEnabled()) for action in self.actions()]
        for action, _enabled in self._project_loading_action_states:
            action.setEnabled(False)
        operation = "importação" if importing else "abertura"
        self._project_loading_overlay.setWindowTitle(
            "Importando modelo" if importing else "Abrindo modelo"
        )
        self._project_loading_title.setText(
            "Importando modelo..." if importing else "Abrindo modelo…"
        )
        self._project_loading_description.setText(f"Preparando a {operation} do modelo…")
        self._project_loading_overlay.adjustSize()
        self._project_loading_overlay.move(
            self.geometry().center() - self._project_loading_overlay.rect().center()
        )
        self._project_loading_overlay.show()
        self._project_loading_overlay.raise_()
        QTimer.singleShot(0, thread.start)

    @Slot(object, object)
    def _project_load_succeeded(
        self, loaded_model: StructuralModel, prepared_geometry,
    ) -> None:
        path = self._project_loading_path
        if path is None:
            self._project_loading_overlay.hide()
            return
        importing = self._project_loading_importing
        report = self._project_load_worker.report if self._project_load_worker is not None else None
        try:
            self.axes_panel.discard()
            self.reference_panel.hide()
            self.plate_placement_editor.hide()
            self.member_placement_editor.reset()
            with self._model_access_lock:
                previous_revision = loaded_model.revision
                loaded_model.revision = self.model.revision + 1
                loaded_model.analysis_results = [
                    replace(result, model_revision=loaded_model.revision)
                    if result.model_revision == previous_revision else result
                    for result in loaded_model.analysis_results
                ]
                loaded_model.view_revision = self.model.view_revision + 1
                self.model.__dict__.update(loaded_model.__dict__)
            self.scene.apply_model_view_state(self.model.scene_visibility)
            self.verification_top_palette.sync_model_view_state()
            for option, visible in self.model.scene_visibility.items():
                self.top_icon_palette.set_view_option(option, visible)
            self._restore_detailing_state()
            self.scene.set_scene_selection_mode(None, render=False)
            self.top_icon_palette.reload_scene_views()
            self.section_profiles = {
                name: member.profile for name, member in self.model.bars.items() if member.profile
            }
            self.section_geometry = {
                name: member.geometry_dict() for name, member in self.model.bars.items()
                if member.section_geometry
            }
            self.command_session.cancel()
            self._command_mode = None
            self._member_placement_start = None
            self._join_member_first = None
            self._copy_properties_reference = None
            self._copy_elements_selection = []
            self._copy_elements_reference = None
            self._pending_action_launch = None
            self.split_member_dialog.hide()
            self.member_property_copy_panel.hide()
            self.scene.set_member_placement_mode(False)
            self.scene.set_selection_highlight(())
            self.clear_selection()
            self.current_path = None if importing else path
            if importing:
                original_name = path.name[:-4] if path.name.casefold().endswith(".zip") else path.name
                self._import_save_path = path.with_name(Path(original_name).stem + ".osa")
                self._set_model_display_name(Path(original_name).stem)
            else:
                self._import_save_path = None
                self._set_model_display_name(path.stem)
                self.home.store.add(path)
            self._saved_revision = self.model.revision - 1 if importing else self.model.revision
            self._saved_view_revision = self.model.view_revision
            self.home.refresh()
            self.refresh_action_palette()
            self.refresh_analysis_palette()
            self._project_loading_description.setText("Exibindo a estrutura e os identificadores…")
            self._restore_memorial_preview()
            self._project_scene_revision = self.model.revision
            self._project_loading_report = report
            self._project_scene_steps = self.scene.render_model_steps(
                self.model, preserve_camera=False, prepared_geometry=prepared_geometry,
            )
            self._project_scene_timer.start()
        except Exception as error:  # noqa: BLE001 - always release the loading UI on setup errors
            self._project_load_failed(str(error))

    @Slot()
    def _advance_project_scene(self) -> None:
        if self._project_scene_steps is None:
            return
        try:
            if self.model.revision != self._project_scene_revision:
                raise RuntimeError("O modelo foi alterado durante sua abertura.")
            next(self._project_scene_steps)
        except StopIteration:
            report = self._project_loading_report
            path = self._project_loading_path
            self.properties.update_delete_button_state()
            self.palette.show_group("Geometria")
            self.show_editor()
            self._finish_project_loading()
            if report and path is not None:
                counts = report["counts"]
                self.history.append(
                    "> <b>Importação PRJ</b> "
                    f"{escape(path.name)} — {counts['nodes']} nós, "
                    f"{counts['members']} barras, {counts['rigid_links']} ligações rígidas. "
                    "Salvar cria um modelo .osa."
                )
                ImportReportDialog(report, self).exec()
        except Exception as error:  # noqa: BLE001 - recover the UI after a failed scene install
            self._project_load_failed(str(error))

    def _finish_project_loading(self) -> None:
        self._project_scene_timer.stop()
        self._project_scene_steps = None
        self._project_scene_revision = None
        self._project_loading_overlay.hide()
        self._project_loading_path = None
        self._project_loading_importing = False
        self._project_loading_report = None
        self.centralWidget().setEnabled(True)
        for action, enabled in self._project_loading_action_states:
            action.setEnabled(enabled)
        self._project_loading_action_states.clear()

    @Slot(str)
    def _project_load_stage(self, message: str) -> None:
        self._project_loading_description.setText(message)

    @Slot(str)
    def _project_load_failed(self, message: str) -> None:
        operation = "importar" if self._project_loading_importing else "abrir"
        self._finish_project_loading()
        self.show_error(f"Não foi possível {operation} o modelo: {message}")

    @Slot()
    def _project_load_thread_finished(self) -> None:
        thread = self._project_load_thread
        self._project_load_worker = None
        self._project_load_thread = None
        if thread is not None:
            thread.deleteLater()

    def _create_project_loading_overlay(self) -> None:
        overlay = _ProjectLoadingDialog(self)
        overlay.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        overlay.setModal(True)
        overlay.setWindowTitle("Abrindo modelo")
        overlay.setStyleSheet(
            "QDialog { background: #ffffff; border: 1px solid #d0d7de; border-radius: 0px; }"
        )
        overlay.setObjectName("projectLoadingOverlay")
        layout = QVBoxLayout(overlay)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(14)
        title = QLabel("Abrindo modelo…", overlay)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("font-size: 17px; font-weight: 600; color: #24292f; border: 0;")
        self._project_loading_title = title
        description = QLabel("Aguarde enquanto os dados são carregados.", overlay)
        description.setAlignment(Qt.AlignmentFlag.AlignCenter)
        description.setStyleSheet("font-size: 13px; color: #57606a; border: 0;")
        description.setWordWrap(True)
        self._project_loading_description = description
        progress = LoadingIndicator(overlay)
        layout.addWidget(title)
        layout.addWidget(description)
        layout.addWidget(progress)
        overlay.setFixedWidth(400)
        overlay.hide()
        self._project_loading_overlay = overlay

    def _has_unsaved_changes(self) -> bool:
        return (
            self.model.revision != self._saved_revision
            or self.model.view_revision != self._saved_view_revision
        )

    def _confirm_pending_changes(self) -> bool:
        """Pergunta como tratar alterações antes de substituir ou fechar o modelo."""
        if not self._has_unsaved_changes():
            return True

        dialog = UnsavedChangesDialog(self)
        dialog.exec()

        if dialog.choice == UnsavedChangesDialog.SAVE:
            self.save_model()
            return not self._has_unsaved_changes()
        return dialog.choice == UnsavedChangesDialog.DISCARD

    def closeEvent(self, event) -> None:
        if self._project_loading_path is not None or self._project_load_thread is not None:
            event.ignore()
            return
        if self._verification_is_running():
            self._close_after_verification = True
            self.verification_panel.status.setText("Aguardando o fim da verificação para fechar…")
            self.verification_panel.show()
            event.ignore()
            return
        if self._confirm_pending_changes():
            cancel_linework = getattr(self, "_sheet_linework_cancel", None)
            if cancel_linework is not None:
                cancel_linework.set()
            self.structure_report_preview.pdf_document.close()
            if self._report_preview_temporary_directory is not None:
                self._report_preview_temporary_directory.cleanup()
                self._report_preview_temporary_directory = None
            self._mcp_dispatcher.suspend()
            self._mcp_server.stop()
            event.accept()
        else:
            event.ignore()

    def refresh_scene(self, *, fit_camera: bool = False, prepared_geometry=None) -> None:
        with self._model_access_lock:
            if fit_camera:
                self.scene.render_model(
                    self.model, preserve_camera=False, prepared_geometry=prepared_geometry,
                )
            else:
                self.scene.refresh_model_changes(self.model)
        if self._detail_subtraction_visible_refs:
            self.scene.set_detail_subtraction_previews(self._detail_subtraction_visible_refs)
        self.properties.update_delete_button_state()
        if self.verification_calculator.isVisible():
            self.verification_calculator.refresh()

    def show_home(self) -> None:
        """Exibe a tela inicial sem deixar controles do editor sobrepostos."""
        if self._detailing_project_mode:
            self.detailing_mode_palette.set_detailing_visible(False)
        self.member_placement_editor.hide()
        self.reference_panel.hide()
        self.view_stack.setCurrentWidget(self.home)
        self.title_bar.set_project_actions_enabled(False)
        self.home.refresh()
        self.top_icon_palette.scene_palette.hide()
        for widget in (
            self.palette,
            self.top_icon_palette,
            self.verification_top_palette,
            self.calculator_top_palette,
            self.action_top_palette,
            self.analysis_top_palette,
            self.detailing_top_palette,
            self.detailing_mode_palette,
            self.verification_mode_palette,
            self.memorial_top_palette,
            self.project_sheets_palette,
            self.navigation_button,
            self.sloped_plane_button,
            self.sloped_plane_right_button,
            self.previous_plane_button,
            self.plane_change_button,
            self.next_plane_button,
            self.properties,
            self.displacement_panel,
            self.calculation_properties_panel,
            self.split_member_dialog,
            self.processing_panel,
            self.verification_panel,
            self.command_bar,
            self.history,
        ):
            widget.hide()

    def show_editor(self) -> None:
        """Retorna à cena 3D e restaura seus controles contextuais."""
        self.view_stack.setCurrentWidget(
            self.project_sheet_workspace
            if self._detailing_project_mode
            else self.verification_calculator
            if self._verification_calculator_mode and self.palette.active_group == "Memorial"
            else self.structure_report_preview
            if self._verification_memorial_mode and self.palette.active_group == "Memorial"
            else self.scene
        )
        self.title_bar.set_project_actions_enabled(True)
        for widget in (
            self.palette,
            self.top_icon_palette,
            self.navigation_button,
            self.sloped_plane_button,
            self.sloped_plane_right_button,
            self.previous_plane_button,
            self.plane_change_button,
            self.next_plane_button,
            self.command_bar,
        ):
            widget.show()
        if self._detailing_project_mode or (
            (self._verification_memorial_mode or self._verification_calculator_mode)
            and self.palette.active_group == "Memorial"
        ):
            for control in (
                self.navigation_button,
                self.sloped_plane_button,
                self.sloped_plane_right_button,
                self.previous_plane_button,
                self.plane_change_button,
                self.next_plane_button,
            ):
                control.hide()
        self.top_icon_palette.set_geometry_visible(self.palette.active_group == "Geometria")
        detailing_active = self.palette.active_group == "Detalhamento"
        self.detailing_top_palette.set_detailing_visible(
            detailing_active and not self._detailing_project_mode
        )
        self.detailing_mode_palette.set_detailing_visible(detailing_active)
        verification_active = self.palette.active_group == "Memorial"
        self.verification_mode_palette.set_verification_visible(verification_active)
        self.memorial_top_palette.set_memorial_visible(
            verification_active and self._verification_memorial_mode
        )
        self.verification_top_palette.set_verification_visible(
            verification_active and not (self._verification_memorial_mode or self._verification_calculator_mode)
        )
        self.calculator_top_palette.set_calculator_visible(
            verification_active and self._verification_calculator_mode
        )
        if verification_active and self._verification_memorial_mode:
            self._ensure_structure_report_preview()
        if self._detailing_project_mode:
            self.project_sheets_palette.set_project_mode(True)
        else:
            self.project_sheets_palette.set_project_mode(False)
        self.palette.reposition()
        self.top_icon_palette.reposition()
        self.command_bar.reposition()
        self._reposition_navigation_button()

    def _open_recent_project(self, path: str) -> None:
        self._open_model_path(path)

    def open_manual(self) -> None:
        """Abre a página pública do projeto, que concentra o manual atual."""
        QDesktopServices.openUrl(QUrl(PROJECT_MANUAL_URL))

    def _refresh_after_mcp_change(self) -> None:
        """Atualiza a interface após uma operação recebida pelo MCP local."""
        if self.view_stack.currentWidget() is self.home and self.model.nodes:
            self.show_editor()
        self.normalize_member_directions_if_enabled()
        self.refresh_action_palette()
        self.refresh_analysis_palette()
        self.reference_panel.reload()
        self.refresh_scene()
        self.refresh_selected_property_panel(self.palette.active_group)

    def _apply_mcp_session_change(self, group: str) -> None:
        self.show_editor()
        self.palette.show_group(group)

    def _apply_mcp_detailing_change(self) -> None:
        self._restore_detailing_state()
        self.detailing_mode_palette.set_project_mode(True)
        self.set_detailing_project_mode(True)
        self.show_editor()

    def _apply_mcp_project_saved(self, path) -> None:
        self.current_path = Path(path)
        self._set_model_display_name(self.current_path.stem)
        self._saved_revision = self.model.revision
        self._saved_view_revision = self.model.view_revision

    def _refresh_after_mcp_scene_views_change(self) -> None:
        """Atualiza o seletor e a geometria após operações MCP de vistas."""
        self.top_icon_palette.reload_scene_views()
        self.refresh_scene()

    def _apply_mcp_view_change(self, option: str, visible: bool) -> None:
        setters = {
            "grid_visible": self.scene.set_grid_visible,
            "reference_axes_visible": self.scene.set_reference_axes_visible,
            "local_axes_visible": self.scene.set_local_axes_visible,
            "nodes_visible": self.scene.set_nodes_visible,
            "solid_members_visible": self.scene.set_solid_members_visible,
            "member_releases_visible": self.scene.set_member_releases_visible,
            "semirigid_links_visible": self.scene.set_semirigid_links_visible,
            "node_supports_visible": self.scene.set_node_supports_visible,
            "node_components_visible": self.scene.set_node_components_visible,
        }
        if option in setters:
            setters[option](visible)
        elif option == "node_labels_visible":
            self.scene.set_labels_visible("node", visible)
        elif option == "member_labels_visible":
            self.scene.set_labels_visible("bar", visible)
        elif option == "plate_labels_visible":
            self.scene.set_labels_visible("plate", visible)
        elif option in {
            "node_forces_visible", "node_moments_visible",
            "member_forces_visible", "member_moments_visible",
            "plate_pressures_visible",
        }:
            self.scene.set_action_visibility(option.removesuffix("_visible"), visible)
        else:
            raise ValueError(f"Opção visual desconhecida: {option}")
        self.top_icon_palette.set_view_option(option, visible)
        self.action_top_palette.set_view_option(option, visible)

    def refresh_action_palette(self) -> None:
        """Atualiza o seletor a partir do grupo de ações atualmente ativo."""
        group = self.action_service.selected_group()
        names = tuple(action.name for action in group.actions) if group else ()
        previous = self.selected_action_name
        self.action_top_palette.set_actions(
            names,
            previous,
            self.action_service.selfweight_load_cases(),
        )
        self.selected_action_name = self.action_top_palette.action_selector.currentText() or None
        self.command_session.set_active_load_case(self.selected_action_name)
        self.action_top_palette.set_selfweight_active(
            self.action_service.has_selfweight(self.selected_action_name or "")
        )
        self.scene.set_active_load_case(self.selected_action_name)
        if hasattr(self, "analysis_top_palette"):
            self.refresh_analysis_palette()
        if hasattr(self, "properties"):
            self.refresh_selected_property_panel(self.palette.active_group)

    def prepare_analysis_palette(self) -> None:
        """Ensure default combinations exist before exposing the analysis controls."""
        self.action_service.ensure_default_combinations()
        self.refresh_analysis_palette()

    def refresh_analysis_palette(self) -> None:
        if not self.model.analysis_results and not getattr(self.model, "_preserve_analysis_on_touch", False):
            self._analysis_outdated = False
            self.model._analysis_results_outdated = False
            self.palette.set_analysis_stale(False)
        names = tuple(result.load_reference for result in ResultService(self.model).active_group())
        self.verification_top_palette.verify_button.setEnabled(bool(names))
        if not names:
            # Editing the model invalidates every analysis result.  Clear the
            # remembered result view as well, otherwise reopening the Analysis
            # group can request a stale deformation diagram with no result to
            # render.
            self.selected_analysis_combination = None
            self.analysis_top_palette.reset_result_view()
            self.selected_analysis_diagram = self.analysis_top_palette.diagram_selector.currentData()
        previous = self.selected_analysis_combination
        self.analysis_top_palette.set_combinations(names, previous)
        self.analysis_top_palette.set_analysis_ready(bool(names))
        self.selected_analysis_combination = self.analysis_top_palette.combination_selector.currentText() or None
        self._sync_analysis_result()

    def _select_analysis_combination(self, name: str) -> None:
        self.selected_analysis_combination = name or None
        self._sync_analysis_result()
        self.refresh_selected_property_panel(self.palette.active_group)

    def _select_analysis_diagram(self, name: str) -> None:
        self.selected_analysis_diagram = name or "Normal"
        self._sync_analysis_result()

    def _sync_analysis_result(self) -> None:
        if hasattr(self, "scene"):
            self.scene.set_analysis_result(self.selected_analysis_combination, self.selected_analysis_diagram)

    def _show_analysis_point_result(self, kind: str, name: str, point: object) -> None:
        """Show the active analysis value at a clicked model location."""
        point = np.asarray(point, dtype=float).reshape(3)
        combination = self.selected_analysis_combination
        result = next((item for item in self.model.analysis_results
                       if item.load_reference == combination
                       and item.model_revision == self.model.revision), None)
        if result is None:
            self.scene.hide_analysis_point_result()
            return
        diagram = self.selected_analysis_diagram
        renderer = self.scene._result_renderer
        unit = self.scene._result_unit(diagram)
        detail = " · ".join(
            f"{axis}: {coordinate:.3f}".replace(".", ",") + " m"
            for axis, coordinate in zip("XYZ", point)
        )
        raw_value: float | None = None
        display_value = "Sem resultados neste ponto"
        if kind == "bar" and self.analysis_top_palette.result_kind == "bar":
            member = self.model.bars.get(name)
            member_result = result.member_results.get(name)
            if member is not None and member_result:
                first, last = self.model.nodes[member.start_node], self.model.nodes[member.end_node]
                start = np.asarray((first.x, first.y, first.z), dtype=float)
                end = np.asarray((last.x, last.y, last.z), dtype=float)
                length = float(member_result.get("length", np.linalg.norm(end - start)))
                samples = member_result.get("samples", ())
                if diagram.startswith("Deformação") and len(samples) >= 2:
                    components = diagram.removeprefix("Deformação ") or "XYZ"
                    basis = LocalAxesRenderer.basis(first, last, member.rotation)
                    scale = max(1.0, min(100.0, float(self.scene._analysis_deformation_scale)))
                    if basis is not None:
                        curve = np.asarray([
                            start + basis[0] * float(sample.get("x", 0.0)) + np.asarray((
                                float(sample.get("deflection_x", 0.0)) if "X" in components else 0.0,
                                float(sample.get("deflection_y", 0.0)) if "Y" in components else 0.0,
                                float(sample.get("deflection_z", 0.0)) if "Z" in components else 0.0,
                            )) * scale for sample in samples
                        ], dtype=float)
                        distances = []
                        positions = []
                        for index, (a, b) in enumerate(zip(curve, curve[1:])):
                            delta = b - a
                            denominator = float(np.dot(delta, delta))
                            fraction = 0.0 if denominator <= 1e-12 else float(np.clip(
                                np.dot(point - a, delta) / denominator, 0.0, 1.0,
                            ))
                            distances.append(float(np.linalg.norm(point - (a + fraction * delta))))
                            x0 = float(samples[index].get("x", 0.0))
                            x1 = float(samples[index + 1].get("x", x0))
                            positions.append(x0 + fraction * (x1 - x0))
                        position = positions[int(np.argmin(distances))]
                    else:
                        position = 0.0
                else:
                    fraction = float(np.clip(np.dot(point - start, end - start) /
                                             max(float(np.dot(end - start, end - start)), 1e-12), 0.0, 1.0))
                    position = fraction * length
                if diagram.startswith("Deformação"):
                    components = diagram.removeprefix("Deformação ") or "XYZ"
                    key = {"X": "deflection_x", "Y": "deflection_y", "Z": "deflection_z"}.get(components)
                    if samples:
                        if key:
                            raw_value = self._interpolate_member_samples(samples, position, key) * 1000.0
                        else:
                            vector = np.asarray([self._interpolate_member_samples(samples, position, f"deflection_{axis}")
                                                 for axis in "xyz"], dtype=float)
                            raw_value = float(np.linalg.norm(vector) * 1000.0)
                elif diagram in renderer.DIAGRAMS and samples:
                    result_key, _axis, _result_unit, display_sign, _geometry_sign = renderer.DIAGRAMS[diagram]
                    raw_value = self._interpolate_member_samples(samples, position, result_key) * display_sign
                if diagram in renderer.DIAGRAMS:
                    unit = renderer.DIAGRAMS[diagram][2]
        elif kind == "node":
            node_values = result.node_results.get(name, {})
            if diagram == renderer.REACTION_DIAGRAM:
                components = [(key.removeprefix("RXN_"), float(node_values.get(key, 0.0)))
                              for key in (*renderer._REACTION_FORCE_KEYS, *renderer._REACTION_MOMENT_KEYS)]
                forces = " · ".join(
                    f"{label}: {renderer._format_value(value, 'kN')}"
                    for label, value in components[:3]
                )
                moments = " · ".join(
                    f"{label}: {renderer._format_value(value, 'kN·m')}"
                    for label, value in components[3:]
                )
                display_value = f"Reações de apoio\n{forces}\n{moments}"
            elif diagram.startswith("Deformação"):
                components = diagram.removeprefix("Deformação ") or "XYZ"
                raw_value = renderer._deformation_display_value(node_values, components)
            elif diagram in renderer.DIAGRAMS:
                result_key, _axis, _result_unit, display_sign, _geometry_sign = renderer.DIAGRAMS[diagram]
                connected_values = []
                for bar_name, bar in self.model.bars.items():
                    if name not in {bar.start_node, bar.end_node}:
                        continue
                    member_result = result.member_results.get(bar_name, {})
                    samples = member_result.get("samples", ())
                    if not samples:
                        continue
                    sample = samples[0] if bar.start_node == name else samples[-1]
                    value = float(sample.get(result_key, 0.0)) * display_sign
                    connected_values.append(f"{bar_name}: {renderer._format_value(value, renderer.DIAGRAMS[diagram][2])}")
                if connected_values:
                    display_value = "\n".join(connected_values)
        elif kind == "plate" and self.analysis_top_palette.result_kind == "plate":
            plate_result = result.plate_results.get(name)
            if plate_result:
                raw_value = self._sample_analysis_plate(plate_result, diagram, point)
        if raw_value is not None:
            display_value = renderer._format_value(raw_value, unit)
        no_reaction_result = (
            diagram == renderer.REACTION_DIAGRAM
            and kind in {"bar", "plate", "rigid_bar"}
        )
        if no_reaction_result:
            display_value = "Reações de apoio:\nSem resultados neste ponto"
        elif not (kind == "node" and diagram == renderer.REACTION_DIAGRAM):
            display_value = f"{self.analysis_top_palette.diagram_selector.currentText()}: {display_value}"
        self.scene.show_analysis_point_result(
            kind, name, point, detail, display_value,
            wide=kind == "node" and diagram == renderer.REACTION_DIAGRAM,
        )

    @staticmethod
    def _interpolate_member_samples(samples, position: float, key: str) -> float:
        rows = [(float(sample.get("x", 0.0)), float(sample.get(key, 0.0))) for sample in samples]
        if not rows:
            return 0.0
        rows.sort(key=lambda row: row[0])
        positions = [row[0] for row in rows]
        index = int(np.searchsorted(positions, position, side="right"))
        if index <= 0:
            return rows[0][1]
        if index >= len(rows):
            return rows[-1][1]
        x0, y0 = rows[index - 1]
        x1, y1 = rows[index]
        fraction = 0.0 if abs(x1 - x0) <= 1e-12 else (position - x0) / (x1 - x0)
        return y0 + fraction * (y1 - y0)

    def _sample_analysis_plate(self, plate_result, diagram: str, point: np.ndarray) -> float | None:
        renderer = self.scene._result_renderer
        plate_nodes = plate_result.get("nodes", {})
        elements = plate_result.get("elements", {})
        if diagram.startswith("Deformação"):
            components = diagram.removeprefix("Deformação ") or "XYZ"
            nodal_values = {node: renderer._deformation_display_value(values, components)
                            for node, values in plate_nodes.items()}
            element_values = {}
        else:
            element_values = renderer._plate_element_values(plate_result, diagram)
            nodal_values = {}
            if self.scene._plate_result_display_mode in {"nos_media", "nos_media_macro"}:
                sums: dict[str, float] = {}
                counts: dict[str, int] = {}
                active_result = next((item for item in self.model.analysis_results
                                      if item.load_reference == self.selected_analysis_combination
                                      and item.model_revision == self.model.revision), None)
                sources = (
                    active_result.plate_results.values()
                    if self.scene._plate_result_display_mode == "nos_media" and active_result
                    else (plate_result,)
                )
                for source in sources:
                    source_values = renderer._plate_element_values(source, diagram)
                    for element_name, (_center, corners) in source_values.items():
                        for node_name, value in zip(source.get("elements", {}).get(element_name, {}).get("nodes", ()), corners):
                            sums[node_name] = sums.get(node_name, 0.0) + value
                            counts[node_name] = counts.get(node_name, 0) + 1
                nodal_values = {node: sums[node] / counts[node] for node in sums if counts[node]}
        for element_name, element in elements.items():
            node_names = element.get("nodes", ())
            if len(node_names) != 4 or any(node not in plate_nodes for node in node_names):
                continue
            corners = np.asarray([plate_nodes[node].get("coordinates", ()) for node in node_names], dtype=float)
            if corners.shape != (4, 3):
                continue
            if diagram.startswith("Deformação"):
                components = diagram.removeprefix("Deformação ") or "XYZ"
                scale = self.scene._analysis_deformation_scale
                corners = corners + np.asarray([
                    [float(plate_nodes[node].get(f"D{axis}", 0.0)) if axis in components else 0.0
                     for axis in "XYZ"] for node in node_names
                ]) * scale
            local = np.asarray(point, dtype=float)
            u = v = 0.5
            for _ in range(12):
                weights = np.asarray(((1-u)*(1-v), u*(1-v), u*v, (1-u)*v))
                current = weights @ corners
                du = (1-v)*(corners[1]-corners[0]) + v*(corners[2]-corners[3])
                dv = (1-u)*(corners[3]-corners[0]) + u*(corners[2]-corners[1])
                jacobian = np.column_stack((du, dv))
                step = np.linalg.lstsq(jacobian, local-current, rcond=None)[0]
                u += float(step[0]); v += float(step[1])
                if np.linalg.norm(step) < 1e-8:
                    break
            weights = np.asarray(((1-u)*(1-v), u*(1-v), u*v, (1-u)*v))
            residual = float(np.linalg.norm(weights @ corners - local))
            if residual > max(0.02, float(np.ptp(corners, axis=0).max()) * 0.03) or not (-0.05 <= u <= 1.05 and -0.05 <= v <= 1.05):
                continue
            if diagram.startswith("Deformação"):
                values = [nodal_values.get(node) for node in node_names]
                return None if any(value is None for value in values) else float(weights @ np.asarray(values))
            if element_name not in element_values:
                return None
            center, corners_value = element_values[element_name]
            if self.scene._plate_result_display_mode == "centros":
                return float(center)
            if self.scene._plate_result_display_mode == "nos_sem_media":
                values = np.asarray(corners_value, dtype=float)
            else:
                values = np.asarray([nodal_values.get(node, corners_value[index])
                                     for index, node in enumerate(node_names)], dtype=float)
            return float(weights @ values)
        return None

    def _apply_mcp_analysis_diagrams_visible(self, visible: bool) -> None:
        if self.analysis_top_palette.result_kind == "plate":
            self.scene.set_analysis_plate_diagrams_visible(visible)
        else:
            self.scene.set_analysis_diagrams_visible(visible)

    def _apply_mcp_analysis_display(self, state: dict) -> None:
        palette = self.analysis_top_palette
        self.selected_analysis_combination = state['selected_combination']
        palette.set_combinations(tuple(r.load_reference for r in ResultService(self.model).active_group()),
                                 self.selected_analysis_combination)
        self.selected_analysis_combination = palette.combination_selector.currentText() or None
        palette.select_diagram(state['selected_diagram'], state['result_kind'])
        self.selected_analysis_diagram = state['selected_diagram']
        self.scene.set_analysis_result_kind(state['result_kind'], state['selected_diagram'])
        self.scene.set_analysis_deformation_scale(state['deformation_scale'])
        self.scene.set_analysis_diagram_scale(state['diagram_scale'])
        self.set_plate_result_display_mode(state['plate_result_display_mode'])
        palette._deformation_scale_position = int(state['deformation_scale'] // 10)
        palette._bar_diagram_scale_position = round(state['diagram_scale'] * 10) - 1
        palette._update_scale_controls(palette.diagram_selector.currentText())
        self._sync_analysis_result()

    def _apply_mcp_analysis_view(self, combination: str, diagram: str) -> None:
        """Atualiza os seletores e o resultado visual após uma chamada MCP."""
        self.selected_analysis_combination = combination or None
        self.selected_analysis_diagram = diagram or "Normal"
        self.analysis_top_palette.set_combinations(
            tuple(result.load_reference for result in ResultService(self.model).active_group()),
            self.selected_analysis_combination,
        )
        self.selected_analysis_combination = self.analysis_top_palette.combination_selector.currentText() or None
        self.analysis_top_palette.select_diagram(self.selected_analysis_diagram)
        self._sync_analysis_result()

    def _select_active_action(self, name: str) -> None:
        self.selected_action_name = name or None
        self.command_session.set_active_load_case(self.selected_action_name)
        self.action_top_palette.set_selfweight_active(
            self.action_service.has_selfweight(self.selected_action_name or "")
        )
        self.scene.set_active_load_case(self.selected_action_name)
        self.refresh_selected_property_panel(self.palette.active_group)

    def refresh_member_axes(self, member_name: str) -> None:
        self.scene.update_member_axes(member_name)

    def refresh_member_rotation(self, member_name: str) -> None:
        self.scene.update_member_rotation(member_name)

    def refresh_member_geometry(self, member_name: str) -> None:
        defer_scene = (
            getattr(self.model, "_preserve_analysis_on_touch", False)
            and self.view_stack.currentWidget() is self.verification_calculator
        )
        if defer_scene:
            self._calculator_scene_dirty = True
        has_selfweight = any(
            action.target == member_name
            and action.kind == "member_distributed_force_selfweight_Z"
            for action in self.model.actions.values()
        )
        if has_selfweight:
            try:
                weight = self.model_service.member_selfweight(member_name)
            except ValueError:
                pass
            else:
                if self.action_service.update_selfweight_member(member_name, weight):
                    if defer_scene:
                        self._calculator_action_palette_dirty = True
                    else:
                        self.refresh_action_palette()
                        self.refresh_scene()
                    return
        if not defer_scene:
            self.scene.update_member_geometry(member_name)

    def _refresh_deferred_calculator_scene(self, _index: int) -> None:
        if (self.view_stack.currentWidget() is self.scene
                and getattr(self, "_calculator_scene_dirty", False)):
            self._calculator_scene_dirty = False
            if getattr(self, "_calculator_action_palette_dirty", False):
                self._calculator_action_palette_dirty = False
                self.refresh_action_palette()
            self.refresh_scene()

    def refresh_member_positioning(self, member_name: str) -> None:
        """Refresh a bar after a detailing-only face or section offset edit."""
        self.scene.update_member_positioning(member_name)

    def refresh_member_color(self, member_name: str) -> None:
        self.scene.update_member_color(member_name)

    def refresh_member_colors(self, member_names: tuple[str, ...] | list[str]) -> None:
        self.scene.update_member_colors(member_names)

    def refresh_member_releases(self, member_name: str) -> None:
        self.scene.update_member_releases(member_name)

    def refresh_node_visual(self, node_name: str) -> None:
        self.scene.update_node_visual(node_name)

    def refresh_node(self, node_name: str) -> None:
        self.scene.update_node(node_name)

    def refresh_rigid_bar_name(self, old_name: str, new_name: str) -> None:
        self.scene.update_rigid_bar_name(old_name, new_name)

    def show_error(self, message: str) -> None:
        dialog = ErrorDialog(message, self)
        dialog.move(self.geometry().center() - dialog.rect().center())
        dialog.exec()
