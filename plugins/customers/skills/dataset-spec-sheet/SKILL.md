---
name: dataset-spec-sheet
description: Create an Aven Labs branded Google Doc that describes one or more datasets for a customer, in a standard layout. Use when someone asks for a dataset spec sheet, dataset specs, dataset description, dataset proposal, dataset one-pager or "specs for a customer" as a Google Doc, or asks to put dataset descriptions into the Aven template. Also use to review or double-check a spec sheet before it goes to a customer: math in tables, contradictions, partner names. Do not use for delivery READMEs, internal audits, or contracts.
---

# Dataset spec sheet

- **Owner:** the skill maintainer. Set the name in the PR.
- **Writes to:** Google Drive. The skill creates one new Google Doc, in
  the shared folder of the config file or, with no folder, in the
  user's Drive. A review corrects the format of the doc that the user
  names. The skill changes no other file, bucket or database.
- **Reads from:** the dataset catalog in Notion.
- **Writes to Notion:** in three places.
  - Step 13 adds one Draft entry to the catalog for each dataset of a
    new doc that is not in the catalog. It tells the user.
  - "Move a dataset to the catalog" adds one Draft entry, after the
    user agrees.
  - "Copy reviewed changes to the catalog" changes only the lines that
    the user approved.

  The skill never sets an entry to Approved and never deletes an entry.

The skill holds the layout, the brand and the list of fields. It holds no
dataset facts. The standard description and specs of a dataset come from
the dataset catalog in Notion. Volumes, prices and delivery timing change,
so they come from the user or from a source the user names, each time.

## When to use

- The user wants a customer-facing document that describes datasets.
- The user has dataset facts in notes, a doc, or a table and wants them
  in the standard layout.

To review a spec sheet that exists, go to "Review" below.

Do not use it for these:

- A README or manifest inside a delivery. Use `stage-delivery`.
- An internal audit or partner review. Those name partners.
- A change to a spec sheet that exists. Edit that doc in place with the
  Google Docs connector.

## What it needs

- The Google Drive connector, to create the doc. Without it, stop and say so.
- The Google Docs connector, to add the page header. Without it, create
  the doc and tell the user that the header is missing.
- The Notion connector, to read the dataset catalog. Without it, tell
  the user. Then all facts come from the user.
- The private config file `~/.config/dataset-spec-sheet/config.json`
  (or the folder in `DATASET_SPEC_SHEET_CONFIG_DIR`). It gives the place
  of the catalog and the shared Drive folder for new docs. Copy `config.example.json` to make it. With no config
  file, search Notion for the database "Dataset Catalog" and ask the
  user to confirm that it is the correct one.
- A shell with `python3`, to run `scripts/build_doc.py`. In a session with
  no shell, write the HTML by hand in the same form (see step 5).
- From the user: the customer name, the datasets, and the source of the facts.

## Steps

1. **Collect the inputs.** Ask only for what is missing:
   - The customer name as it must show in the doc.
   - The datasets to include, and their order.
   - The source of the facts for each dataset.
   - The price of each dataset, for the Price and Max Dollars columns of the
     summary table. Prices come from the user only.
2. **Read the catalog.** For each dataset, find its entry in the dataset
   catalog in Notion. Query the catalog for the dataset name, then read
   the entry with the Notion `fetch` tool and save the result to a file.
   Then run:

       python3 $SK/scripts/catalog_entry.py entry.txt --out dataset.json

   - `dataset.json` has the `dataset` for the content file: the name,
     the data type, the description, Technical Specs and Available
     Metadata. Use it as it is. Do not rewrite the description.
   - Tell the user each `WARNING` line. An old entry needs a review by
     its owner.
   - The script stops on an entry that is not Approved. Tell the user.
     Use `--allow-draft` only when the user says so.
   - `volume` is the volume in the catalog, with its date. Ask the user
     to confirm it before you use it.
   - The catalog has no prices and no delivery timing. Ask the user.
   - Never copy the section "Internal notes" of an entry. The script
     does not read it. That section can name partners.
   - A section of the entry with a heading that starts with "Breakdown"
     is a breakdown table. It is in `dataset.json` as a table block
     with a `note`. Use it as it is. Do not make a breakdown table from
     a sample set. See `references/fields.md`.
   - `content_kind` comes from the field Content kind of the entry:
     `open-world` or `scripted`. An open-world dataset can leave out
     the rows Languages and Dubbing. A scripted or cinematic dataset
     must have them. Do not remove these rows from a scripted dataset.
   - `partners` is the field Partners of the entry: the partner or
     partners that the data comes from. It is internal. Never write a
     partner name in a doc. Write each name on one line of the
     `--forbid` file of `build_doc.py` and `review_doc.py`, so that
     the scripts stop on a partner name.
   - A dataset with no entry in the catalog is a new dataset. Tell the
     user that it is not in the catalog, and that the skill adds it to
     the catalog as a Draft entry after it makes the doc (step 13).
     Then make its starting section:

         python3 $SK/scripts/new_dataset.py --name "Dataset name" --data-type video --out dataset.json

     The section has each standard block and each standard row, and each
     value is "To be confirmed". Fill the values in step 3. Use `other`
     for a data type with no standard rows. Use `--variants` for one
     column for each variant. Use `--content-kind open-world` for sports
     and unscripted real-world video. Keep the dataset file: step 13
     reads it.
3. **Collect the other facts.** Read [references/fields.md](references/fields.md).
   It lists the fields for each data type. For each field that the
   catalog does not give, find the value in the source. Obey these rules:
   - Never write a number or spec that has no source. Never estimate.
   - If a value is not known, write "To be confirmed" or remove the row.
     Write these exact words. The doc shows each "To be confirmed" with
     a yellow highlight, so that a person finds it before the doc goes
     to the customer. `fix_format.py` adds the highlight, and removes
     it when a value replaces the words.
     Tell the user which fields are open.
   - Do not write how we got a number. Do not write "measured",
     "reported", "on the files we hold", "on the sample reviewed", or
     the size of a sample. The doc states the dataset. It does not
     describe our checks. Tell the user, not the doc, which numbers are
     measured and which come from a partner.
   - Give a range and a share when a value changes across the dataset.
   - Never name a partner or a source company. Write "Partner 1",
     "Partner 2". Describe the source by type and region.
   - Do not include internal bucket paths, internal links or audit notes.
4. **Write the content file.** Follow
   [references/content-format.md](references/content-format.md). Start from
   [references/example-content.json](references/example-content.json).
   Use the block titles from `fields.md`. Do not invent new section names
   when a standard one fits. Set the `data_type` of each dataset and
   write the standard Technical Specs rows of that type from
   `spec-rows.json`.
5. **Build the HTML.** `SK` is this skill's base directory.

       python3 $SK/scripts/build_doc.py content.json --out sheet.html --forbid partners.txt

   - `--forbid` takes a file with one partner name per line. The script
     stops if a name is in the content. Get the names from the user or
     from the partner list the user points to. Do not store that file in
     the skill folder or in Drive.
   - The script also stops on an empty value or a placeholder.
   - The script also writes `sheet.html.header.json` for step 9.
   - If the script says the logo is not reachable, tell the user. The
     header has no logo until the logo file is on the `main` branch.
   - With no shell: write the same HTML by hand. Copy the `<style>` block
     and the element pattern from the example in `content-format.md`.
6. **Review the content.** Do the two parts of
   [references/review.md](references/review.md) on the content file.
   Correct what is wrong. Ask the user when two values disagree.
7. **Show the user the content before you create the doc.** List the
   datasets, the review findings, the open fields, and each number with
   its source. Create the
   doc only after the user agrees. The doc goes to a customer.
8. **Create the doc.** Call the Drive `create_file` tool with
   `contentMimeType: "text/html"` and the HTML as `textContent`. Set
   `parentId` to `drive_folder_id` of the config file, so that each doc
   goes to the same shared folder. With no `drive_folder_id`, ask the
   user for the folder one time. If the user gives none, create the doc
   in the user's Drive and say where it is. If Drive refuses the folder,
   create the doc in the user's Drive and tell the user to move it. Title:
   `[<Customer>] Aven Labs Dataset Specs - <Month YYYY>`. This is
   the standard title. Use the customer and the date of the content
   file, for example `[Customer A] Aven Labs Dataset Specs -
   December 2026`.
9. **Add the page header.** The header has the company name, the date in
   capitals and "CONFIDENTIAL" at the left, for example
   `AVEN LABS | DECEMBER 2026 | CONFIDENTIAL`. The logo is at the
   right. The HTML cannot make a page header. Use the Docs `update_doc`
   tool on the new doc, in two calls:
   - Call 1: `[{"createHeader": {"type": "DEFAULT"}}]`. The reply gives
     a `headerId`.
   - Call 2: the requests in `sheet.html.header.json`, which the script
     wrote in step 5. Replace each `HEADER_ID` with the `headerId`.
     Send the requests as one call, in the order of the file.

   The positions in the file are correct only for a header that is new
   and empty. Do not use the file on a doc that has a header.
10. **Complete the format.** Drive does not convert all of the format.
   This step is not optional. Read the doc with `read_doc`, save the
   result, and run:

       python3 $SK/scripts/fix_format.py doc.json --out fixes.json

   Send the `requests` of `fixes.json` with `update_doc` and
   `writeControl.requiredRevisionId` set to the `revisionId` in the
   file. Then read the doc again and run the script again. Repeat
   until the script writes 0 requests. A new doc needs about 50
   requests. The requests set these:
   - The page margins, the table widths and the column widths.
   - The weight of the dataset headings and of the labels.
   - The lines between the columns of a header row, and the line below
     the last row of a table.
   - The space around block headings, and the color of links.
   - The setting that keeps a table row on one page.
11. **Check the doc.** Read it back. Check that every dataset, table and
   number in the content file is in the doc, and that the header
   has the text and the logo on each page.
12. **Give the user the link.** List the fields marked "To be confirmed".
    Say that each one has a yellow highlight in the doc, and that the
    doc is ready for the customer only when no highlight remains.
   Do not share the doc with anyone. The user shares it.

13. **Add each new dataset to the catalog.** Do this step for each
    dataset that had no entry in step 2. Do it after the doc is made.
    1. Query the catalog for the name again. If an entry with the name
       exists now, do not make a second one. Tell the user.
    2. Run, on the dataset as it is in the content file:

           python3 $SK/scripts/new_entry.py dataset.json --out entry.json --source "where the facts come from"

       Add `--volume` and `--volume-as-of` when the user confirmed a
       volume. Do not put the customer name in `--source`.
    3. Create the entry with the Notion `create-pages` tool. The parent
       is `catalog_data_source` of the config file. Give the
       `properties` and the `content` of `entry.json` as they are.
    4. Read the new entry with `fetch`, save the result, and run:

           python3 $SK/scripts/catalog_entry.py entry.txt --out check.json --allow-draft

       Correct the entry until the script gives no ERROR.
    5. Tell the user: the link of each new entry, that its status is
       Draft, that the field Partners is empty, and that the skill uses
       the entry for other docs only after the owner sets it to
       Approved. Say that changes made in the doc go to the entry with
       "Copy reviewed changes to the catalog".

    The script does not copy a price, a delivery time, a customer name
    or a sample link. Do not add them to the entry by hand.

## Review

Use this section when the user asks to review, check or double-check a
spec sheet. The doc can come from this skill or from a person.

1. Read the doc with the Drive `read_file_content` tool. Save the text
   to a file.
2. Do the two parts of [references/review.md](references/review.md).
3. Correct the format. See "Format" in `review.md`. This step changes
   fonts, colors, table fills, borders, heading spacing, page margins
   and table widths in the doc. It never changes text.
   - For a doc that this skill made, correct the format. Skip it when
     the user asks for a review with no changes.
   - For a doc that a person made, ask the user first. The step
     changes each heading and each table in the doc.
4. Report the findings in the order that `review.md` gives, and say what
   format you corrected. Do not change text or numbers in the doc.
   Change them only when the user says which findings to correct.

## Add a dataset to a doc that exists

Use this section when the user asks to add a dataset to a spec doc that
exists, for example to review a new dataset in the same Google Doc.

1. Get the dataset: `catalog_entry.py` for a dataset in the catalog
   (step 2), or `new_dataset.py` for a new one.
2. Read the doc with the Docs `read_doc` tool. Save the result to a file.
3. Run:

       python3 $SK/scripts/add_dataset.py doc.json dataset.json --out requests.json

   The script stops when the doc has a dataset with the same name.
4. Send the `requests` of `requests.json` in one `update_doc` call. Set
   `writeControl.requiredRevisionId` to the `revisionId` in the file.
   Add one dataset in one call. Read the doc again before the next one.
5. Complete the format: do step 10 until `fix_format.py` writes 0
   requests.
6. Read the doc back. Check that the new section has each block.
7. The script adds a row to the summary table for each new dataset.
   The price and the delivery time in the row are "To be confirmed".
   Ask the user for them.

The script adds text and tables at the end of the doc. It changes no
text that exists.

## Update a dataset section in a doc

Use this section when the facts of a dataset changed and the doc that
exists must show them, for example after a catalog entry was edited.

1. Get the dataset: `catalog_entry.py` for a dataset in the catalog, or
   a dataset file with the new values.
2. Read the doc with the Docs `read_doc` tool. Save the result to a file.
3. Run:

       python3 $SK/scripts/update_dataset.py doc.json dataset.json --out requests.json

   The script prints each change. Show the changes to the user before
   you send them.
4. Send the `requests` of `requests.json` in one `update_doc` call, in
   the order of the file. Set `writeControl.requiredRevisionId` to the
   `revisionId` in the file.
5. Read the doc again and run the script again. It must write 0
   requests. Then do step 10 until `fix_format.py` writes 0 requests.
6. Tell the user each `NOT CHANGED` line. The script does not change a
   heading, a row that is only in the doc, or a block that the doc
   does not have.

## Move a dataset to the catalog

Use this section for a dataset section in a Google Doc that has no
entry in the catalog, when the user asks to add it. Step 13 does this
for a new doc. This section is for a doc that was made before, or for a
section that a person wrote by hand.

1. Read the doc with the Drive `read_file_content` tool. Find the
   section of the dataset.
2. Read one Approved entry of the catalog with the Notion `fetch` tool.
   A new entry has the same fields and the same five headings:
   Description, Technical Specs, Available Metadata, Samples, Internal
   notes.
3. Show the user the entry that you will create: the name, the data
   type, the description, the Technical Specs rows and the metadata
   list. Create it only after the user agrees.
4. Create the entry in the catalog with the Notion connector.
   - Set Status to Draft. Only the owner sets an entry to Approved.
   - Do not copy prices, delivery timing or the customer name.
   - Leave "Internal notes" for the user. Do not write a partner name
     there unless the user gives it for that purpose.
   - Leave the field Partners empty unless the user gives the partner.
     Tell the user to fill it.
5. Read the new entry with `fetch`, save the result, and run:

       python3 $SK/scripts/catalog_entry.py entry.txt --out dataset.json --allow-draft

   Correct the entry until the script gives no ERROR. Tell the user
   each WARNING.
6. Give the user the link of the entry. Say that it is a Draft, and
   that the skill uses it after the owner sets it to Approved.

Do not change or delete an entry that exists in this procedure. To
change an entry, use "Copy reviewed changes to the catalog".

## Copy reviewed changes to the catalog

Use this section when the user reviewed dataset sections in a Google
Doc and asks to copy the changes to the catalog. A doc can have a
mistake, or a value that is true for one customer only. Thus this
procedure has two parts. The first part changes nothing. The second
part changes only the lines that the user approved.

Compare:

1. Read the doc with the Drive `read_file_content` tool. Save the
   result to a file.
2. Read each catalog entry that has a section in the doc with the
   Notion `fetch` tool. Save each result to a file.
3. Run:

       python3 $SK/scripts/sync_catalog.py compare doc.md entry1.txt entry2.txt --out plan.json

   When a section and its entry have different names, add
   `--match "Name in the doc=Name of the entry"`.
4. Show the user the full list that the script prints, with the
   numbers. Do not shorten it and do not leave out a group.
   - UPDATE: plain differences.
   - DECIDE: a volume, a number, a text that became much shorter, a
     row or an item that is not in the doc. These can be a mistake, or
     true for one customer only.
   - SKIP: lines that the script never writes to the catalog.
5. Ask the user which lines to apply. Stop here until the user answers.
   Do not apply a DECIDE line unless the user names its number or says
   "all". An answer such as "looks good" approves the group UPDATE only.

Apply:

6. Run, with the numbers that the user approved:

       python3 $SK/scripts/sync_catalog.py apply plan.json --approve update 7 9 --skip 3 --out edits.json

   When the user approved a volume, ask for the date of the volume and
   add `--volume-as-of YYYY-MM-DD`.
7. For each entry in `edits.json`, call the Notion `update-page` tool
   two times: `update_content` with the `content_updates`, and
   `update_properties` with the `properties`. Send them as the file
   gives them.
8. If Notion gives a warning that a text was not found, the entry
   changed after step 2. Do steps 2 and 3 again, show the new list, and
   apply only the lines that the user approved before.
9. Do steps 1 to 3 again. Each line that you applied must be gone from
   the list. Tell the user each line that you applied, with the link
   of each entry, and each line that is not applied.

Rules:

- Do not write a line of the group SKIP to the catalog by hand. If the
  user asks for one, tell the user to edit the entry in Notion.
- Do not change the status of an entry. A Draft entry stays a Draft.
- Do not change the section "Internal notes".
- The script sets the date Last reviewed of each entry that it changes.
- A dataset of the doc that has no entry is new. Use "Move a dataset to
  the catalog" for it.
- Notion keeps the page history of each entry. Tell the user that a
  change can be restored there.

## Files

- `scripts/build_doc.py`: builds the HTML from the content file and the
  brand file. It validates the content first. Standard library only.
- `scripts/review_doc.py`: checks table math, repeated labels, partner
  names and internal references, in a content file or in the text of a doc.
- `scripts/fix_format.py`: compares the format of a doc with
  `brand.json` and writes the Docs requests that correct it. It
  completes the format of a new doc (step 10).
- `scripts/catalog_entry.py`: converts an entry of the dataset catalog
  in Notion to a dataset for the content file.
- `scripts/new_dataset.py`: writes the starting section of a dataset
  that is not in the catalog.
- `scripts/new_entry.py`: writes a new Draft entry of the catalog from
  a dataset of the content file.
- `scripts/add_dataset.py`: writes the Docs requests that add a dataset
  section at the end of a doc that exists.
- `scripts/update_dataset.py`: writes the Docs requests that update a
  dataset section of a doc from a dataset file.
- `scripts/sync_catalog.py`: lists the differences between a doc and
  the catalog, and writes the catalog edits for the lines that the user
  approved.
- `config.example.json`: the form of the private config file.
- `scripts/spec_rows.py`: reads `spec-rows.json` for the builder and
  the review.
- `spec-rows.json`: the standard rows of the Technical Specs table for
  each data type.
- `references/review.md`: the review procedure and the checklist for
  contradictions.
- `brand.json`: company name, logo URL, font and colors. Change the look
  here, not in the script.
- `assets/aven-logo.png`: the logo. `brand.json` points to its public URL
  on the `main` branch. `assets/aven-logo.svg` is its source file.
- `references/fields.md`: the fields to give for each data type.
- `references/content-format.md`: the format of the content file.
- `references/example-content.json`: a full example with invented values.

## Landmines

- Google fetches the logo from a public URL. A logo that is only on a
  branch or only on a local disk does not show. The first test doc had no
  logo for this reason.
- Drive makes a new doc on each `create_file` call. To change a doc that
  exists, edit it with the Google Docs connector. Do not create a second one.
