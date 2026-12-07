# layouts

One file per customer that has agreed a path layout different from the standard: `<customer>.json`. None ships today;
every customer uses the standard layout unless a file here (or in `~/.config/stage-delivery/layouts/`) says otherwise.

```json
{
  "path_regex": "^(?P<customer>acme)/(?P<dataset>[a-z0-9][a-z0-9_-]*)/(?P<date>\\d{2}-\\d{2}-\\d{4})/$",
  "path_help": "acme/<dataset>/<MM-DD-YYYY>/",
  "date_format": "%m-%d-%Y",
  "required_files": ["README.md"],
  "manifest": null,
  "notes": "Who asked for this layout and when."
}
```

Keys: `path_regex` (named groups `customer`, `dataset`, `date`, optionally `kind` and `seq`), `path_help`,
`date_format`, `required_files`, `manifest` (file name, or `null` when objects are not reconciled against one),
`path_column`, `size_column`, `alternatives` (list of further `path_regex` / `path_help` / `date_format` sets), `notes`.
`README.md` is required at the delivery root whatever `required_files` says.
