# Fields

This file lists what a customer must know to write an order form. It
lists fields, not values. Find each value in the source the user gives.

Use the block titles below as written. Use the block type in parentheses
(see `content-format.md`). Leave out a block that does not apply, but
keep Technical Specs and Available Metadata in every dataset.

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
   variants with one column per variant). Fields are in the sections below.
4. **Breakdown** (`table`, optional). Share of hours by genre, language,
   task or environment. Title it "Breakdown of <dimension> across hours".
5. **Available Metadata** (`list`). Every dataset has this block. The
   script stops when it is missing. List the fields delivered with each
   file. Put optional services under an "On request:" item. When the
   fields are not known, write one item: "To be confirmed".
6. **Availability and Delivery Timing** (`text`). Where we deliver, the
   lead time, and if samples are available.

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
- In this table, write "~" before a number that is not exact. Do not
  write "About". Example: "~1,100 camera-hours". The other tables and
  the text use "About".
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

## Technical Specs: video

- Format: container, codec, resolution. Example: 1080p HEVC (H.265) MP4.
- Original files or transcodes, and what is available on request.
- Aspect ratio and orientation.
- Frame rate: the rate, and constant or variable.
- Interlacing: yes or no. If yes, the share, and if deinterlaced files
  are available.
- Bit depth and color: 8-bit or 10-bit, SDR or HDR.
- Audio: present or not, codec, sample rate, channels, languages.
- Dubbing: yes or no.
- Burned-in subtitles and graphics: yes or no, and what kind.
- File length: typical, minimum, maximum.

## Technical Specs: multi-camera video

Give the video fields, and add:

- Cameras per scene or match.
- Camera positions: static, or pan, tilt and zoom.
- Synchronization: how the feeds are aligned, and to what accuracy.
- Program feed: included or not, with or without graphics.
- Unique hours and total camera-hours, as two numbers.

## Technical Specs: robot and manipulation data

Use one column per device or robot.

- Robot or capture device, by type. No vendor names unless the user says so.
- Cameras per episode, with positions.
- Resolution and frame rate, per camera.
- Typical episode length.
- State: joint positions, gripper state, with rate and units.
- Action: what is logged, the rate, and the delay between action and state.
- Pose: end-effector or gripper pose, 6-DoF, with rate.
- Timestamps: absolute or relative, and per frame or per sample.
- Calibration: camera intrinsics and extrinsics, measured or design values.
- Robot model (URDF): included or not.
- Synchronization between cameras: method and accuracy.
- Tasks: example tasks, and outcome labels if they exist.

## Other data types

For a data type that is not above, keep the "Every dataset" blocks. For
Technical Specs, list what a customer needs to load and check the files:
format, size or resolution, rate and units.
