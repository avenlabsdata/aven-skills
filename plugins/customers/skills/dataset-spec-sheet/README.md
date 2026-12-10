# dataset-spec-sheet

Maintainer notes. `SKILL.md` is the procedure Claude follows.

The skill creates a branded Google Doc that describes datasets for a
customer. The layout, the brand and the field list are in this folder.
The dataset facts are not. They come from the user on each run.

## Change the look

Edit `brand.json`. The script reads it on each run.

| Key | What |
|---|---|
| `company` | Name in the default title. |
| `default_title` | Title when the content file has none. |
| `logo_url` | Public URL of the logo. Empty means no logo. |
| `logo_width_px`, `logo_height_px` | Size of the logo in the doc. Keep the ratio of the image. |
| `font`, `body_size_pt` | Body font. Use a font that Google Docs has. |
| `text_color`, `muted_color`, `heading_color` | Text colors. |
| `table_header_fill`, `table_header_text`, `table_border_color` | Table header and borders. |
| `facts_label_fill` | Fill of the label column in a facts table. |
| `footer` | One line at the end of the doc. Empty means no footer. |

## Change the logo

1. Replace `assets/aven-logo.png`. Use a PNG. Google Docs does not take SVG.
2. Set `logo_width_px` and `logo_height_px` to the ratio of the new image.
3. Merge to `main`. Google fetches the logo from the `main` URL, so a
   logo on a branch does not show.

## Change the fields

Edit `references/fields.md`. Add a section for a new data type there.
Do not put dataset numbers in this repository.

## Tests

    python3 tests/dataset-spec-sheet/run_tests.py

The tests use the example content and invented names. They read no
network and no Drive.
