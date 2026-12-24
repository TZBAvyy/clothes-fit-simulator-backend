# API for the frontend

The full contract is the OpenAPI schema at `/openapi.json`; browse it at `/docs`. This page shows the order of calls
and real responses. `…` marks parts left out. Fields that are `null` are left out of the ease regions below.

- Every length is in centimetres. A flat width ends in `_cm`, a full circumference in `_circ_cm`.
- Times are UTC. Ids are random UUIDs.
- There are no accounts. Anyone who knows an id can read or delete its data.

## The flow

```
listing (URL / screenshot / manual) ─► confirm ─┐
                                                ├─► fit: ease at once, drape later ─► poll the fit
body (preset + measurements) ───────────────────┘
```

## 1. Listing

### Manual entry: `POST /v1/listings/manual` → 201

Works without AI. The listing is confirmed at once.

```json
{
  "garment_type": "tshirt",
  "title": "Plain tee",
  "fabric": {
    "composition": {
      "cotton": 100
    }
  },
  "sizes": {
    "M": {
      "pit_to_pit_cm": 52,
      "length_cm": 72,
      "shoulder_width_cm": 45,
      "sleeve_length_cm": 21
    }
  }
}
```

Response:

```json
{
  "id": "64d26b09-a538-4d42-9842-f94c05072d7b",
  "origin": "manual",
  "url": null,
  "status": "confirmed",
  "garment_type": "tshirt",
  "title": "Plain tee",
  "sizes": {
    "M": {
      "pit_to_pit_cm": {
        "value": 52.0,
        "source": "user",
        "confidence": 1.0,
        "original_value": null,
        "original_unit": null
      },
      "…": "…"
    }
  },
  "missing": {},
  "flags": [],
  "fabric": {
    "composition": {
      "cotton": 100.0
    },
    "stretch_percent": null
  },
  "tables": [],
  "job": null,
  "created_at": "2026-12-24T09:16:39.558411Z"
}
```

| Field | | Meaning |
|---|---|---|
| `pit_to_pit_cm` | required | Flat chest width, armpit to armpit |
| `length_cm` | required | High point of the shoulder to the hem |
| `shoulder_width_cm` | required | Shoulder seam to shoulder seam |
| `sleeve_length_cm` | required | Shoulder seam to cuff |
| `hem_width_cm`, `sleeve_opening_cm`, `armhole_depth_cm`, `neck_width_cm`, `neck_drop_cm` | optional | Filled from a template if absent, and marked `template_default` |

### URL: `POST /v1/listings` → 202

`{"url": "https://…"}`. Then poll `GET /v1/listings/{id}` every second or so until `status` is not `extracting`.

### Screenshot: `POST /v1/listings/upload` → 202

Multipart form with one `file`: PNG, JPEG or WebP, up to 8 MB. Poll in the same way.

### Status

| `status` | What the user should do |
|---|---|
| `extracting` | Wait |
| `needs_confirmation` | Check the values, then confirm |
| `needs_screenshot` | The site blocks us, needs JavaScript, or no chart was found. Ask for a screenshot |
| `needs_garment_measurements` | Only a body size chart was found (see `tables`). Ask for the garment's own measurements |
| `unsupported_garment` | Not a T-shirt. If that is wrong, send `garment_type` and `sizes` with PATCH |
| `failed` | See `job.error`. Offer manual entry |
| `confirmed` | Ready for fits |

An extracted value keeps what the shop printed:

```json
{
  "sizes": {
    "M": {
      "pit_to_pit_cm": {
        "value": 52.07,
        "source": "listing",
        "confidence": 0.9,
        "original_value": 20.5,
        "original_unit": "in"
      },
      "…": "…"
    }
  },
  "missing": {
    "L": [
      "sleeve_length_cm"
    ]
  },
  "flags": [
    {
      "code": "possible_circumference",
      "size": "XL",
      "field": "pit_to_pit_cm",
      "message": "This looks like a full circumference. A flat width is half of it."
    }
  ]
}
```

- `confidence` is 0.9 for HTML tables, 0.5 for images and text read by AI, and 0.4 if the unit was guessed.
- `missing` lists required values that a size lacks. `flags` lists likely mistakes to show next to the field.

### Edit and confirm: `PATCH /v1/listings/{id}`

Send only what changes. `null` removes a value or a whole size.

```json
{
  "sizes": {
    "L": {
      "sleeve_length_cm": 22
    }
  },
  "confirm": true
}
```

Fits made earlier keep the values they were made with.

## 2. Body

`GET /v1/body-presets` returns the presets and what each one can be adjusted to:

```json
{
  "id": "female_average",
  "label": "Female, average",
  "measurements": {
    "height_cm": 166.0,
    "chest_circ_cm": 97.3,
    "…": "…"
  },
  "ranges": {
    "height_cm": {
      "minimum": 145.0,
      "maximum": 205.0
    },
    "chest_circ_cm": {
      "minimum": 84.0,
      "maximum": 115.0
    },
    "…": "…"
  }
}
```

`POST /v1/bodies` → 201. Everything except `preset_id` is optional:

```json
{
  "preset_id": "neutral_average",
  "chest_circ_cm": 97
}
```

```json
{
  "id": "0ef902ad-3667-448a-9f69-6f20c33db70f",
  "preset_id": "neutral_average",
  "measurements": {
    "height_cm": {
      "value": 172.0,
      "source": "template_default",
      "confidence": 0.4,
      "original_value": null,
      "original_unit": null
    },
    "chest_circ_cm": {
      "value": 97.0,
      "source": "user",
      "confidence": 1.0,
      "original_value": null,
      "original_unit": null
    },
    "…": "…"
  },
  "achieved": null,
  "created_at": "2026-12-24T09:16:39.582664Z"
}
```

How to measure, so that the numbers match the mannequin:

- `chest_circ_cm`, `waist_circ_cm`, `hips_circ_cm`: around the body, level with the floor.
- `shoulder_width_cm`: straight across, from the outer edge of one shoulder to the other.
- `arm_length_cm`: a straight line from that shoulder edge to the thinnest part of the wrist, arm straight. A tape that follows
  a bent arm gives a few centimetres more.

`achieved` holds what the mannequin really measures. It is filled after the first real drape.

Two measurements can each be in range and still not fit together. Then the fit's job fails with `body_unreachable`.

## 3. Fit

`POST /v1/fits` → 201 with the ease already filled in and a drape job started:

```json
{
  "listing_id": "64d26b09-a538-4d42-9842-f94c05072d7b",
  "size": "M",
  "body_id": "0ef902ad-3667-448a-9f69-6f20c33db70f"
}
```

Poll `GET /v1/fits/{id}` until `job.status` is `succeeded` or `failed`. **`ease` is valid in every state, also when the
drape fails.** The same shirt, body and fabric reuse a finished drape, so `job` can be `succeeded` at once.

```json
{
  "id": "82b9306f-5c2c-407a-9d3f-c4f242f38748",
  "listing_id": "64d26b09-a538-4d42-9842-f94c05072d7b",
  "body_id": "0ef902ad-3667-448a-9f69-6f20c33db70f",
  "size": "M",
  "ease": {
    "regions": {
      "chest": {
        "label": "fitted",
        "garment_circ_cm": 104.0,
        "body_circ_cm": 97.0,
        "ease_cm": 7.0,
        "required_stretch": 0.0,
        "confidence": 1.0,
        "uses_template_default": false
      },
      "shoulder": {
        "label": "fitted",
        "garment_cm": 45.0,
        "body_cm": 42.6,
        "difference_cm": 2.4,
        "confidence": 0.4,
        "uses_template_default": true
      },
      "sleeve": {
        "label": "no_data",
        "reason": "short_sleeve",
        "garment_cm": 21.0,
        "body_cm": 49.9,
        "difference_cm": -28.9,
        "confidence": 0.4,
        "uses_template_default": true
      },
      "…": "…"
    },
    "stretch_percent": 10.0,
    "stretch_source": "template_default",
    "thresholds_status": "provisional"
  },
  "job": {
    "id": "c53777b8-5165-46e9-8354-0c35216d7c3a",
    "kind": "drape",
    "status": "succeeded",
    "stage": null,
    "error": null
  },
  "drape": {
    "is_simulated": false,
    "simulator": "fake",
    "warnings": [
      "fixture_result"
    ],
    "regions": {
      "chest": {
        "vertices": 326,
        "score": {
          "mean": -0.0163,
          "p95": 0.1614
        },
        "gap_cm": {
          "mean": 0.8091,
          "p95": 2.0073
        },
        "strain": {
          "mean": 0.007,
          "p95": 0.0223
        }
      },
      "…": "…"
    },
    "thresholds_status": "provisional",
    "vertex_data": {
      "file": "vertex_data.bin",
      "vertex_count": 2511,
      "fields": [
        "score",
        "gap_cm",
        "strain"
      ],
      "dtype": "float32",
      "byte_order": "little",
      "layout": "one array per field, one after another"
    },
    "body": null,
    "garment": null,
    "timing": null,
    "urls": {
      "garment.glb": "/v1/fits/82b9306f-5c2c-407a-9d3f-c4f242f38748/files/garment.glb",
      "body.glb": "/v1/fits/82b9306f-5c2c-407a-9d3f-c4f242f38748/files/body.glb",
      "vertex_data.bin": "/v1/fits/82b9306f-5c2c-407a-9d3f-c4f242f38748/files/vertex_data.bin",
      "result.json": "/v1/fits/82b9306f-5c2c-407a-9d3f-c4f242f38748/files/result.json"
    }
  },
  "created_at": "2026-12-24T09:18:18.351842Z"
}
```

This response comes from the fake simulator. With the real one, `is_simulated` is `true`, and `body`, `garment`
(each `requested` against what was reached) and `timing` are filled.

> **Show `is_simulated: false` clearly.** Those meshes and scores are one saved example. They do not describe the user's shirt.

### Ease

- `label`: `too_tight`, `tight`, `fitted`, `relaxed`, `loose` or `no_data` (then `reason` is `garment_ends_above` or `short_sleeve`).
- `chest`, `waist` and `hips` have `ease_cm` (garment minus body) and `required_stretch` (0.045 = the fabric must stretch 4.5%).
- `shoulder` and `sleeve` have `difference_cm`.
- `uses_template_default: true` means that a guessed value was used: a garment default or an unedited preset value. Show it as less certain.

### Drape

| Value | Meaning |
|---|---|
| `gap_cm` | Distance from cloth to body. Shows looseness. Negative means inside the body |
| `strain` | Stretch against the flat pattern; 0.03 is 3%. Shows tightness. Relative, not a real force |
| `score` | −1 loose, 0 fitted, +1 tight |

Each region has the `mean` and the 95th percentile (`p95`). All thresholds are provisional.

`warnings` from the real simulator: `static_equilibrium` (the cloth was still moving a little at the end),
`cloth_body_intersection` and `cloth_self_intersection` (the cloth touches the body or itself in more places than expected).

### Meshes and heatmap

`urls` are paths on this API.

- `garment.glb` and `body.glb` are in metres, Y up, and aligned with each other.
- `vertex_data.bin` holds little-endian float32: all scores, then all gaps, then all strains. Value *i* belongs to vertex *i* of
  `garment.glb`. Do not merge or reorder vertices after loading.

```js
const n = drape.vertex_data.vertex_count;
const data = new Float32Array(await (await fetch(api + drape.urls["vertex_data.bin"])).arrayBuffer());
const score = data.subarray(0, n), gap = data.subarray(n, 2 * n), strain = data.subarray(2 * n, 3 * n);
```

## Jobs

`GET /v1/jobs/{id}` returns the same object as `job` in a listing or fit:

```json
{
  "id": "c53777b8-5165-46e9-8354-0c35216d7c3a",
  "kind": "drape",
  "status": "succeeded",
  "stage": null,
  "error": null
}
```

- `status`: `queued`, `running`, `succeeded`, `failed`.
- `stage` while running: `pattern`, `body`, `simulation`, `analysis` for a drape; `fetching`, `reading` for an extraction.
- A crashed job runs again, at most twice. A worker that dies is noticed after about 90 seconds.

| Job error | Meaning |
|---|---|
| `queue_unavailable` | Redis is down |
| `worker_failed` | The worker crashed or died on every try |
| `simulator_mismatch` | The API and the worker have a different `SIMULATOR` |
| `gpu_unavailable` | The worker has no usable GPU |
| `simulation_failed`, `simulation_timeout` | The cloth could not be simulated |
| `body_unreachable` | The mannequin cannot take this shape; `details.fields` names the measurements |
| `unsafe_url`, `page_not_found`, `page_unreachable` | The listing page could not be fetched |
| `ai_unavailable`, `ai_unreadable` | The image could not be read. Offer manual entry |

## Deleting

`DELETE /v1/listings/{id}`, `/v1/bodies/{id}` and `/v1/fits/{id}` return 204. Deleting a listing or a body also deletes its fits,
their meshes and any running job.

## Errors

Every error has one shape:

```json
{
  "code": "body_out_of_range",
  "message": "Some measurements are outside the range this preset can reach",
  "details": {
    "fields": {
      "chest_circ_cm": {
        "minimum": 74,
        "maximum": 137
      }
    }
  }
}
```

| Status | Codes |
|---|---|
| 404 | `not_found` |
| 409 | `listing_not_confirmed`, `extraction_running` |
| 413, 415 | `file_too_large`, `unsupported_file` |
| 422 | `invalid_request`, `unsupported_garment`, `missing_measurements`, `unknown_measurement`, `measurement_out_of_range`, `inconsistent_measurements`, `unknown_size`, `unknown_preset`, `body_out_of_range` |
| 429 | `rate_limited`, with `details.retry_after_seconds` |

## Health

`GET /healthz` says that the process is up. `GET /readyz` checks the database, storage and queue. Without a queue it answers 200 with
`"status": "degraded"`, because manual entry and ease still work.
