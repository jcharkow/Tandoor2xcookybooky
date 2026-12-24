#!/usr/bin/env python3
"""Combine exported recipe .tex files into one cookbook PDF.

Usage: python3 make_cookbook.py [DIR] [--title "Our Recipes"] [--no-build]

Reads every recipe .tex file in DIR (default: exported_recipes), as written by
start_engl.py, and writes DIR/cookbook/Cookbook.tex: a title page, a table of
contents and all recipes in alphabetical order, with page numbers running through
the whole book. Then it compiles it with the texlive/texlive Docker image
(three pdflatex passes, so the contents page numbers are right) and copies the
result to DIR/Cookbook.pdf. Exports made with --bw are converted to grayscale.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys

BEGIN = "\\begin{document}"
END = "\\end{document}"

TITLE_PAGE = r"""
\begin{titlepage}
\centering
\vspace*{0.3\textheight}
{\fontsize{40}{48}\selectfont %(title)s\par}
\vspace{1.5cm}
{\Large %(count)d %(recipes_word)s\par}
\vfill
{\large \today\par}
\end{titlepage}
\begingroup
\makeatletter
\renewcommand*{\l@subsection}{\@dottedtocline{2}{0em}{2.3em}}  %% dotted leaders, no indent
\renewcommand{\contentsname}{%(contents_word)s}
\makeatother
\setlength{\parskip}{0pt}
\renewcommand{\baselinestretch}{1.15}\normalsize
\tableofcontents
\thispagestyle{empty}
\clearpage
\endgroup
\markboth{}{}
\setcounter{page}{1}
"""

WORDS = {
    "en": {"title": "Recipes", "recipes": "recipes", "recipe": "recipe", "contents": "Contents"},
    "de": {"title": "Rezepte", "recipes": "Rezepte", "recipe": "Rezept", "contents": "Inhalt"},
}


def latex_escape(text):
    specials = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#",
                "_": r"\_", "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\^{}"}
    return "".join(specials.get(c, c) for c in text)


def split_tex(path):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    if BEGIN not in text or END not in text:
        return None, None
    preamble, rest = text.split(BEGIN, 1)
    body = rest.rsplit(END, 1)[0]
    return preamble, body


def build_cookbook_tex(directory, title):
    tex_files = sorted(
        (f for f in os.listdir(directory) if f.endswith(".tex")),
        key=lambda f: f.casefold(),
    )
    recipes = []
    preamble = None
    for name in tex_files:
        if not os.path.exists(os.path.join(directory, "pdf", name[:-4] + ".pdf")):
            print(f"Skipping {name}: no PDF in pdf/ (it failed to build or wasn't built yet)")
            continue
        pre, body = split_tex(os.path.join(directory, name))
        if pre is None:
            print(f"Skipping {name}: not a recipe file")
            continue
        preamble = preamble or pre
        # first pages get the book's page number (the single PDFs leave it out)
        body = body.replace("\\thispagestyle{empty}", "\\thispagestyle{recipefirst}", 1)
        recipes.append(body)
    if not recipes:
        sys.exit(f"No built recipes found in {directory}. Run build_pdfs.sh first.")

    lang = "de" if "ngerman" in preamble else "en"
    words = WORDS[lang]
    title = title or words["title"]
    preamble = re.sub(r"pdftitle=\{.*?\},", lambda m: "pdftitle={%s}," % latex_escape(title), preamble, count=1)
    preamble = preamble.replace("pdfsubject={Recipe}", "pdfsubject={Cookbook}")
    preamble = preamble.replace("pdfpagemode={UseNone}", "pdfpagemode={UseOutlines}")
    # Pictures/ and xcookybooky.cfg live one folder up
    preamble += "\\graphicspath{{../}}\n"
    # first page of a recipe: no header, page number bottom right like the other pages
    preamble += ("\\fancypagestyle{recipefirst}{\\fancyhf{}\\fancyfoot[R]{\\textbf{\\thepage}}"
                 "\\renewcommand{\\headrulewidth}{0pt}}\n")

    parts = [preamble, BEGIN, TITLE_PAGE % {
        "title": latex_escape(title),
        "count": len(recipes),
        "recipes_word": words["recipes"] if len(recipes) != 1 else words["recipe"],
        "contents_word": words["contents"],
    }]
    for body in recipes:
        # a group per recipe, so per-recipe settings (\nopreparation, title size) don't leak
        parts.append("\\begingroup\n" + body.strip() + "\n\\clearpage\n\\endgroup\n")
    parts.append(END + "\n")
    black_and_white = re.search(r"^%% black-and-white", preamble, re.M) is not None
    return "\n".join(parts), len(recipes), black_and_white


def compile_cookbook(directory, black_and_white=False):
    work = os.path.abspath(directory)
    cmd = [
        "docker", "run", "--rm", "--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp",
        "-v", f"{work}:/work", "-w", "/work/cookbook", "texlive/texlive:latest", "sh", "-c",
        "for i in 1 2 3; do pdflatex -interaction=nonstopmode -halt-on-error Cookbook.tex >/dev/null 2>&1 || exit 1; done",
    ]
    if black_and_white:
        # exported with --bw: convert everything, photos included, to grayscale
        cmd[-1] += ("; mv Cookbook.pdf Cookbook-color.pdf && gs -q -o Cookbook.pdf -sDEVICE=pdfwrite"
                    " -sColorConversionStrategy=Gray -dProcessColorModel=/DeviceGray"
                    " -dDownsampleGrayImages=false Cookbook-color.pdf")
    if subprocess.run(cmd).returncode != 0:
        sys.exit(f"pdflatex failed, see {directory}/cookbook/Cookbook.log")
    shutil.copyfile(os.path.join(directory, "cookbook", "Cookbook.pdf"), os.path.join(directory, "Cookbook.pdf"))


def main():
    parser = argparse.ArgumentParser(description="Combine exported recipes into one cookbook PDF.")
    parser.add_argument("dir", nargs="?", default="exported_recipes", help="export folder (default: exported_recipes)")
    parser.add_argument("--title", help='cookbook title (default: "Recipes", or "Rezepte" for German exports)')
    parser.add_argument("--no-build", action="store_true", help="only write cookbook/Cookbook.tex")
    args = parser.parse_args()

    tex, count, black_and_white = build_cookbook_tex(args.dir, args.title)
    out_dir = os.path.join(args.dir, "cookbook")
    os.makedirs(out_dir, exist_ok=True)
    shutil.copyfile(os.path.join(os.path.dirname(os.path.abspath(__file__)), "xcookybooky.cfg"),
                    os.path.join(out_dir, "xcookybooky.cfg"))
    with open(os.path.join(out_dir, "Cookbook.tex"), "w", encoding="utf-8") as f:
        f.write(tex)
    print(f"Wrote {out_dir}/Cookbook.tex with {count} recipes")
    if not args.no_build:
        compile_cookbook(args.dir, black_and_white)
        print(f"Built {args.dir}/Cookbook.pdf")


if __name__ == "__main__":
    main()
