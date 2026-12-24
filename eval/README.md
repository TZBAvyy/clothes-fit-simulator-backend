# Evaluation

`make evaluate` writes `docs/evaluation.md` and the CSV files in `docs/evaluation/`.

| File | Runs in | Measures |
|---|---|---|
| `extraction.py` | API image (Python 3.12) | Extracted values against the labels in `listings/` |
| `geometry.py` | Worker image (Python 3.9) | Pattern error, mannequin error, and the tight-to-loose sweep |
| `report.py` | API image | Turns the CSV files into `docs/evaluation.md` |

## Adding a listing

Make a folder `listings/<name>/` with:

- `page.html`, the saved page, **or** `image.png` / `image.jpg`, a screenshot of the size chart
- `expected.json`, what a careful person reads from it:

```json
{
  "source": "Shop name, date",
  "status": "needs_confirmation",
  "garment_type": "tshirt",
  "fabric": {"cotton": 100},
  "sizes": {"M": {"pit_to_pit_cm": 52, "length_cm": 72}}
}
```

- Values are in cm. Convert inches with × 2.54 and round to 2 decimals. Halve a chest circumference.
- Leave out what the listing does not state. A value that the extraction gives and the label lacks counts as **invented**.
- `status` is `needs_confirmation`, `needs_garment_measurements` (only a body size chart), `needs_screenshot` or `unsupported_garment`.
- A page's size chart image goes into the same folder under the file name that the page uses.

The three `example-*` listings are made up. They show the format and prove nothing about real shops. Replace
them with real listings before you quote a number.

Images need a real AI provider. With `LLM_PROVIDER=fake` they are marked "not run".

`FAKE_LLM_RESPONSE` can name a JSON file with a saved answer for the fake client. Its format is
`ExtractedListing` in `apps/api/fitapi/extraction/llm.py`.
