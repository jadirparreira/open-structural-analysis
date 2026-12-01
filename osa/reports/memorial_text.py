"""Redação automática compartilhada entre a prévia e o memorial."""

import re
from importlib.metadata import PackageNotFoundError, version as package_version

OBJECT_PURPOSES = (
    ("Análise e dimensionamento", "design"),
    ("Análise e verificação", "verification"),
    ("Avaliação de estrutura existente", "assessment"),
)


def commercial_version(version: str | None = None) -> str:
    if version is None:
        try:
            version = package_version("open-structural-analysis")
        except PackageNotFoundError:
            return ""
    match = re.match(r"\d{4}\.\d+", version)
    return match.group() if match else ""


def object_paragraphs(
    *, work: str = "", address: str = "", model=None, version: str | None = None,
    purpose: str = "verification", show_location: bool = True,
    show_dimensions: bool = True, show_software: bool = True, exclusions: str = "",
) -> list[str]:
    action, outcome = {
        "design": ("a análise e o dimensionamento estrutural", "o dimensionamento"),
        "verification": ("a análise e a verificação estrutural", "as verificações"),
        "assessment": ("a avaliação da estrutura existente", "a avaliação"),
    }.get(purpose, ("a análise e a verificação estrutural", "as verificações"))
    subject = f"da obra {work.strip()}" if work.strip() else "da estrutura em análise"
    introduction = f"O presente memorial de cálculo tem por objeto {action} {subject}"
    if show_location and address.strip():
        introduction += f", com localização em {address.strip()}"
    if show_dimensions and model is not None:
        points = [(node.x, node.y, node.z) for node in model.nodes.values()]
        for plate in getattr(model, "plates", {}).values():
            points.extend(plate.contour)
        if points:
            x = max(point[0] for point in points) - min(point[0] for point in points)
            y = max(point[1] for point in points) - min(point[1] for point in points)
            if x > 0 and y > 0:
                dimensions = f"{x:.2f} × {y:.2f}".replace(".", ",")
                introduction += f", com dimensões aproximadas em planta de {dimensions} m"
    introduction += (
        ". O estudo tem como finalidade avaliar o comportamento da estrutura sob as ações consideradas "
        f"e apresentar os critérios, os procedimentos e os resultados que fundamentam {outcome} "
        "dos elementos abrangidos pelo modelo."
    )
    description = ""
    if show_software:
        software = f"Open Structural Analysis {commercial_version(version)}".strip()
        description = f"A estrutura foi modelada e analisada no {software}. "
    description += (
        "O documento apresenta a caracterização da estrutura, os materiais adotados, as hipóteses de "
        "modelagem, as ações e suas combinações, os resultados da análise e as verificações dos "
        "estados-limite último (ELU) e de serviço (ELS)."
    )
    scope = (
        "A abrangência deste memorial limita-se aos elementos representados no modelo e às verificações "
        "expressamente apresentadas. Os resultados devem ser interpretados em conjunto com as hipóteses, "
        "os critérios e as limitações descritos ao longo do documento."
    )
    if exclusions.strip():
        scope += f" Não integram o escopo: {exclusions.strip().rstrip('.')}."
    return [introduction, description, scope]
