# Content file format

The content file is JSON. `scripts/build_doc.py` turns it into HTML.
[example-content.json](example-content.json) is a full example.

## Top level

| Key | Required | What |
|---|---|---|
| `customer` | yes | Customer name as shown in the doc. |
| `date` | yes | Month and year, for example "December 2026". |
| `title` | no | Document title. Default: "Aven Labs Dataset Specs". |
| `summary` | no | One table before the datasets: `columns` and `rows`. |
| `datasets` | yes | List of datasets, in document order. |

## Dataset

| Key | Required | What |
|---|---|---|
| `name` | yes | Heading. The script adds the number when there are two or more. |
| `data_type` | yes | `video`, `multicam-video`, `handheld-gripper`, `egocentric-video`, `edit-package` or `other`. It selects the standard rows of the Technical Specs table. See `fields.md`. |
| `content_kind` | no | `open-world` or `scripted`. Open-world video (sports, unscripted real-world recordings) can leave out the rows Languages and Dubbing. Scripted or cinematic video, and a dataset with no `content_kind`, must have each standard row. |
| `description` | yes | One string, or a list of strings for more paragraphs. |
| `blocks` | no | List of blocks, in order. |

## Blocks

Every block can have a `title` (a heading), an `intro` (text before) and
a `note` (text after).

| `type` | Keys | Result |
|---|---|---|
| `table` | `columns`, `rows` | Table with a header row. Each row has one cell per column. A row with two cells is a label and one value that spans the other columns. |
| `facts` | `rows` | Two-column table of `[label, value]` rows. The label column has a faint fill. A `table` with the title "Technical Specs" gets the same label column, so the two kinds look the same. |
| `list` | `items` | Bullet list. An item is a string, or `{"text": ..., "items": [...]}` for a nested list. |
| `text` | `paragraphs` | One or more paragraphs. |

## Text rules

- Write a link as `[label](https://...)`. A bare URL also becomes a link.
- Write bold as `**text**`.
- Do not use angle brackets. The script treats `<...>` as a placeholder.
- Every value must have text. For an unknown value write "To be
  confirmed", or remove the row.

## Checks the script makes

The script writes nothing and exits with code 1 when it finds:

- A missing `customer`, `date` or `datasets`.
- An empty string anywhere in the content.
- Placeholder text: TBD, TODO, XXX, "lorem ipsum", `<...>`, `??`.
- A row with the wrong number of cells.
- A table cell with a word such as "About" before a number. Write "~".
- A "Technical Specs" block with no "Samples" row.
- A dataset with no "Available Metadata" block.
- A dataset whose last block is not "Availability and Delivery Timing".
- A dataset with no `data_type`, or with no "Technical Specs" block.
- A "Technical Specs" block that does not have the standard rows of its
  data type, in the standard order, with the standard labels.
- A name from the `--forbid` file.

## HTML form, for a session with no shell

Run the script on the example to see the exact HTML. The form is:

    <html><head><style>...brand rules...</style></head><body>
    <h1>Title</h1>
    <p class="m">Prepared for Customer, Month Year</p>
    <h2>1. Dataset name</h2>
    <p>Description</p>
    <h3>Block title</h3>
    <table><tr><th>Column</th></tr><tr><td>Cell</td></tr></table>
    <table><tr><td class="k">Label</td><td>Value</td></tr></table>
    <ul><li>Item</li></ul>
    </body></html>

Take the style rules from `brand.json`. The logo is not in the HTML. It
goes in the page header (step 9 of `SKILL.md`).
