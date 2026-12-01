"""Referências bibliográficas e seleção por elementos presentes no modelo.

Edições consultadas em 30/11/2026. A seleção trata do memorial, sem alterar
os critérios ou as rotinas de cálculo do modelo.
"""

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Reference:
    key: str
    edition: str
    title: str
    label: str
    source: str

    @property
    def text(self) -> str:
        return f"ABNT NBR {self.edition} — {self.title}."


REFERENCES = (
    Reference("8800", "8800:2024 Versão Corrigida:2025",
              "Projeto de estruturas de aço e de estruturas mistas de aço e concreto de edificações",
              "Aço e estruturas mistas", "https://www.abntcatalogo.com.br/"),
    Reference("8681", "8681:2025", "Ações e segurança nas estruturas",
              "Ações e segurança", "https://www.dinmedia.de/en/standard/abnt-nbr-8681/396242177"),
    Reference("6120", "6120:2019 Versão Corrigida:2019",
              "Ações para o cálculo de estruturas de edificações", "Ações em edificações",
              "https://www.abntcatalogo.com.br/norma.aspx?ID=431707"),
    Reference("6123", "6123:2023 Versão Corrigida:2025", "Forças devidas ao vento em edificações",
              "Vento", "https://www.dinmedia.de/en/standard/abnt-nbr-6123-errata-1/392191276"),
    Reference("6118", "6118:2026", "Projeto de estruturas de concreto", "Concreto",
              "https://site.abece.com.br/nbr-6118-tem-emenda-publicada-pela-abnt/"),
    Reference("14762", "14762:2010",
              "Dimensionamento de estruturas de aço constituídas por perfis formados a frio",
              "Perfis formados a frio", "https://www.dinmedia.de/en/standard/abnt-nbr-14762/180821430"),
    Reference("7190-1", "7190-1:2022", "Projeto de estruturas de madeira — Parte 1: Critérios de dimensionamento",
              "Madeira", "https://site.abece.com.br/nova-nbr-7190-e-publicada/"),
    Reference("16239", "16239:2013",
              "Projeto de estruturas de aço e de estruturas mistas de aço e concreto de edificações com perfis tubulares",
              "Perfis tubulares", "https://www.dinmedia.de/en/standard/abnt-nbr-16239/199463074"),
)


def automatic_references(model) -> dict[str, bool]:
    selected = {reference.key: reference.key in {"8681", "6120"} for reference in REFERENCES}
    if model is None:
        return selected
    for element in (*model.bars.values(), *getattr(model, "plates", {}).values()):
        material = model.material_types.get(element.material, "")
        # Older files may not include a material-type entry for assigned sections.
        if not material:
            material = next((kind for kind in ("Concreto", "Madeira", "Aço")
                             if element.material.startswith(kind)), "")
        family = getattr(element, "section", "") or ""
        steel_family = family.endswith((" Laminado", " Formado")) or family.startswith(("Tubular ", "Barra "))
        if material == "Concreto":
            selected["6118"] = True
        elif material == "Madeira":
            selected["7190-1"] = True
        elif material == "Aço" or (material in ("", "Indefinido") and steel_family):
            selected["8800"] = True
            if family.endswith(" Formado"):
                selected["14762"] = True
            if family.startswith("Tubular "):
                selected["16239"] = True
    # Include wind when it is declared in the project's action groups/cases.
    wind = re.compile(r"\bvento\b|\bwind\b|\b[WV](?:0|90|180|270)?\b", re.IGNORECASE)
    labels = [f"{action.name} {action.abbreviation}"
              for group in model.action_groups.values() for action in group.actions]
    labels.extend(f"{case.name} {' '.join(case.actions)}" for case in model.load_cases.values())
    labels.extend(action.load_case for action in model.actions.values())
    if model.selected_action_group == "PP+AP+AV+4V" or any(wind.search(label) for label in labels):
        selected["6123"] = True
    return selected


def selected_references(model, overrides=None) -> dict[str, bool]:
    selected = automatic_references(model)
    if isinstance(overrides, dict):
        selected.update({key: value for key, value in overrides.items()
                         if key in selected and isinstance(value, bool)})
    return selected


def references_text(model, overrides=None) -> str:
    selected = selected_references(model, overrides)
    return "\n\n".join(f"• {reference.text}" for reference in REFERENCES if selected[reference.key])
