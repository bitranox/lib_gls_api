# Command line

`lib-gls-api [--profile NAME] [--traceback] COMMAND`. Each command has `--help`. `--profile` reads
another set of configuration files: see [configuration.md](configuration.md#where-the-files-go).

| Command                                              | Does                                                     |
|------------------------------------------------------|----------------------------------------------------------|
| `health`                                             | checks that GLS is reached and the login works           |
| `ship REQUEST --out DIR`                             | creates a shipment and saves its labels                  |
| `validate REQUEST`                                   | asks GLS what is wrong with a shipment                   |
| `cancel TRACK_ID...`                                 | cancels parcels; all of a shipment with all its TrackIDs |
| `reprint --track-id ID --out DIR`                    | makes and saves a new label                              |
| `update-weight --track-id ID --weight KG`            | sets a parcel's weight                                   |
| `allowed-services --from CC:ZIP --to CC:ZIP`         | products and services of a route                         |
| `track --track-id ID` or `track --from DAY --to DAY` | status                                                   |
| `pod --track-id ID --out FILE`                       | saves the proof of delivery                              |
| `parcelshops get/country/address/near`               | finds parcel shops                                       |
| `end-of-day DAY --yes`                               | closes the day, for every shipper of the login           |
| `pickup --date DAY --parcels N`                      | orders a pickup                                          |
| `info`                                               | prints the package metadata                              |

`health` proves the login, not that your contact ID may ship.

## Request file

`ship` and `validate` read JSON from a file, or from stdin with `-`:

```json
{
  "shipment": {
    "consignee": {"address": {"name1": "Erika Example", "street": "Sample Street 1", "zip_code": "1010", "city": "Vienna", "country_code": "AT"}},
    "parcels": [{"weight": "2.5"}],
    "references": ["ORDER-1"]
  }
}
```

Optional beside `shipment`: `printing`, `custom_content`, `return_options`. A service and `printing`
say with a `kind` field which one they are; [shipments.md](shipments.md#fixed-values) lists the
kinds and their fields.

`validate` sends only the shipment. It does not check `printing`, and it accepts a shipment without a
reference, which `ship` refuses.

## For scripts

Exit codes: `0` done or yes, `1` the call worked and the answer is no, `2` an error;
a defect in the program ends with `2` or a higher code, never with `1`. The answer is no
when:

- `validate`: GLS calls the shipment not valid, or lists an issue;
- `cancel`: a parcel is neither cancelled nor about to be;
- `update-weight`: GLS holds another weight than the one given. It ignores a change below 0.2 kg;
- `track` and `pod`: no parcel was found; for `pod` also when it is not delivered yet or has no proof;
- `parcelshops get`: there is no such shop;
- `allowed-services` and the other `parcelshops` commands: the list is empty. When GLS answers with an
  error instead of an empty list, they end with `2`.

When `track` or `pod` finds nothing, stderr says why that can be: it does not prove that there is no
such parcel.

Ctrl-C ends with `130` and the line `Aborted (SIGINT).` on stderr, without JSON. During a command
that changes something, the lines before it say what may have happened and name your references.

With `--json` one ASCII JSON object is printed:

```json
{"ok": false, "command": "ship", "data": null, "skipped": [], "error": {"type": "OutcomeUnknownError", "message": "...", "outcome": "unknown", "references": ["ORDER-1"]}}
```

`error` can also hold `operation`, `status`, `code`, `field` and `track_ids` (the parcels `end-of-day`
could not close). Read `error.outcome` before
repeating a command that changes something: see [errors.md](errors.md). A usage error (`type` is
`UsageError`) has no `outcome`: nothing was sent. A command that changes nothing has no `outcome`
once its request may have left; it can always be repeated.

`cancel` with several parcels has one outcome for all: `unknown` if one is unknown, else `completed`
if one was cancelled or its answer could not be read, else `refused` if GLS refused one, else
`not_sent`. `data.parcels` and `data.failed` name each parcel, and `error.message` counts them.

Label bytes are never in the output; `data.files` names the saved files. When a file cannot be
saved, such as on a full disk, `ship` and `reprint` keep the others and end with `2` and the outcome
`completed`. A reprint cancels the label in use, so do what the message says: when some files were
saved, look at them first, and reprint only a parcel that has no label.

When something is missing from GLS's answer, `ship` and `reprint` still end with `0`, because the
parcels exist, and warn on stderr:

- `ship`: GLS named fewer parcels than you asked for.
- Both: a label file was due, and none came or one cannot be read. From `ship` none is due for a
  pickup shipment, for `default_printers` and `named_printers`, and with `print_data` false.
- Both, with `--overwrite`: files of an earlier run are still in the folder. Do not print them with
  the new ones.

They do not notice a smaller number of files, because one file may hold several labels.
`data.unreadable_documents` and `data.unreadable_parcels` count what could not be read.
