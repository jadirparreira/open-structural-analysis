"""Text substitutions applied before painting a preliminary PDF."""
import re


_NUMERIC_VALUE = re.compile(r"[+−-]?\d+(?:[.,]\d+)*(?:/\d+(?:[.,]\d+)*)?")

PRELIMINARY_HIDDEN_INFORMATION = (
    ("dimensions", "valores das cotas"),
    ("element_identifiers", "dimensões das seções dos elementos"),
    ("weld_marks", "valores das marcas de solda"),
    ("steel_profiles", "dimensões, materiais, pesos e comprimentos da lista de perfis de aço"),
    ("steel_plates", "dimensões, materiais, pesos e comprimentos da lista de chapas de aço"),
    ("accessories", "dimensões, materiais e quantidades da lista de acessórios"),
)


def preliminary_notice_text(settings: dict) -> str:
    text = ("Esta emissão apresenta uma versão preliminar do projeto. "
            "As informações indicadas por “?” serão apresentadas integralmente na versão final do projeto.")
    hidden = [description for key, description in PRELIMINARY_HIDDEN_INFORMATION
              if settings.get(f"preliminary_{key}", True)]
    if hidden:
        text += "\n\nNesta emissão, estão ocultados: " + "; ".join(hidden) + "."
    return text


def mask_numeric_values(text: str) -> str:
    """Keep prefixes, separators and units, replacing each numeric value with ?."""
    return _NUMERIC_VALUE.sub("?", text)


def mask_accessory_name(text: str, materials=()) -> str:
    """Remove supplied material descriptions before masking accessory dimensions."""
    for material in sorted(materials, key=len, reverse=True):
        if material:
            pattern = r"\s*".join(re.escape(part) for part in material.split())
            text = re.sub(pattern, "?", text, flags=re.IGNORECASE)
    # Legacy accessory rows have only a description and quantity.
    text = re.sub(r"\b(?:ASTM|SAE|NBR|DIN|ISO)\s*[A-Z]*\s*\d[\w.,-]*(?:\s+(?:Gr\.?|AR|MR|ZAR)\s*[\w.-]+)?",
                  "?", text, flags=re.IGNORECASE)
    return mask_numeric_values(text)


def preliminary_identifier_text(text: str, role: str, identification: dict) -> str:
    """Preserve element names/identities; mask section descriptions only."""
    kind = identification.get("kind")
    descriptive_component = kind == "component_plate" or (
        kind == "component_fastener"
        and str(identification.get("unwrapped_text", "")).startswith("Barra Redonda Ø")
    )
    legacy_section = not kind and re.match(
        r"^\s*(?:W|HP|I|U|Ue|C|L|T|Z|CH|TC|TQ|TR|BC|BQ|BR|R|Q|RV|CV|\+)\s+\d", text,
    )
    return mask_numeric_values(text) if role == "section" or descriptive_component or legacy_section else text
