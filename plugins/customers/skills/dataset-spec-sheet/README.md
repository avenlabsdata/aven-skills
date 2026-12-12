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
| `doc_title` | Standard title of the Google Doc. The review checks a doc title against it. |
| `logo_url` | Public URL of the logo. Empty means no logo. |
| `logo_width_px`, `logo_height_px` | Size of the logo in the page header. Keep the ratio of the image. |
| `font`, `body_size_pt` | Body font. Use a font that Google Docs has. |
| `page_margin_pt`, `page_margin_bottom_pt` | Left and right page margins, and the bottom margin. `fix_format.py` sets them, because the Drive converter ignores margins. The top margin stays at the Docs default, because the page header is there. |
| `heading_font`, `heading_sizes_pt`, `heading_weights` | Heading font, and the sizes and weights of the title, dataset and block headings. Weight 400 is regular, 500 is medium, 700 is bold. |
| `link_color` | Color of a link. A link is also underlined. |
| `text_color`, `muted_color` | Body text, and the gray of the header text and the "Prepared for" line. |
| `heading_color`, `dataset_heading_color`, `subheading_color` | Colors of the title, the dataset headings and the block headings. |
| `table_header_fill`, `table_header_text`, `table_header_size_pt`, `table_header_divider` | Header row: fill, text color, text size, and the color of the thin lines between its columns. The builder writes the column names in capitals. |
| `summary_column_widths_pct` | Widths of the five columns of the summary table, in percent of the text width. The format step sets them, and the width of the label column, on a table that has columns of equal width. It does not change a table that a person adjusted. |
| `table_border_color`, `table_end_rule` | The thin line between rows, and the darker line below the last row of a table. Tables have no side borders. |
| `facts_label_fill`, `facts_label_text`, `facts_label_width_pct` | Label column of a facts table: fill, text color, and width as a share of the table. The labels have weight 500, which `fix_format.py` sets. |
| `header_text`, `header_size_pt`, `header_margin_pt` | Text at the left of the page header (`{date}` becomes the date of the content file, in capitals), its size, and the distance of the header from the top of the page. The logo is at the right. Claude adds the header after Drive creates the doc (step 9 of `SKILL.md`). |
| `footer` | One line at the end of the doc. Empty means no footer. |

`spec-rows.json` holds the standard rows of the Technical Specs table
for each data type: the label and a guide for the value. The builder
and the review read it through `scripts/spec_rows.py`. Change the rows
or add a data type there, in a pull request.

Write one CSS rule per element in `build_doc.py`. The Drive converter
drops the font of a grouped selector such as `h1,h2,h3`. The second demo
doc lost its heading font for this reason.

## Change the logo

1. Replace `assets/aven-logo.png`. Use a PNG. Google Docs does not take SVG.
   `assets/aven-logo.svg` is the source file. Make the PNG from it at four
   times the size, with no background.
2. Set `logo_width_px` and `logo_height_px` to the ratio of the new image.
3. Merge to `main`. Google fetches the logo from the `main` URL, so a
   logo on a branch does not show.

## The dataset catalog

The standard description and specs of each dataset are in a Notion
database, the dataset catalog. They are not in this repository, because
the repository is public and the facts change.

- One entry for each dataset. Fields: Dataset, Data type, Status, Owner,
  Partners, Content kind, Last reviewed, Current volume, Volume as of.
- The field Content kind is `open-world` or `scripted`. Open-world
  video can leave out the rows Languages and Dubbing. Scripted or
  cinematic video must have them.
- The field Partners is internal: the partner or partners that the
  data comes from. The skill never writes it in a doc. It uses the
  names only to check that a doc does not have them.
- The body of an entry has these headings: Description, Technical Specs,
  Available Metadata, Samples, Internal notes.
- An entry can have breakdown tables, for example shares of hours by
  setting or by region. Each one is a section with a heading that
  starts with "Breakdown", a table, and one sentence below the table
  that says what the shares cover. The skill copies them into the doc.
- `scripts/catalog_entry.py` converts an entry. It uses Approved entries
  only, warns about an entry that was reviewed more than 90 days ago,
  and never reads "Internal notes".
- The place of the catalog is in the private config file. See
  `config.example.json`. The same file has `drive_folder_id`, the
  shared Drive folder where the skill creates each new doc.
- Review happens in a Google Doc. "Copy reviewed changes to the
  catalog" in `SKILL.md` lists each difference between the doc and the
  catalog, and changes only the lines that the user approves.
- The catalog has no prices and no delivery timing.
- A dataset that is not in the catalog starts from
  `scripts/new_dataset.py`: the standard blocks and rows, with each
  value "To be confirmed". After the skill makes the doc, it adds the
  dataset to the catalog as a Draft entry with `scripts/new_entry.py`,
  and tells the user. A person sets the entry to Approved.

## Change the fields

Edit `references/fields.md` for the blocks of a dataset. Edit
`spec-rows.json` for the rows of the Technical Specs table, or to add
a data type. Do not put dataset numbers in this repository.

## Review

`scripts/review_doc.py` finds what a script can find: totals, shares,
price times volume, repeated labels, partner names, internal references.
`references/review.md` is the checklist for what a reader must find:
contradictions between sections, numbers with no source, details that
identify a partner. Add a check to the script when a review misses an
error that a script can find.

`scripts/fix_format.py` has two uses. It completes the format of a new
doc, because the Drive converter does not set all of it (step 10 of
`SKILL.md`). It also corrects format that was changed by hand. It
reads the `read_doc` result and compares it with `brand.json`. Docs
keeps whole point sizes only, so the sizes in `brand.json` are whole
numbers. A size of 10.5 came back from Docs as 10 and the script
reported each paragraph.

## Tests

    python3 tests/dataset-spec-sheet/run_tests.py

The tests use the example content and invented names. They read no
network and no Drive.
