# Tandoor2xcookybooky
A tiny script using jinja2 Templating for transscription of recipes into LaTeX documents


- You need to create an API token first. In Tandoor 2.x: Settings → API → create a token (it starts with `tda_`). In Tandoor 1.x: visit [tandoor host and port]/api/access-token/, scope "read".
- Put your Tandoor address and token in `tandoor.env` next to start_engl.py (ignored by git), or set them as environment variables (the token includes `tda_`):
  ```
  TANDOOR_URL=http://192.168.1.10:8080
  TANDOOR_TOKEN=tda_xxxxxxxx
  TANDOOR_LANG=en        # or de
  TANDOOR_BW=0           # 1 = black-and-white output
  ```
  Use the address you open Tandoor with in the browser: Tandoor answers `400 Bad Request` for hosts that aren't in its `ALLOWED_HOSTS` (e.g. `localhost`).
- Two templates: `templates/xcookybooky-english-11pt.txt` (default) and `templates/xcookybooky-nswissgerman-11pt.txt` (`--lang de`). You may want to adjust pdfauthor={yourname} and the text size there.
- adjust xcookybooky.cfg to your needs
- run `python3 start_engl.py` (asks for an ID or `a`), or `python3 start_engl.py --all`, or `--id 12 --id 15`; `--out DIR` picks the output folder
- `python3 start_engl.py --from-json "Example/exported_recipes/Tandoor export/1/recipe.json"` renders a recipe offline, without the API
- `./build_pdfs.sh [DIR]` compiles every exported .tex file to `DIR/pdf/` using the `texlive/texlive` Docker image (no local LaTeX install needed); LaTeX logs go to `DIR/logs/`
- `--bw` makes black-and-white output for black-and-white printers: the green recipe name, red step numbers and notes box, and blue links become black, and `build_pdfs.sh` / `make_cookbook.py` convert the photos to grayscale. `--color` switches it off again. To make it the default, set `TANDOOR_BW=1` in `tandoor.env` or `BLACK_AND_WHITE = True` near the top of start_engl.py
- `python3 make_cookbook.py [DIR] [--title "..."]` then combines all built recipes into `DIR/Cookbook.pdf`: title page, clickable table of contents, bookmarks, recipes in alphabetical order with continuous page numbers

Works with Tandoor 2.x. What the exporter takes care of:

- **Steps:** imported recipes usually keep all instructions in one Tandoor step with a numbered list. Each list item (or paragraph) becomes its own numbered xcookybooky step; short lead-ins like "Make the sauce:" are printed in bold in front of the next paragraph. Ingredient templates (`{{ ingredients[0] }}`) are resolved by Tandoor.
- **Notes:** text after the numbered list (storage tips, variations, add-ins) goes into the hint box at the bottom, headed "Notes".
- **Servings:** shown with Tandoor's servings unit when it is a real one ("18 bagels"), otherwise "servings". Tandoor's default of 1 serving with no unit is left out.
- **Text:** LaTeX special characters are escaped, quotes are typeset, temperatures and time ranges are formatted, and characters pdflatex can't print (invisible joiners, checkbox symbols from recipe sites, emoji) are replaced or dropped; dropped ones are listed at the end of the export.
- **Layout:** long titles get a smaller font so they fit on one line; empty times/servings/source/notes are left out; recipes without instructions get no "Preparation" heading; recipes with neither ingredients nor instructions are skipped.
- **Images:** the real format is detected from the file (websites often serve WebP as .jpg). JPEG/PNG are used as-is; other formats are converted to JPEG if Pillow is installed (`sudo apt install python3-pil`), otherwise the recipe has no picture.

What does this do?

This script saves one or all (user selection. The ID is the last number shown in URL bar when viewing a recipe) recipes from Tandoor recipes into .tex files using xcookybooky package and downloads its corresponding image. You will need to render these files with a LaTeX interpreter. The simplest way to do this is uploading all of the .tex files and the Picture folder to overleaf.com. In the same folder as .tex files in overleaf add xcookybooky.cfg and edit it to your needs. You can adjust the language of headers here.

Plurals as well as Fractions are supported. If you (like me) like to have empty units for normally unitless items but don't want to miss out on conversion functions, you can create a unit "-" (without quotation marks) in Tandoor recipes. This will be filtered when creating the .tex file.
Earlier versions used Tandoor's servings text to show kitchen supplies in the hint box. The hint box now holds the recipe's notes, and the servings text is used as the servings unit.

Steps that fit on a single line get an empty second line so the large step numbers don't run into each other.

![image](https://github.com/user-attachments/assets/a8b35a96-35c9-476d-a85f-af443b45c91d)
