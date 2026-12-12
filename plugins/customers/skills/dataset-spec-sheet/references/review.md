# Review

Review a spec sheet before the user sends it to a customer. The review
has two parts. Do the two parts each time.

## Part 1: the script

For a content file:

    python3 $SK/scripts/review_doc.py content.json --forbid partners.txt --customer "Customer A"

For a Google Doc that exists: read it with the Drive `read_file_content`
tool, save the text to a file, then:

    python3 $SK/scripts/review_doc.py --markdown doc.md --forbid partners.txt --customer "Customer A" --title "<title of the doc>"

Always give `--title` for a Google Doc. The Drive tools return the title.

The script checks these:

- A Total row against the sum of the rows above it.
- A Total column against the sum of the columns that make it.
- Shares in a column that must add to 100%.
- Unit price times volume against the total price in the same row.
- Summary rows against the dataset headings.
- The rows of each Technical Specs table against the standard rows of
  the data type in `spec-rows.json`: a missing row, another label, the
  wrong order, and rows that are not in the standard. For a Google Doc,
  the script finds the data type from the row labels.
- The doc title against the standard:
  `[<Customer>] Aven Labs Dataset Specs - <Month YYYY>`, with the
  same customer and date as the "Prepared for" line.
- A word such as "About" before a number in a table. Tables use "~".
- A row label or a heading that is used two times.
- Partner names from the `--forbid` file.
- Bucket paths, email addresses, internal links, local paths, and words
  from internal reviews.
- Headings for a delivery schema ("Delivery File Structure", "Schema",
  "Manifest"). A spec sheet does not show the layout of a delivery.
- Claims about how a number was obtained ("measured on the files we
  hold", "a reported figure").
- The number of open values ("To be confirmed").
- The customer name against `--customer`. Ask the user for the customer
  when it is not clear. Do not take it from the doc.
- The names of other customers from `--other-customers`, a file with
  one name per line. A spec sheet is often a copy of an older one.
- The date: a full month and a year, and the current month.

`ERROR` is wrong math or a partner name. Correct it. `REVIEW` needs a
decision: find the cause, then correct it or tell the user why it is
correct. Do not hide a `REVIEW` line from the user.

Without the `--forbid` file, the script does not check partner names.
Tell the user that this check did not run.

## Part 2: the read

The script does not read the sentences. Read the full document and make
this list of every number and spec, with the place where it is. Then
check each item below.

**The same fact in two places**

- Volume: the summary table, the dataset description, and the Available
  Hours table give the same number and the same unit.
- Cameras, resolution, frame rate, codec: the description and the
  Technical Specs agree.
- Delivery time: the summary table and the Availability and Delivery
  Timing block agree.
- Counts in the text ("four devices", "two broadcasters") agree with the
  rows and columns of the tables.
- Units: hours, camera-hours and unique hours are not mixed. A price per
  camera-minute goes with a volume in camera time.

**Customer and date**

- The customer name is correct and has one spelling in the title line,
  the text, and the file name of the doc.
- No other customer is named. Look for text that was written for a
  different customer: their requirements, their format, their deal.
- The date is the month in which the doc goes to the customer.
- A date in the text is not in the past. Example: "expected by early
  December" in a doc that goes out in January.

**A statement that cannot be true with another statement**

- "All files are 1080p" and a row that lists 4K files.
- "No audio" and an audio language.
- "Available immediately" and "To be confirmed" for the same data.
- A range where the low value is larger than the high value.

**Source of each number**

- Each number has a source that the user gave. Mark each number that
  has none.
- The doc does not say how we got a number: no "measured", "reported",
  "on the files we hold", "on the sample reviewed". Tell the user about
  a number that comes from a small sample. Do not write it in the doc.

**What a customer must not see**

- A partner name, or a detail that identifies the partner: a league
  name, a show title, a company product name, a city with one such source.
- Internal words: audit results, blockers, questions to a partner, cost
  to us, margin, other customers.
- A link that a customer cannot open.

**Layout**

- Each dataset has the standard blocks from `fields.md`, with the
  standard titles.
- Each Technical Specs block has a Samples row.
- No heading is used two times for different content.

## Format

People edit a spec sheet by hand, and the format moves away from the
standard. Correct it. This part needs the Google Docs connector.

1. Read the doc with the Docs `read_doc` tool. Save the result to a file.
2. Run:

       python3 $SK/scripts/fix_format.py doc.json --out fixes.json

   The script prints each difference from `brand.json`:
   - Fonts, sizes, weights and text colors, and the color of links.
   - Table header fills and label column fills.
   - The lines of a table: between rows, between the columns of the
     header row, and below the last row. No side borders.
   - The space around block headings.
   - The left, right and bottom page margins.
   - The width of each table. For a table with columns of equal
     width, also the width of the label column and of the summary
     columns.
   - The setting that keeps a table row on one page.
3. If there are requests, send the `requests` of `fixes.json` with
   `update_doc`. Set `writeControl.requiredRevisionId` to the
   `revisionId` in the file. If the doc changed after the read, Docs
   rejects the call. Then read the doc again and run the script again.
4. Run the script again on a new read. Stop when it writes 0 requests.
   The script writes 100 requests at most in one file.

The script does not correct these. Tell the user:

- A page header that is missing, has no confidential text, or has a
  date that is not the date of the doc.
- The columns of a table that a person adjusted, and the logo.
- Column names that are not in capitals. The script does not change
  text.
- A table that a person made with no header row. The script cannot
  know which row is the header.

For a doc that this skill did not make, ask the user before you
correct the format. The script changes each heading and each table in
it.

## A second reader

When a subagent is available, give Part 2 to a subagent. Give it the
document text and this file. Do not give it your own findings. A fresh
reader finds what the writer reads past.

## Report

Give the user one list, most serious first:

1. Wrong math and contradictions, each with the two places that disagree.
2. Names and internal details to remove.
3. Numbers with no source.
4. Open values.

Say which checks did not run. Do not change a number yourself. Ask the
user which value is correct.
