"""Títulos e contagem real de partes das tabelas longas do memorial."""

import re

LONGTABLE_PAGINATION_PREAMBLE = r"""
\makeatletter
\newcounter{OSAlongtable}
\newcount\OSA@part
\newbox\OSA@columns
\newif\ifOSA@tableactive
\newcommand{\OSAlongtableSetup}[1]{%
  \stepcounter{OSAlongtable}%
  \edef\OSA@id{\arabic{OSAlongtable}}%
  \def\OSA@title{#1}%
  \global\OSA@part=1\relax
  \OSA@tableactivetrue
}
\newcommand{\OSA@total}{%
  \@ifundefined{OSAparts@\OSA@id}{1}{\csname OSAparts@\OSA@id\endcsname}%
}
\newcommand{\OSAlongtableTitle}{%
  \OSA@title
  \ifnum\OSA@total>1\relax\space(parte 1 de \OSA@total)\fi
}
\newcommand{\OSA@continuation}[1]{%
  \setbox\LT@head=\vbox{%
    \let\par\@@par
    \hsize=\textwidth
    \vskip\abovecaptionskip
    \noindent\parbox{\textwidth}{%
      \centering\small
      \textbf{\tablename~\thetable:}\space
      \OSA@title\space(parte #1 de \OSA@total)\par
    }\par
    \vskip 6pt
    \vskip\belowcaptionskip
    \nointerlineskip\copy\OSA@columns
  }%
}
\let\OSA@LTstart\LT@start
\def\LT@start{%
  \ifOSA@tableactive
    \setbox\OSA@columns=\copy\LT@head
    \OSA@continuation{2}%
  \fi
  \OSA@LTstart
}
\let\OSA@LToutput\LT@output
\def\LT@output{%
  \ifOSA@tableactive
    \ifnum\outputpenalty<-\@Mi\else
      \global\advance\OSA@part\@ne
      \OSA@continuation{\the\OSA@part}%
    \fi
  \fi
  \OSA@LToutput
}
\newcommand{\OSAlongtableFinish}{%
  \immediate\write\@auxout{%
    \string\expandafter\string\gdef\string\csname\space
    OSAparts@\OSA@id\string\endcsname{\the\OSA@part}%
  }%
  \OSA@tableactivefalse
}
\makeatother
"""

_TABLE = re.compile(r"\\begin\{longtable\}.*?\\end\{longtable\}", re.DOTALL)
_CAPTION = re.compile(r"\\caption(?:\[[^\]]*\])?\{")


def paginate_longtables(document: str) -> str:
    """Instrumenta apenas tabelas com título, preservando rótulos e cabeçalhos."""
    def replace_table(match):
        table = match.group()
        caption = _CAPTION.search(table)
        if caption is None or r"\OSAlongtableTitle" in table:
            return table
        start = caption.end()
        depth = 1
        end = start
        while end < len(table) and depth:
            if table[end] == "\\":
                end += 2
                continue
            if table[end] == "{":
                depth += 1
            elif table[end] == "}":
                depth -= 1
            end += 1
        if depth:
            return table
        title = table[start:end - 1]
        table = (
            table[:caption.start()]
            + r"\caption[" + title + r"]{\OSAlongtableTitle}"
            + table[end:]
        )
        return r"\OSAlongtableSetup{" + title + "}\n" + table + "\n" + r"\OSAlongtableFinish"

    return _TABLE.sub(replace_table, document)
