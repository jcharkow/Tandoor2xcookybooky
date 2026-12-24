#!/bin/sh
# Compile every exported .tex file to PDF using the texlive/texlive Docker image.
# Usage: ./build_pdfs.sh [folder]   (default: exported_recipes)
# Recipes exported with --bw are converted to grayscale with Ghostscript.
set -eu

DIR=$(cd "${1:-exported_recipes}" && pwd)
CFG=$(cd "$(dirname "$0")" && pwd)/xcookybooky.cfg
cp "$CFG" "$DIR/xcookybooky.cfg"
mkdir -p "$DIR/pdf" "$DIR/logs"

docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -v "$DIR:/work" -w /work texlive/texlive:latest sh -c '
  ok=0; failed=0
  for f in *.tex; do
    # twice, so page references (Fortsetzung on page 2) are right
    if pdflatex -interaction=nonstopmode -halt-on-error -output-directory=logs "$f" >/dev/null 2>&1 &&
       pdflatex -interaction=nonstopmode -halt-on-error -output-directory=logs "$f" >/dev/null 2>&1; then
      if grep -q "^%% black-and-white" "$f"; then
        # black-and-white export: convert everything, photos included, to grayscale
        gs -q -o "pdf/${f%.tex}.pdf" -sDEVICE=pdfwrite -sColorConversionStrategy=Gray \
           -dProcessColorModel=/DeviceGray -dDownsampleGrayImages=false "logs/${f%.tex}.pdf"
      else
        mv "logs/${f%.tex}.pdf" pdf/
      fi
      ok=$((ok + 1))
    else
      echo "FAILED: $f (see logs/${f%.tex}.log)"
      failed=$((failed + 1))
    fi
  done
  echo "Built $ok PDF(s), $failed failed."
'
