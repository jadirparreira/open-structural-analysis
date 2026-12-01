import os
import re
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from osa.reports import latex
from osa.reports.geometry_annexes import _table
from osa.reports.table_pagination import paginate_longtables


def test_longtable_instrumentation_preserves_nested_titles_labels_and_untitled_tables():
    title = r"Máximo ($\eta_{\max}$) e \{referência\}"
    source = (
        "\\begin{longtable}{lr}\n\\caption{" + title + "}\\label{tab:original}\\\\\n"
        "Perfil & Valor\\\\\n\\endfirsthead\nPerfil & Valor\\\\\n\\endhead\n"
        "W 200 & 1,0\\\\\n\\end{longtable}"
    )
    result = paginate_longtables(source)
    assert r"\OSAlongtableSetup{" + title + "}" in result
    assert r"\caption[" + title + r"]{\OSAlongtableTitle}\label{tab:original}" in result
    assert r"\OSAlongtableFinish" in result
    assert "W 200 & 1,0" in result
    assert paginate_longtables(result) == result
    untitled = r"\begin{longtable}{ll}Parâmetro & Valor\\\end{longtable}"
    assert paginate_longtables(untitled) == untitled


@pytest.mark.skipif(latex.find_latex_engine() is None, reason="nenhum compilador LaTeX disponível")
def test_longtable_titles_count_actual_parts_and_keep_all_rows(tmp_path):
    from PySide6.QtPdf import QPdfDocument
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    tables = (
        ("Tabela curta", "S", 2),
        ("Lista longa de nós", "L", 179),
        ("Lista longa de barras", "M", 90),
    )
    body = "\n".join(
        _table(title, ("Identificador", "Valor"), "lr", [
            (f"{prefix}{index:04d}", str(index)) for index in range(1, count + 1)
        ])
        for title, prefix, count in tables
    )
    path = tmp_path / "partes.tex"
    path.write_text(paginate_longtables(
        latex.preamble(latex.DocumentStyle()) + "\n\\begin{document}\n" + body + "\n\\end{document}\n"
    ), encoding="utf-8")
    pdf = latex.compile_latex(path)
    document = QPdfDocument()
    assert document.load(str(pdf)) == QPdfDocument.Error.None_
    pages = [
        " ".join(document.getAllText(index).text().split()) for index in range(document.pageCount())
    ]
    for number, (title, prefix, count) in enumerate(tables, start=1):
        pattern = re.compile(
            rf"Tabela {number}:\s*{re.escape(title)}"
            r"(?:\s*\(parte (\d+) de (\d+)\))?"
        )
        captions = [match for page in pages for match in pattern.finditer(page)]
        if count == 2:
            assert len(captions) == 1 and captions[0].group(1) is None
        else:
            assert len(captions) >= 2
            assert [int(match.group(1)) for match in captions] == list(range(1, len(captions) + 1))
            assert {int(match.group(2)) for match in captions} == {len(captions)}
        for index in range(1, count + 1):
            assert " ".join(pages).count(f"{prefix}{index:04d}") == 1
    document.close()
    app.processEvents()


def test_non_tectonic_compilation_waits_for_auxiliary_references_to_stabilize(tmp_path, monkeypatch):
    path = tmp_path / "partes.tex"
    path.write_text("documento")
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        path.with_suffix(".aux").write_text("primeira" if len(calls) == 1 else "estável")
        path.with_suffix(".pdf").write_bytes(b"%PDF")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(latex.subprocess, "run", run)
    monkeypatch.setattr(latex.shutil, "which", lambda _engine: "/usr/bin/pdflatex")
    assert latex.compile_latex(path, engine="pdflatex") == path.with_suffix(".pdf")
    assert len(calls) == 3
