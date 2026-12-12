# Fields

This file lists what a customer must know to write an order form. It
lists fields, not values. Find each value in the source the user gives.

Use the block titles below as written. Use the block type in parentheses
(see `content-format.md`). Leave out a block that does not apply, but
keep Technical Specs, Available Metadata, and Availability and
Delivery Timing in every dataset.

## Every dataset

1. **Description** (the dataset `description`). Two to four sentences:
   - What the data is and how it was captured.
   - The type of source and the region. No partner names.
   - What work the data suits.
2. **Available Hours** (`table`). One row per source, sport, device or tier.
   - Volume now, with the unit: hours, camera-hours, episodes, files.
   - Growth rate, if the dataset grows.
   - No note about how the numbers were measured. See "Claims to leave
     out".
3. **Technical Specs** (`facts` for one variant, `table` for many
   variants with one column per variant). Every dataset has this block.
   The rows are fixed for each data type. See "Technical Specs:
   standard rows".
4. **Breakdown** (`table`, optional). Share of hours by genre, language,
   task, environment or region. One table for each dimension. Start the
   title with "Breakdown", for example "Breakdown by Setting".
   - Calculate the shares from all the data that the customer can
     license. Do not calculate them from a sample set that a person
     selected: its mix is the selection of that person, not the mix of
     the data.
   - If the shares cover only a part of the data, do not show the
     table, or say which part in the note.
   - Give a `note`: one sentence below the table that says what the
     shares cover and their unit. The catalog script gives a warning
     for a breakdown table with no note.
   - The catalog keeps each breakdown table in a section with the same
     heading, between Technical Specs and Available Metadata.
   A dataset from many sources can also have a table "Technical Specs
   by Source": one row for each source, with the camera, the
   resolution, the format and the audio of that source. Name the
   sources "Source 1", "Source 2". Do not write a partner name. The
   catalog keeps this table in a section with the same heading.
5. **Available Metadata** (`list`). Every dataset has this block. The
   script stops when it is missing. List the fields delivered with each
   file. Put optional services under an "On request:" item. When the
   fields are not known, write one item: "To be confirmed".
6. **Availability and Delivery Timing** (`text`). Every dataset has
   this block, and it is the last block. The script stops when it is
   not. Write where we deliver and the lead time. When the timing is
   not known, write "The delivery time is to be confirmed."

## Delivery schema to leave out

A spec sheet holds descriptions and technical specs. It does not show
how a delivery is laid out. Leave these out:

- A file or folder structure, and paths of files in a delivery.
- A manifest layout, column lists and JSON keys.

The delivery schema goes in the README of the delivery (see
`stage-delivery`).

## Claims to leave out

A spec sheet states what the dataset is. It does not say how we know.
Leave these out of every description, note and cell:

- "measured", "reported", "verified", "audited", "confirmed by us".
- "on the files we hold today", "on the sample reviewed to date".
- The size of the sample that we checked.
- What a partner told us, and what is in progress with a partner.

When a value is not sure, write "To be confirmed". Do not explain why.

## Summary table

Use a `summary` when the doc has more than one dataset. Columns:
Dataset, Available volume, Price, Max Dollars, Delivery timeline.

- Price is the unit price with its unit. Example: "$95 / camera-hour".
- Max Dollars is the total for the full volume. Example: "~$104,500".
- Write "~" before a number that is not exact. Do not write "About".
  Example: "~1,100 camera-hours". This rule is for each table in the
  doc, not only this one. The builder stops when a table cell has a word
  such as "About" before a number. Sentences in the text use "about".
- The price comes from the user. Never calculate a price from other
  documents. Write "To be confirmed" when the user gives no price.
- Leave the two columns out only when the user says the doc has no prices.
- Prices go in the summary table only. Do not repeat them in a dataset.

## Samples row

Every Technical Specs block ends with a "Samples" row. The script stops
when the row is missing.

- If the user gives a link to samples, write it as a link.
- If not, write "Available upon request". This is the default.
- In a table with one column per variant, write the row with two cells:
  `["Samples", "Available upon request"]`. The value spans the columns.

## Technical Specs: standard rows

Each data type has a fixed list of rows. The list is in
[`spec-rows.json`](../spec-rows.json), with a short guide for each
value. Set `data_type` on the dataset. The script stops when a standard
row is missing, has another label, or is out of order.

One exception: a dataset with `content_kind` set to `open-world` can
leave out the rows Languages and Dubbing. Open-world video is sports
and unscripted real-world recordings, where there is frequently no
speech track to describe. Scripted or cinematic video must have these
rows: set `content_kind` to `scripted`, or do not set it. The rows that
open-world video can leave out are in `open_world_optional` in
`spec-rows.json`.

| `data_type` | Use for | Block type |
|---|---|---|
| `video` | One video stream per file | `facts` |
| `multicam-video` | Synchronized feeds of one scene | `facts` |
| `handheld-gripper` | Handheld gripper (UMI-style) recordings | `table`, one column per device |
| `egocentric-video` | First-person video from a head, chest or glasses camera | `facts`, or `table` with one column per device |
| `edit-package` | Video edit packages: camera footage, timelines and finished cuts | `facts` |
| `other` | A data type with no standard rows yet | `facts` or `table` |

Rules:

- Write every standard row, with the label as it is in the file.
- A value that is not known is "To be confirmed". A row that does not
  apply is "Not applicable". Do not remove the row.
- Volume is not a spec. Hours and camera-hours go in Available Hours.
- A row that is not in the standard goes after the standard rows and
  before "Samples". Add one only for a fact that a customer needs and
  that no standard row holds. The review lists these rows.
- No vendor names for a device or a robot unless the user says so.
- To change the standard rows or add a data type, change
  `spec-rows.json` in a pull request.

## Other data types

For a data type with no standard rows, set `data_type` to `other` and
keep the "Every dataset" blocks. For Technical Specs, list what a
customer needs to load and check the files: format, size or resolution,
rate and units. Tell the user that the type has no standard rows.
