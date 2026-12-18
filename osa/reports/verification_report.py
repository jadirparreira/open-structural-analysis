"""Verification figure, element results and optional calculator annex."""

from pathlib import Path

from osa.verification.elements import displayed_verifications
from osa.verification.utilization_colors import (
    UNAVAILABLE_UTILIZATION_COLOR, display_utilization, utilization_band_color,
)
from . import figures
from .latex import percent, tex_escape
from .structure_report import profile_label


def _status(result, ratio):
    if result.get("has_rejected_check") or (ratio is not None and ratio > 1):
        return r"\textcolor{nok}{Reprovado}"
    if result.get("status") == "checked" and ratio is not None:
        return r"\textcolor{ok}{Aprovado}"
    return "Não verificado"


def _profile(model, element):
    return ", ".join(dict.fromkeys(profile_label(model.bars[name]) for name in element.member_names))


def verification_section(model, folder: Path, grouped: bool) -> str:
    heading = "\\section{Verificações}\n"
    if not model.bars:
        return heading + "O modelo não possui barras para verificação.\n"
    colors = {}
    rows = []
    for element, result in displayed_verifications(model, grouped):
        ratio = display_utilization(result)
        color = utilization_band_color(ratio)
        if color is None:
            color, ratio = UNAVAILABLE_UTILIZATION_COLOR, None
        colors.update(dict.fromkeys(element.member_names, color))
        fields = (
            tex_escape(element.name), tex_escape(_profile(model, element)),
            tex_escape(result.get("critical_check") or "—"),
            tex_escape(result.get("critical_combination") or "—"),
            percent(ratio, 1) if ratio is not None else "—", _status(result, ratio),
        )
        rows.append(" & ".join(fields) + r"\\")
    figures.render_verification_model(model, folder / "verificacoes.pdf", colors)
    mode = "barras agrupadas" if grouped else "barras individuais"
    columns = "".join(
        r">{\raggedright\arraybackslash}p{" + width + r"\textwidth}" if width else "r"
        for width in ("0.15", "0.16", "0.20", "0.16", None, "0.15")
    )
    header = r"Elemento & Perfil & Verificação governante & Combinação & Taxa & Situação\\"
    return (
        heading
        + "\\begin{figure}[H]\n\\centering\n"
        + r"\includegraphics[width=\textwidth,height=0.35\textheight,keepaspectratio]{fig/verificacoes.pdf}" + "\n"
        + f"\\caption{{Taxa de utilização das {mode} (\\%). Cinza indica taxa indisponível.}}\n"
        + "\\end{figure}\n"
        + r"""{\footnotesize
\setlength{\tabcolsep}{3pt}
\begin{longtable}{@{}""" + columns + r"""@{}}
\caption{Resultados por elemento estrutural}\\
"""
        + f"\\toprule\n{header}\n\\midrule\n\\endfirsthead\n"
        + f"\\toprule\n{header}\n\\midrule\n\\endhead\n"
        + "\\bottomrule\n\\endfoot\n" + "\n".join(rows) + "\n\\end{longtable}\n}\n"
    )


def verification_annex(model, grouped: bool, *, include_heading=True) -> str:
    from osa.memorial_data import calculation_memory
    from .memorial_latex import element_annex_body

    if not model.bars:
        return ""
    parts = [r"\subsection{Verificações detalhadas}"] if include_heading else []
    parts.append(r"\begingroup\emergencystretch=2em")
    level = "subsubsection" if include_heading else "subsection"
    for element, result in displayed_verifications(model, grouped):
        title = f"{element.name} — {_profile(model, element)}"
        if result.get("checks"):
            memory = calculation_memory(model, element.member_names, individual=not grouped)
            body = element_annex_body(memory)
        else:
            body = tex_escape(result.get("detail") or "Sem verificação disponível.")
        parts.append("\\" + level + "{" + tex_escape(title) + "}\n" + body)
    parts.append(r"\endgroup")
    return "\n\n".join(parts)
