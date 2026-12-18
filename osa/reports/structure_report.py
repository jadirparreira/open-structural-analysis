"""Laudo técnico da estrutura em LaTeX, com figuras geradas a partir do modelo.

O documento segue a estrutura de um laudo de verificação estrutural: capa,
sumário, objeto, descrição, geometria, normas, materiais, critérios de cálculo,
ações e combinações, resultados, verificações, quantitativo e conclusões. As
seções são preenchidas com os dados do modelo, da análise e das verificações.
O ``.tex`` fica editável para o engenheiro complementar o texto.
"""

from __future__ import annotations

import logging
import shutil
from copy import copy
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path

import numpy as np
from osa.domain.scene_views import visible_node_names

from . import figures, result_figures
from .geometry_options import DEFAULT_GEOMETRY_VIEWS, GEOMETRY_VIEWS, GEOMETRY_ANNEXES
from .geometry_annexes import geometry_annexes
from .action_options import action_model_view, action_scene_settings
from .action_figures import render_action_model
from .table_pagination import paginate_longtables
from .memorial_text import object_paragraphs
from .memorial_description import DESCRIPTION_CATEGORIES, PLATE_CATEGORIES, description_text
from .latex import (
    DocumentStyle,
    LatexCompilationError,
    clean_auxiliary_files,
    compile_latex,
    find_latex_engine,
    number,
    preamble,
    tex_escape,
    unit,
)

logger = logging.getLogger(__name__)

LIMIT_STATE_LABELS = {"ELU": "ELU", "ELS": "ELS", "CAR": "Característica"}
MAX_DEFORMED_FIGURES = 8


@dataclass
class ReportOptions:
    """Dados editáveis do laudo (capa, cabeçalho e rodapé)."""

    title: str = "Laudo técnico de verificação estrutural"
    subject: str = ""
    location: str = ""
    author: str = ""
    crea: str = ""
    crea_state: str = "SP"
    cover_work: str = ""
    cover_client: str = ""
    cover_address: str = ""
    cover_model_mode: str = "analytic"
    cover_direction: str = "ISO-SE"
    cover_identity_path: str = ""
    cover_revision: str = ""
    cover_date: str = ""
    object_purpose: str = "verification"
    object_show_location: bool = True
    object_show_dimensions: bool = True
    object_show_software: bool = True
    object_exclusions: str = ""
    object_custom_text: str | None = None
    conclusions_text: str = ""
    description_text: str = ""
    description_custom_text: str | None = None
    verification_grouped: bool = False
    verification_details: bool = False
    separate_annexes: bool = False
    geometry_model_mode: str = "analytic"
    geometry_views: tuple[str, ...] = DEFAULT_GEOMETRY_VIEWS
    geometry_scene_views: dict[str, dict] = field(default_factory=dict)
    geometry_annexes: dict[str, bool] = field(default_factory=dict)
    revision: str = "0"
    issue_date: date = field(default_factory=date.today)
    model_file: str = ""
    deformed_combinations: tuple[str, ...] | None = None
    deformation_scale: float | None = 50.0
    results_combinations: dict[str, bool] = field(default_factory=dict)
    results_scene_views: dict[str, dict] = field(default_factory=dict)
    results_bar_diagrams: dict[str, bool] = field(default_factory=dict)
    results_plate_diagrams: dict[str, bool] = field(default_factory=dict)
    results_show_deformation: bool = True
    results_show_undeformed: bool = False
    results_show_max_displacement: bool = True
    results_show_tables: bool = False
    results_show_characteristic_reactions: bool = True
    actions_scene_views: dict[str, bool] = field(default_factory=dict)
    actions_scene_labels: dict[str, bool] = field(default_factory=dict)
    actions_show_tables: bool = False
    actions_active_combination: str | None = None
    standards: tuple[str, ...] | None = None
    references_overrides: dict[str, bool] = field(default_factory=dict)
    references_custom_text: str | None = None


@dataclass
class ReportExport:
    tex_path: Path
    pdf_path: Path | None = None
    engine: str | None = None
    error: str | None = None
    annex_tex_paths: dict[str, Path] = field(default_factory=dict)
    annex_pdf_paths: dict[str, Path] = field(default_factory=dict)


def software_version() -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("open-structural-analysis")
    except PackageNotFoundError:
        return ""


def _math_number(value: float, decimals: int = 2) -> str:
    return number(value, decimals, thousands=False).replace(",", "{,}")


def profile_label(bar) -> str:
    """Nome curto do perfil (ex.: ``W 250 x 44.8``); a família só aparece quando não há perfil."""
    return (bar.profile or bar.section or "Sem seção").strip()


def _member_status(model) -> dict[str, str]:
    """Situação de cada barra no ELU: ``ok``, ``fail`` ou ``none`` (sem verificação)."""
    from osa.verification.elements import verification_elements

    status: dict[str, str] = {}
    results = getattr(model, "verification_results", {}) or {}
    if not results:
        return status
    for element in verification_elements(model):
        result = results.get(element.key) or {}
        utilization = result.get("utilization")
        if result.get("status") == "checked" and utilization is not None:
            state = "fail" if result.get("has_rejected_check") or float(utilization) > 1.0 else "ok"
        elif result.get("has_rejected_check"):
            state = "fail"
        else:
            state = "none"
        for name in element.member_names:
            status[name] = state
    return status


def combination_terms(model, combination) -> list[tuple[str, float]]:
    """Fator total (γ·ψ0·ψ) de cada ação ativa, na ordem do grupo de ações."""
    from osa.services.action_service import ActionService

    group = model.action_groups.get(combination.action_group or "") or ActionService(model).selected_group()
    order = [action.abbreviation for action in (group.actions if group is not None else ())]
    active = list(combination.active_actions or order)
    active.sort(key=lambda name: order.index(name) if name in order else len(order))
    gamma, psi_0, psi = (dict(values) for values in (
        combination.factors, combination.factors_2, combination.factors_3,
    ))
    return [
        (name, gamma.get(name, 1.0) * psi_0.get(name, 1.0) * psi.get(name, 1.0))
        for name in active
    ]


def combination_expression(model, combination) -> str:
    terms = [
        f"{_math_number(factor)}\\,\\text{{{tex_escape(name)}}}"
        for name, factor in combination_terms(model, combination) if abs(factor) > 1e-12
    ]
    return f"${' + '.join(terms)}$" if terms else "--"


class StructureReportBuilder:
    """Monta o ``.tex`` do laudo e as figuras em ``fig/``."""

    def __init__(
        self, model, options: ReportOptions | None = None, *, cover_support_mesh=None,
        cover_model_image=None,
    ) -> None:
        self.model = model
        self.options = options or ReportOptions()
        self.annex_tex_paths: dict[str, Path] = {}
        self.cover_support_mesh = cover_support_mesh
        self.cover_model_image = cover_model_image
        self.results = {result.load_reference: result for result in getattr(model, "analysis_results", ())}
        self.status = _member_status(model)
        self.version = software_version()

    # ------------------------------------------------------------------ dados
    def _coordinates(self) -> np.ndarray:
        return figures._model_points(self.model)

    def deformed_combinations(self) -> tuple[str, ...]:
        if self.options.deformed_combinations is not None:
            eligible = set(self._selected_result_combinations())
            return tuple(name for name in self.options.deformed_combinations if name in eligible)
        return self._selected_result_combinations()

    def _profiles(self) -> dict[tuple[str, str], list]:
        profiles: dict[tuple[str, str], list] = defaultdict(list)
        for bar in self.model.bars.values():
            profiles[(bar.section or "Sem seção", bar.profile or "--")].append(bar)
        return dict(sorted(profiles.items()))

    def _bar_length(self, bar) -> float:
        start, end = self.model.nodes.get(bar.start_node), self.model.nodes.get(bar.end_node)
        if start is None or end is None:
            return 0.0
        return float(np.linalg.norm(np.subtract((end.x, end.y, end.z), (start.x, start.y, start.z))))

    # ------------------------------------------------------------- documento
    def build(self, folder: str | Path, progress: Callable[[str], None] | None = None) -> Path:
        folder = Path(folder)
        figure_folder = folder / "fig"
        figure_folder.mkdir(parents=True, exist_ok=True)
        notify = progress or (lambda _message: None)
        parts = [self._preamble(), r"\begin{document}"]
        notify("Gerando vista do modelo")
        parts.append(self._title_page(figure_folder))
        parts.append("\\tableofcontents\n\\newpage\n")
        parts.append(self._object_section())
        parts.append(self._description_section())
        notify("Gerando geometria")
        parts.append(self._geometry_section(figure_folder))
        parts.append(self._standards_section())
        parts.append(self._materials_section())
        parts.append(self._criteria_section())
        parts.append(self._actions_section(figure_folder, notify))
        notify("Gerando resultados")
        parts.append(self._results_section(figure_folder, notify))
        notify("Gerando verificações")
        parts.append(self._verifications_section(figure_folder))
        parts.append(self._quantities_section())
        parts.append(self._conclusions_section())
        if self.options.verification_details:
            notify("Gerando verificações detalhadas")
        self.annex_tex_paths.clear()
        if self.options.separate_annexes:
            sections = []
            for title, body in self._annex_items():
                notify(f"Gerando anexo — {title}")
                sections.append(
                    r"\refstepcounter{section}" "\n"
                    f"\\section*{{Anexo \\Alph{{section}} --- {tex_escape(title)}}}\n{body}"
                )
            if sections:
                path = folder / "laudo_anexos.tex"
                document = "\n".join((
                    self._preamble(), r"\begin{document}", r"\appendix",
                    "\n\\clearpage\n".join(sections), r"\end{document}",
                ))
                path.write_text(paginate_longtables(document), encoding="utf-8")
                self.annex_tex_paths["Anexos"] = path
        else:
            parts.append(self._annexes_section())
        parts.append(r"\end{document}")
        tex_path = folder / "laudo.tex"
        tex_path.write_text(paginate_longtables("\n".join(parts) + "\n"), encoding="utf-8")
        return tex_path

    def _subject(self) -> str:
        return self.options.subject or (Path(self.options.model_file).stem if self.options.model_file else "Estrutura")

    def _preamble(self) -> str:
        options = self.options
        return preamble(DocumentStyle(
            header_left=f"{options.title} — {options.cover_work or self._subject()}",
            footer_left=tex_escape(options.cover_work or self._subject()),
            footer_right=self._revision_text(),
            pdf_title=options.title,
            pdf_author=options.author,
        ))

    def _revision_text(self) -> str:
        revision = self.options.cover_revision.strip()
        if revision in ("0", "Emissão inicial"):
            return "Emissão inicial"
        return f"Revisão: {revision}" if revision else ""

    def _title_page(self, figure_folder: Path) -> str:
        options = self.options
        # Reserve the logo's height even when no visual identity is supplied,
        # so the title and model keep the same vertical positions.
        identity = "\\rule{0pt}{3cm}\\par\n"
        if options.cover_identity_path:
            from PIL import Image, ImageOps

            source = Path(options.cover_identity_path)
            if source.is_file():
                with Image.open(source) as image:
                    ImageOps.exif_transpose(image).convert("RGBA").save(
                        figure_folder / "identidade_visual.png"
                    )
                identity = (
                    "\\includegraphics[height=3cm]"
                    "{fig/identidade_visual.png}\\par\n"
                )
        cover = ""
        if self.model.bars or getattr(self.model, "plates", {}):
            cover_model_image = self.cover_model_image
            if options.cover_model_mode == "executive" and cover_model_image is None:
                cover_model_image = figure_folder / "modelo_capa_executivo.png"
                figures.render_executive_model_image(
                    self.model,
                    options.cover_direction,
                    cover_model_image,
                    support_mesh=self.cover_support_mesh,
                )
            figures.render_model_view(
                self.model,
                figure_folder / "modelo_capa.pdf",
                view=(
                    figures.cover_view(self.options.cover_direction)
                    if self.options.cover_model_mode == "executive" else None
                ),
                member_status=None,
                max_height_cm=10.0,
                model_mode=self.options.cover_model_mode,
                show_global_axes=False,
                cover_rendering=True,
                support_mesh=self.cover_support_mesh,
                cover_model_image=cover_model_image,
            )
            cover = (
                "\\includegraphics[width=0.9\\textwidth,height=0.42\\textheight,keepaspectratio]"
                "{fig/modelo_capa.pdf}\\par\n"
            )
        rows = [
            ("Endereço:", options.cover_address),
            ("Cliente:", options.cover_client),
        ]
        table = "\n".join(f"{tex_escape(label)} & {tex_escape(value)}\\\\" for label, value in rows)
        table += (
            f"\nResponsável: & {tex_escape(options.author)}"
            f"\\qquad CREA-{tex_escape(options.crea_state or 'SP')}: {tex_escape(options.crea)}\\\\"
        )
        cover_work = options.cover_work or options.subject or self._subject()
        location = f"{{\\Large {tex_escape(cover_work)}\\par}}\n"
        if self._revision_text():
            location += f"{{\\large {tex_escape(self._revision_text())}\\par}}\n"
        return (
            "\\begin{titlepage}\n\\centering\n"
            f"{identity}"
            "\\vspace{2.5cm}\n"
            f"{{\\LARGE\\bfseries {tex_escape(options.title.upper())}\\par}}\n"
            "\\vspace{0.8cm}\n"
            f"{location}\\vspace{{0.8cm}}\n{cover}\\vfill\n"
            "\\begin{tabular}{p{0.16\\textwidth}p{0.74\\textwidth}}\n"
            f"{table}\n\\end{{tabular}}\n\\end{{titlepage}}\n"
        )

    def _object_section(self) -> str:
        options = self.options
        if options.object_custom_text is not None:
            return "\\section{Objeto}\n" + tex_escape(options.object_custom_text) + "\n"
        paragraphs = object_paragraphs(
            work=options.cover_work or options.subject or "Estrutura", address=options.cover_address or options.location,
            model=self.model, version=self.version, purpose=options.object_purpose,
            show_location=options.object_show_location, show_dimensions=options.object_show_dimensions,
            show_software=options.object_show_software, exclusions=options.object_exclusions,
        )
        return "\\section{Objeto}\n" + "\n\n".join(tex_escape(text) for text in paragraphs) + "\n"

    def _description_section(self) -> str:
        text = self.options.description_custom_text
        if text is None:
            text = description_text(self.model, self.options.description_text)
        parts = [r"\section{Descrição da estrutura}"]
        headings = {*DESCRIPTION_CATEGORIES, *PLATE_CATEGORIES}
        in_list = False
        for line in text.splitlines():
            if line.startswith("• "):
                if not in_list:
                    parts.append(r"\begin{itemize}")
                    in_list = True
                parts.append(r"\item " + tex_escape(line[2:]))
                continue
            if in_list:
                parts.append(r"\end{itemize}")
                in_list = False
            if line in headings:
                parts.append(r"\subsection{" + tex_escape(line) + "}")
            else:
                parts.append(tex_escape(line))
        if in_list:
            parts.append(r"\end{itemize}")
        return "\n".join(parts) + "\n"

    def _standards_section(self) -> str:
        from .memorial_references import references_text

        text = self.options.references_custom_text
        if text is None:
            text = ("\n\n".join(f"• {item}" for item in self.options.standards)
                    if self.options.standards is not None
                    else references_text(self.model, self.options.references_overrides))
        parts = [r"\section{Referências}"]
        in_list = False
        for line in text.splitlines():
            if line.startswith("• "):
                if not in_list:
                    parts.append(r"\begin{itemize}")
                    in_list = True
                parts.append(r"\item " + tex_escape(line[2:]))
            elif line.strip() or not in_list:
                if in_list:
                    parts.append(r"\end{itemize}")
                    in_list = False
                parts.append(tex_escape(line))
        if in_list:
            parts.append(r"\end{itemize}")
        return "\n".join(parts) + "\n"

    def _materials_section(self) -> str:
        used = sorted({bar.material for bar in self.model.bars.values()} | {
            plate.material for plate in getattr(self.model, "plates", {}).values()
        })
        groups = {kind: [] for kind in ("Aço", "Concreto", "Madeira", "Outros materiais")}
        for name in used:
            values = self.model.materials.get(name, ())
            if len(values) < 4:
                continue
            kind = self.model.material_types.get(name, "")
            groups[kind if kind in groups else "Outros materiais"].append((name, values))
        parts = [r"\section{Materiais}"]
        if not any(groups.values()):
            return parts[0] + "\nNenhum material com propriedades cadastrado nos elementos do modelo.\n"
        parts.append(
            "As tabelas a seguir apresentam as propriedades dos materiais atribuídos aos elementos "
            "estruturais, com os valores adotados no modelo para a análise e as verificações aplicáveis."
        )
        for kind, materials in groups.items():
            if not materials:
                continue
            headers = ["Material", "$E$ (GPa)", "$G$ (GPa)"]
            if kind != "Madeira":
                headers.append(r"$\nu$")
            if kind == "Aço":
                headers.extend(["$f_y$ (MPa)", "$f_u$ (MPa)"])
            headers.append(r"$\gamma$ (kN/m$^3$)")
            if kind == "Concreto":
                headers[1] = "$E_{cs}$ (GPa)"
            elif kind == "Madeira":
                headers[1] = "$E_{0,m}$ (GPa)"
            rows = []
            for name, values in materials:
                cells = [tex_escape(name), number(values[0] / 1e6, 2), number(values[1] / 1e6, 2)]
                if kind != "Madeira":
                    cells.append(number(values[2], 2))
                if kind == "Aço":
                    cells.extend(number(values[index] / 1e3, 1) if len(values) > index else "--"
                                 for index in (4, 5))
                cells.append(number(values[3], 2))
                rows.append(" & ".join(cells) + r"\\")
            caption = {"Aço": "Propriedades dos aços", "Concreto": "Propriedades dos concretos",
                       "Madeira": "Propriedades das madeiras"}.get(kind, "Propriedades dos demais materiais")
            columns = r"@{}>{\raggedright\arraybackslash}p{0.28\textwidth}" + "r" * (len(headers) - 1) + "@{}"
            header = " & ".join(headers) + r"\\"
            parts.append(
                "{\\small\\setlength{\\tabcolsep}{4pt}\n"
                f"\\begin{{longtable}}{{{columns}}}\n"
                f"\\caption{{{caption}}}\\\\\n\\toprule\n{header}\n\\midrule\n\\endfirsthead\n"
                f"\\toprule\n{header}\n\\midrule\n\\endhead\n\\bottomrule\n\\endfoot\n"
                + "\n".join(rows) + "\n\\end{longtable}\n}"
            )
        return "\n\n".join(parts) + "\n"

    def _actions_section(self, figure_folder: Path | None = None, progress=None, *, tables_only=False) -> str:
        from osa.services.action_service import ActionService

        model = self.model
        group = ActionService(model).selected_group()
        definitions = list(group.actions) if group is not None else []
        counts: dict[str, int] = defaultdict(int)
        for action in model.actions.values():
            counts[action.load_case] += 1
        rows = [
            f"{tex_escape(item.abbreviation)} & {tex_escape(item.name)} & "
            f"{counts.get(item.name, 0) + counts.get(item.abbreviation, 0)}\\\\"
            for item in definitions
        ]
        action_diagrams = [] if tables_only else self._action_model_sections(figure_folder, progress)
        show_tables = self.options.actions_show_tables and (tables_only or not self.options.separate_annexes)
        if not show_tables and not action_diagrams:
            return ""
        parts = []
        if not tables_only:
            parts.append("\\section{Ações}")
            if group is not None:
                parts.append(
                    f"As ações apresentadas correspondem ao grupo de ações {tex_escape(group.name)}."
                )
            else:
                parts.append("Nenhum grupo de ações está selecionado no modelo.")
        if show_tables:
            parts.append("\\subsection{Ações consideradas}")
            if rows:
                parts.append(
                    "\\begin{table}[H]\\centering\\small\n"
                    f"\\caption{{Ações do grupo {tex_escape(group.name)}}}\n"
                    "\\begin{tabular}{llr}\n\\toprule\nSigla & Descrição & Cargas aplicadas\\\\\n\\midrule\n"
                    + "\n".join(rows) + "\n\\bottomrule\n\\end{tabular}\n\\end{table}"
                )
            else:
                parts.append("Nenhuma ação cadastrada no modelo.")
        parts.extend(action_diagrams)
        return "\n".join(parts) + "\n"

    def _action_model_sections(self, figure_folder: Path | None, progress=None) -> list[str]:
        from osa.services.action_service import ActionService

        if figure_folder is None or not (self.model.bars or getattr(self.model, "plates", {})):
            return []
        service = ActionService(self.model)
        group = service.selected_group()
        if group is None:
            return []
        view_settings = action_scene_settings(
            self.model, {"actions_scene_views": self.options.actions_scene_views},
        )
        enabled_views = [name for name, enabled in view_settings.items() if enabled]
        if not enabled_views:
            return []

        parts = ["\\subsection{Modelo analítico das ações}"]
        for action_index, definition in enumerate(group.actions, start=1):
            case_names = {definition.name, definition.abbreviation}
            grouped_actions = {
                action_name: action for action_name, action in self.model.actions.items()
                if action.load_case in case_names
            }
            if not grouped_actions:
                continue
            parts.append(f"\\subsubsection{{{tex_escape(definition.name)}}}")
            for view_index, view_name in enumerate(enabled_views, start=1):
                visible_model = action_model_view(self.model, view_name)
                visible_model.actions = {
                    action_name: action for action_name, action in grouped_actions.items()
                    if action.target in visible_model.bars or action.target in visible_model.plates
                    or action.target in visible_model.nodes
                }
                if not visible_model.actions:
                    continue
                stem = f"acao_{action_index:02d}_vista_{view_index:02d}"
                path = figure_folder / f"{stem}.pdf"
                if progress:
                    progress(f"Gerando modelo analítico com {definition.name} — {view_name}")
                rendered = render_action_model(
                    visible_model, path, view=figures.VIEWS["iso"],
                    show_labels=self.options.actions_scene_labels.get(view_name, True),
                )
                if rendered is None:
                    continue
                if len(enabled_views) > 1 or view_name != "Completo":
                    parts.append(f"\\paragraph{{Vista {tex_escape(view_name)}}}")
                parts.append(
                    "\\begin{figure}[H]\\centering\n"
                    f"\\includegraphics[width=\\textwidth,height=0.34\\textheight,keepaspectratio]{{fig/{path.name}}}\n"
                    f"\\caption{{Modelo analítico com a ação {tex_escape(definition.name)} "
                    f"— vista {tex_escape(view_name)}.}}\n"
                    "\\end{figure}"
                )
        return parts

    def _criteria_section(self) -> str:
        elements = []
        if self.model.bars:
            elements.append("barras de pórtico espacial")
        if getattr(self.model, "plates", {}):
            elements.append("placas discretizadas em elementos de casca quadrilaterais")
        discretization = (" A discretização compreende " + " e ".join(elements) + ".") if elements else ""
        paragraphs = [
            "A análise estrutural é realizada no PyNite pelo método dos elementos finitos, "
            "em regime elástico de primeira ordem." + discretization +
            " A resposta do conjunto é obtida a partir das propriedades dos materiais e das seções, "
            "das condições de apoio e das vinculações definidas no modelo, incluindo as liberações "
            "e as rigidezes de ligação atribuídas aos elementos.",
            "Os resultados de esforços e deslocamentos correspondem às combinações de ações apresentadas "
            "e à idealização estrutural adotada no modelo.",
        ]
        return "\\section{Modelo e critérios de cálculo}\n" + "\n\n".join(paragraphs) + "\n"

    def _verifications_section(self, figure_folder: Path) -> str:
        from .verification_report import verification_section

        return verification_section(self.model, figure_folder, self.options.verification_grouped)

    def _selected_result_combinations(self, limit_state: str | None = None) -> tuple[str, ...]:
        return tuple(
            name for name in _result_combinations(self.model, limit_state)
            if self.options.results_combinations.get(name, True)
        )

    def _results_combinations_section(self) -> str:
        combinations = [
            combination for combination in self.model.load_combinations.values()
            if combination.action_group in (None, self.model.selected_action_group)
        ]
        if not combinations:
            return "\\subsection{Combinações consideradas}\nNenhuma combinação cadastrada para o grupo de ações ativo.\n"
        lines = ["\\subsection{Combinações consideradas}"]
        for combination in combinations:
            name = combination.name
            label = LIMIT_STATE_LABELS.get(combination.limit_state, combination.limit_state)
            lines.append(
                f"\\noindent {tex_escape(name)} ({tex_escape(label)}): "
                f"{combination_expression(self.model, combination)}.\\\\"
            )
        return "\n".join(lines) + "\n"

    def _results_section(self, figure_folder: Path, progress=None) -> str:
        from .result_options import result_model_view, result_scene_settings

        if not getattr(self.model, "analysis_results", ()):
            return (
                "\\section{Resultados}\n"
                + self._results_combinations_section()
                + "A análise estrutural não foi executada.\n"
            )

        if not self.options.results_scene_views:
            body = self._results_section_for_view(figure_folder, progress).removeprefix("\\section{Resultados}\n")
            reactions = self._characteristic_reactions_section(figure_folder, progress)
            content = "\n".join(part for part in (self._results_combinations_section(), body, reactions) if part)
            return "\\section{Resultados}\n" + content if content else ""
        settings = result_scene_settings(self.model, {"results_scene_views": self.options.results_scene_views})
        enabled = [(name, values) for name, values in settings.items() if values["enabled"]]
        builders = []
        for name, values in enabled:
            model = result_model_view(self.model, name)
            if not model.bars and not model.plates:
                continue
            options = replace(
                self.options, results_scene_views={},
                results_bar_diagrams=values["results_bar_diagrams"],
                results_plate_diagrams=values["results_plate_diagrams"],
                results_show_deformation=values["results_show_deformation"],
                deformation_scale=values["deformation_scale"],
            )
            builder = StructureReportBuilder(model, options)
            scene_index = list(settings).index(name)
            builder._result_figure_prefix = f"vista_{scene_index + 1:02d}_" if name != "Completo" else ""
            builder._result_view_label = name if len(enabled) > 1 or name != "Completo" else ""
            builders.append(builder)
        force_parts = []
        for family in ("barras", "placas"):
            for builder in builders:
                body = builder._results_section_for_view(
                    figure_folder, progress, include_deformation=False, family_filter=family,
                ).removeprefix("\\section{Resultados}\n").strip()
                if body:
                    force_parts.append(body)
        deformation_parts = [builder._deformed_section(figure_folder) for builder in builders]
        reactions = self._characteristic_reactions_section(figure_folder, progress)
        content = "\n".join(part for part in [self._results_combinations_section(), *force_parts, *deformation_parts, reactions] if part)
        return "\\section{Resultados}\n" + content + "\n" if content else ""

    def _characteristic_reactions_section(self, figure_folder: Path | None = None, progress=None, *, tables_only=False) -> str:
        """Present support reactions for the selected combinations."""
        from .reaction_figures import COMPONENTS, render_support_reactions, support_reactions
        if not self.options.results_show_characteristic_reactions:
            return ""
        parts = [r"\subsection{Reações de apoio}"]
        names = tuple(
            name for name in (
                _result_combinations(self.model) if tables_only
                else self._selected_result_combinations()
            )
            if self.results[name].model_revision == self.model.revision
        )
        if not names:
            parts.append(
                "Não há resultados atualizados das combinações selecionadas para apresentar as reações."
            )
            return "\n".join(parts) + "\n"
        parts.append(
            "As reações abaixo correspondem às combinações indicadas, com os respectivos coeficientes "
            "de ponderação das ações. Forças em kN e momentos em kN·m, nos eixos "
            "globais X, Y e Z, aplicados nos respectivos nós de apoio. Os valores representam as ações "
            "dos apoios sobre a estrutura; as ações da estrutura sobre a fundação têm sinais opostos. "
            "Os esforços são concomitantes da mesma combinação, sem formar uma envoltória "
            "de máximos independentes."
        )
        header = (
            r"Nó & $R_X$ & $R_Y$ & $R_Z$ & $M_X$ & $M_Y$ & $M_Z$\\" "\n"
            r" & kN & kN & kN & kN$\cdot$m & kN$\cdot$m & kN$\cdot$m\\"
        )
        for combination_index, name in enumerate(names, start=1):
            combination = self.model.load_combinations[name]
            parts.append(f"\\subsubsection{{{tex_escape(name)}}}\n")
            parts.append(f"Combinação: {combination_expression(self.model, combination)}.\n")
            reactions = support_reactions(self.model, self.results[name])
            if not reactions:
                parts.append("Não há reações de apoio disponíveis para esta combinação.")
                continue
            if figure_folder is not None:
                diagrams = []
                for component, (_key, label, diagram_unit) in enumerate(COMPONENTS):
                    path = figure_folder / f"reacoes_car_{combination_index:02d}_{component + 1:02d}.pdf"
                    if progress:
                        progress(f"Gerando reações de apoio: {label} — {name}")
                    if render_support_reactions(self.model, self.results[name], path, component) is None:
                        continue
                    diagrams.append(
                        "\\begin{figure}[H]\\centering\n"
                        f"\\includegraphics[width=\\textwidth,height=0.34\\textheight,keepaspectratio]{{fig/{path.name}}}\n"
                        f"\\caption{{Reações de apoio — {tex_escape(label)} ({tex_escape(diagram_unit)}) "
                        f"— {tex_escape(name)}, eixos globais.}}\n\\end{{figure}}"
                    )
                parts.extend(diagrams)
            if not self.options.results_show_tables or (self.options.separate_annexes and not tables_only):
                continue
            rows = [
                tex_escape(node_name) + " & "
                + " & ".join(number(round(value, 3) or 0.0, 3) for value in values) + r"\\"
                for node_name, _point, values in reactions
            ]
            caption = tex_escape(f"Reações de apoio — {name}")
            parts.append(
                "{\\small\n\\setlength{\\tabcolsep}{4pt}\n"
                "\\begin{longtable}{lrrrrrr}\n"
                f"\\caption{{{caption}}}\\\\\n\\toprule\n{header}\n\\midrule\n\\endfirsthead\n"
                f"\\toprule\n{header}\n\\midrule\n\\endhead\n"
                "\\bottomrule\n\\endfoot\n" + "\n".join(rows) + "\n\\end{longtable}\n}"
            )
        return "\n".join(parts) + "\n"

    def _results_section_for_view(
        self, figure_folder: Path, progress=None, *, include_deformation=True, family_filter=None,
    ) -> str:
        bars_enabled = any(self.options.results_bar_diagrams.get(name, True) for name in result_figures.BAR_RESULT_DIAGRAMS)
        plates_enabled = any(self.options.results_plate_diagrams.get(name, True) for name in result_figures.PLATE_RESULT_DIAGRAMS)
        if not (bars_enabled or plates_enabled or self.options.results_show_deformation):
            return ""
        parts = ["\\section{Resultados}"]
        names = self._selected_result_combinations()
        for family, heading, diagrams, render in (
            ("barras", "Diagramas de barras", result_figures.BAR_RESULT_DIAGRAMS, result_figures.render_bar_diagram),
            ("placas", "Diagramas de placas", result_figures.PLATE_RESULT_DIAGRAMS, result_figures.render_plate_diagram),
        ):
            if family_filter is not None and family != family_filter:
                continue
            selected = self.options.results_bar_diagrams if family == "barras" else self.options.results_plate_diagrams
            family_parts = []
            for index, name in enumerate(names, start=1):
                result = self.results[name]
                if not (result.member_results if family == "barras" else result.plate_results):
                    continue
                combination_parts = []
                for diagram_index, diagram in enumerate(diagrams, start=1):
                    if not selected.get(diagram, True):
                        continue
                    if progress:
                        progress(f"Gerando {diagram} de {family}: {name}")
                    path = figure_folder / f"{getattr(self, '_result_figure_prefix', '')}elu_{family}_{index:02d}_{diagram_index:02d}.pdf"
                    info = render(self.model, result, path, diagram)
                    if info is None:
                        continue
                    combination_parts.append(
                        "\\begin{figure}[H]\\centering\n"
                        f"\\includegraphics[width=\\textwidth,height=0.34\\textheight,keepaspectratio]{{fig/{path.name}}}\n"
                        f"\\caption{{{tex_escape(diagram)} de {family} — {tex_escape(name)}{self._result_view_suffix()}. "
                        f"Mín.: {unit(info['min'], tex_escape(info['unit']), 3)}; "
                        f"máx.: {unit(info['max'], tex_escape(info['unit']), 3)}.}}\n\\end{{figure}}"
                    )
                if combination_parts:
                    prefix = f"\\subsubsection{{{tex_escape(name)}}}\n"
                    if not family_parts:
                        introduction = (
                            "Os diagramas seguem os eixos locais e a convenção de sinais da análise. "
                            + ("As faixas azuis indicam valores positivos e as vermelhas, negativos."
                               if family == "barras" else "Os valores nodais são apresentados com média por placa.")
                        )
                        prefix = f"\\subsection{{{heading}{self._result_view_suffix()}}}\n{introduction}\n" + prefix
                    family_parts.append(prefix)
                    family_parts.extend(combination_parts)
            parts.extend(family_parts)
        if not names and ((bars_enabled and family_filter in (None, "barras"))
                          or (plates_enabled and family_filter in (None, "placas"))):
            parts.append("Não há resultados das combinações selecionadas para apresentar.")
        if include_deformation:
            parts.append(self._deformed_section(figure_folder))
        return "\n".join(parts) + "\n"

    def _result_view_suffix(self) -> str:
        name = getattr(self, "_result_view_label", "")
        return f" --- Vista {tex_escape(name)}" if name else ""

    def _deformed_section(self, figure_folder: Path) -> str:
        if not self.options.results_show_deformation:
            return ""
        parts = [f"\\subsection{{Deformada do modelo{self._result_view_suffix()}}}"]
        names = self.deformed_combinations()
        if not names:
            parts.append("Não há resultados das combinações selecionadas para apresentar.")
            return "\n".join(parts) + "\n"
        rendered = []
        for index, name in enumerate(names, start=1):
            path = figure_folder / f"{getattr(self, '_result_figure_prefix', '')}deformada_{index:02d}.pdf"
            info = figures.render_deformed_shape(
                self.model, self.results[name], path, scale=self.options.deformation_scale,
                show_undeformed=False,
                show_max_displacement=True,
            )
            rendered.append((name, path, info))
        scales = {info["scale"] for _, _, info in rendered}
        scale_text = (
            f"com fator de escala {number(next(iter(scales)), 0)} nos deslocamentos" if len(scales) == 1
            else "com o fator de escala indicado em cada legenda"
        )
        plate_text = "As faces das placas acompanham a deformação da malha e aparecem em cinza claro. "
        parts.append(
            "As figuras a seguir mostram a deformada da estrutura, geradas diretamente dos resultados da "
            f"análise, {scale_text}. {plate_text}A escala de cores dá o "
            "deslocamento total de cada ponto das barras e placas, em mm."
        )
        for name, path, info in rendered:
            combination = self.model.load_combinations.get(name)
            expression = f" ({combination_expression(self.model, combination)})" if combination else ""
            scale = f", escala {number(info['scale'], 0)}" if len(scales) > 1 else ""
            parts.append(
                "\\begin{figure}[H]\\centering\n"
                f"\\includegraphics[width=\\textwidth,height=0.34\\textheight,keepaspectratio]{{fig/{path.name}}}\n"
                f"\\caption{{Deformada para {tex_escape(name)}{expression}{self._result_view_suffix()} -- máx. "
                f"{unit(info['max_mm'], 'mm', 1)}{scale}}}\n\\end{{figure}}"
            )
        return "\n".join(parts) + "\n"

    def _geometry_section(self, figure_folder: Path) -> str:
        if not self.model.nodes and not self.model.bars and not getattr(self.model, "plates", {}):
            return ""
        parts = ["\\section{Geometria}"]
        names = ["Completo", *(name for name in self.model.scene_views if name != "Completo")]
        names = [
            name for name in names if self.options.geometry_scene_views.get(name, {}).get("enabled", True)
        ]
        if not names:
            return ""
        included_modes = set()
        includes_partial = False
        for index, name in enumerate(names):
            settings = self.options.geometry_scene_views.get(name, {})
            model_mode = settings.get("model_mode", self.options.geometry_model_mode)
            selected_views = settings.get("views", self.options.geometry_views)
            hidden = self.model.scene_views.get(name, ())
            hidden_rigid = self.model.scene_view_hidden_rigid_bars.get(name, ())
            hidden_plates = self.model.scene_view_hidden_plates.get(name, ())
            model = copy(self.model)
            model.bars = {key: value for key, value in self.model.bars.items() if key not in hidden}
            model.rigid_bars = {
                key: value for key, value in self.model.rigid_bars.items() if key not in hidden_rigid
            }
            model.plates = {
                key: value for key, value in self.model.plates.items() if key not in hidden_plates
            }
            node_names = visible_node_names(self.model, hidden, hidden_rigid, hidden_plates)
            model.nodes = {key: value for key, value in self.model.nodes.items() if key in node_names}
            if len(self.model.scene_views) > 1:
                parts.append(f"\\subsection{{{tex_escape(name)}}}")
            if not model.bars and not model.plates:
                parts.append("Esta vista não possui barras ou placas visíveis.")
                continue
            prefix = "geometria" if index == 0 else f"geometria_{index + 1:02d}"
            view_figures = []
            for key, label, view, direction in GEOMETRY_VIEWS:
                if key not in selected_views:
                    continue
                direction_mode = settings.get("direction_modes", {}).get(key, model_mode)
                modes = ("analytic", "executive") if direction_mode == "both" else (direction_mode,)
                suffix = {"isometric": "3d", "top": "planta"}.get(key, key)
                for mode in modes:
                    included_modes.add(mode)
                    includes_partial = includes_partial or bool(hidden or hidden_rigid or hidden_plates)
                    executive = mode == "executive"
                    stem = f"{prefix}_{suffix}" + ("_executivo" if executive else "")
                    path = figure_folder / f"{stem}.pdf"
                    image = None
                    if executive:
                        image = figure_folder / f"{stem}.png"
                        figures.render_executive_model_image(model, direction, image)
                    figures.render_model_view(
                        model, path, view=figures.VIEWS[view],
                        max_height_cm=9.5,
                        model_mode=mode, cover_rendering=True, show_global_axes=False, cover_model_image=image,
                    )
                    caption = f"Vista {label.lower()} do modelo {'executivo' if executive else 'analítico'}"
                    view_figures.append(
                        "\\begin{figure}[H]\\centering\n"
                        f"\\includegraphics[width=\\textwidth,height=0.38\\textheight,keepaspectratio]"
                        f"{{fig/{path.name}}}\n"
                        f"\\caption{{{caption}}}\n\\end{{figure}}"
                    )
            parts.extend(view_figures)
        if included_modes:
            introduction = (
                "As vistas a seguir apresentam a configuração geométrica da estrutura e a disposição dos "
                "elementos representados no modelo. "
            )
            if included_modes == {"analytic", "executive"}:
                introduction += (
                    "As representações analíticas evidenciam a idealização utilizada na análise estrutural, "
                    "enquanto as representações executivas apresentam a geometria física dos elementos modelados."
                )
            elif "executive" in included_modes:
                introduction += (
                    "As representações executivas apresentam a geometria física dos elementos modelados."
                )
            else:
                introduction += (
                    "As representações analíticas evidenciam a idealização utilizada na análise estrutural."
                )
            if includes_partial:
                introduction += " As vistas parciais incluídas destacam conjuntos específicos da estrutura."
            parts.insert(1, tex_escape(introduction) + "\n")
        return "\n".join(parts) + "\n"

    def _annex_items(self):
        from .result_annexes import result_annexes
        from .verification_report import verification_annex

        separate = self.options.separate_annexes
        for key, title in GEOMETRY_ANNEXES:
            if self.options.geometry_annexes.get(key):
                body = geometry_annexes(self.model, {key: True}, include_heading=not separate)
                if body:
                    yield title, body
        if separate and self.options.actions_show_tables:
            yield "Ações", self._actions_section(tables_only=True)
        if self.options.results_show_tables:
            body = result_annexes(self.model)
            if separate and self.model.analysis_results:
                reactions = self._characteristic_reactions_section(tables_only=True)
                if r"\begin{longtable}" in reactions:
                    body += "\n" + reactions
            if body:
                yield "Resultados por combinação", body
        if self.options.verification_details:
            body = verification_annex(self.model, self.options.verification_grouped, include_heading=not separate)
            if body:
                yield "Verificações detalhadas", body

    def _annexes_section(self) -> str:
        if self.options.separate_annexes:
            return ""
        tables = "\n".join(body for _, body in self._annex_items())
        if not tables:
            return ""
        return "\\clearpage\n\\appendix\n\\section{Anexos}\n" + tables

    def _quantities_section(self) -> str:
        from .material_quantities import material_quantities

        items = material_quantities(self.model)
        parts = ["\\section{Quantitativo de material}"]
        if not items:
            return parts[0] + "\nO modelo não possui barras ou placas.\n"
        if self.model.bars:
            parts.append(
                "Comprimentos medidos entre nós do modelo. Para o aço, o peso é calculado pela massa linear "
                "de cada seção; para concreto e madeira, o volume é calculado pela área da seção e pelo comprimento."
            )
        if self.model.plates:
            parts.append(
                "Nas placas, a área corresponde ao contorno do elemento e o volume é calculado "
                "pela área multiplicada pela espessura."
            )
        for kind, caption, heading, decimals in (
            ("Aço", "Comprimento e peso de aço por perfil", "Peso (kg)", 2),
            ("Concreto", "Comprimento e volume de concreto por perfil", "Volume (m$^3$)", 3),
            ("Madeira", "Comprimento e volume de madeira por perfil", "Volume (m$^3$)", 3),
        ):
            selected = [item for item in items if item.kind == kind]
            if not selected:
                continue
            parts.append(f"\\subsection{{{kind}}}")
            families = [
                ("bar", "Barras", "length_m", "Comprimento (m)", caption),
                ("plate", "Placas", "area_m2", "Área (m$^2$)",
                 f"Área e {'peso' if kind == 'Aço' else 'volume'} de placas de {kind.lower()} por espessura"),
            ]
            for element_type, title, dimension_field, dimension_heading, table_caption in families:
                elements = [item for item in selected if item.element_type == element_type]
                if not elements:
                    continue
                table, missing = _material_quantity_table(
                    elements, table_caption, heading, decimals, dimension_field, dimension_heading,
                )
                parts.extend([f"\\subsubsection{{{title}}}", table])
                if missing:
                    parts.append(
                        f"{missing} elementos sem dados suficientes não foram incluídos nos totais. "
                        "O símbolo -- indica quantidade indisponível; * indica soma parcial."
                    )
        unknown = sum(item.kind not in {"Aço", "Concreto", "Madeira"} for item in items)
        if unknown:
            parts.append(f"{unknown} elementos sem classificação de material não foram incluídos nos quantitativos.")
        return "\n".join(parts) + "\n"

    def _conclusions_section(self) -> str:
        text = self.options.conclusions_text.strip()
        if not text:
            return ""
        return "\\section{Conclusões}\n" + tex_escape(text) + "\n"


def _material_quantity_table(items, caption, heading, decimals, dimension_field, dimension_heading):
    """The approved profile table, using length for bars or area for plates."""
    grouped = defaultdict(lambda: defaultdict(list))
    for item in items:
        grouped[item.material][item.description].append(item)
    rows = []
    for material_index, (material, profiles) in enumerate(sorted(grouped.items())):
        if material_index:
            rows.append(r"\midrule")
        material_items = []
        for profile_index, (profile, members) in enumerate(sorted(profiles.items())):
            material_items.extend(members)
            quantities = [item.quantity for item in members if item.quantity is not None]
            dimensions = [getattr(item, dimension_field) for item in members if getattr(item, dimension_field) is not None]
            quantity = number(sum(quantities), decimals) if quantities else "--"
            if quantities and len(quantities) != len(members):
                quantity += r"\textsuperscript{*}"
            dimension = number(sum(dimensions), 2) if dimensions else "--"
            rows.append(
                f"{tex_escape(material) if profile_index == 0 else ''} & {tex_escape(profile)} & "
                f"{dimension} & {quantity}\\\\"
            )
        quantities = [item.quantity for item in material_items if item.quantity is not None]
        dimensions = [getattr(item, dimension_field) for item in material_items if getattr(item, dimension_field) is not None]
        subtotal = number(sum(quantities), decimals) if quantities else "--"
        if quantities and len(quantities) != len(material_items):
            subtotal += r"\textsuperscript{*}"
        dimension = number(sum(dimensions), 2) if dimensions else "--"
        rows.extend([
            r"\cmidrule(l){2-4}",
            f" & \\textit{{Subtotal}} & \\textit{{{dimension}}} & \\textit{{{subtotal}}}\\\\",
        ])
    known = [item.quantity for item in items if item.quantity is not None]
    dimensions = [getattr(item, dimension_field) for item in items if getattr(item, dimension_field) is not None]
    missing = len(items) - len(known)
    total_label = "Total conhecido" if missing else "Total"
    total_value = number(sum(known), decimals) if known else "--"
    total_dimension = number(sum(dimensions), 2) if dimensions else "--"
    rows.extend([
        r"\midrule",
        f"\\textbf{{{total_label}}} & & \\textbf{{{total_dimension}}} & \\textbf{{{total_value}}}\\\\",
    ])
    header = f"Material & Perfil & {dimension_heading} & {heading}\\\\"
    table = (
        "{\\small\n\\begin{longtable}{llrr}\n"
        f"\\caption{{{caption}}}\\\\\n\\toprule\n{header}\n\\midrule\n\\endfirsthead\n"
        f"\\toprule\n{header}\n\\midrule\n\\endhead\n"
        "\\bottomrule\n\\endfoot\n" + "\n".join(rows) + "\n\\end{longtable}\n}"
    )
    return table, missing


def _result_combinations(model, limit_state: str | None = None) -> tuple[str, ...]:
    """Analyzed combinations of a given limit state within the active action group."""
    available = {result.load_reference for result in getattr(model, "analysis_results", ())}
    return tuple(
        item.name for item in model.load_combinations.values()
        if item.name in available and (limit_state is None or item.limit_state == limit_state)
        and item.action_group in (None, model.selected_action_group)
    )


def _service_combinations(model) -> tuple[str, ...]:
    return _result_combinations(model, "ELS")


def default_deformed_combinations(model) -> tuple[str, ...]:
    """Combinações analisadas do grupo ativo."""
    return _result_combinations(model)


def export_structure_report(
    model,
    destination: str | Path,
    options: ReportOptions | None = None,
    *,
    compile_pdf: bool = True,
    progress: Callable[[str], None] | None = None,
    cover_support_mesh=None,
    cover_model_image=None,
) -> ReportExport:
    """Gera o laudo.

    ``destination`` terminado em ``.pdf``: o projeto LaTeX vai para a pasta
    ``<nome>_latex`` ao lado e o PDF compilado é copiado para o destino.
    ``destination`` terminado em ``.tex``: grava o projeto naquela pasta e
    compila apenas se ``compile_pdf`` for verdadeiro.
    """
    destination = Path(destination)
    as_pdf = destination.suffix.lower() == ".pdf"
    folder = destination.with_name(f"{destination.stem}_latex") if as_pdf else destination.parent
    builder = StructureReportBuilder(
        model, options, cover_support_mesh=cover_support_mesh,
        cover_model_image=cover_model_image,
    )
    tex_path = builder.build(folder, progress)
    if not as_pdf:
        tex_path = tex_path.replace(destination) if tex_path != destination else tex_path
    export = ReportExport(tex_path=tex_path, annex_tex_paths=builder.annex_tex_paths)
    if not (as_pdf or compile_pdf):
        return export
    engine = find_latex_engine()
    export.engine = engine
    if engine is None:
        export.error = (
            "Nenhum compilador LaTeX foi encontrado (pdflatex, lualatex, xelatex ou tectonic). "
            f"O projeto LaTeX foi salvo em {folder} para compilar depois (por exemplo, no Overleaf)."
        )
        return export
    if progress:
        progress("Compilando o PDF")
    try:
        pdf = compile_latex(tex_path, engine)
        annexes = {}
        for title, source in export.annex_tex_paths.items():
            if progress:
                progress("Compilando o PDF dos anexos")
            annexes[title] = compile_latex(source, engine)
            clean_auxiliary_files(source)
    except LatexCompilationError as exc:
        export.error = str(exc)
        return export
    clean_auxiliary_files(tex_path)
    if as_pdf:
        shutil.copyfile(pdf, destination)
        export.pdf_path = destination
    else:
        export.pdf_path = pdf
    export.annex_pdf_paths = copy_annex_pdfs(annexes, export.pdf_path)
    return export


def copy_annex_pdfs(annexes: dict[str, Path], destination: Path) -> dict[str, Path]:
    """Name annexes after the selected report without overwriting existing siblings."""
    saved = {}
    for title, source in annexes.items():
        stem = f"{destination.stem} - {title}"
        path = destination.with_name(stem + ".pdf")
        index = 2
        while path.exists():
            path = destination.with_name(f"{stem} ({index}).pdf")
            index += 1
        shutil.copyfile(source, path)
        saved[title] = path
    return saved
