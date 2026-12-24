# Evaluation

Written by `make evaluate` from the CSV files in `docs/evaluation/`. Do not edit it by hand.
"Not run" means that nothing was measured.

## Listing extraction

| Listing | Input | Result | Status right | Type right | Labelled | Correct | Wrong | Missing | Invented |
|---|---|---|---|---|---|---|---|---|---|
| example-body-chart | page | run | True | True | 0 | 0 | 0 | 0 | 0 |
| example-chart-image | image | not run | – | – | – | – | – | – | – |
| example-inches-table | page | run | True | True | 12 | 12 | 0 | 0 | 0 |

Correct values: 12 of 12 (100.0%), 0 invented, over 2 listings that ran. AI provider: `fake`.

> **3 of these 3 listings are made-up examples** that show the file format. They say nothing about accuracy on real shops.

## Pattern error

Requested garment measurements against the panels that were built, before simulation. The panels are drawn
from these numbers, so errors near zero are expected; this checks the drawing, not the fit.

| Garment measurement | Cases | Mean absolute error (cm) | Largest error (cm) |
|---|---|---|---|
| `pit_to_pit_cm` | 72 | 0.000 | 0.000 |
| `length_cm` | 72 | 0.000 | 0.000 |
| `shoulder_width_cm` | 72 | 0.000 | 0.000 |
| `sleeve_length_cm` | 72 | 0.000 | 0.000 |
| `hem_width_cm` | 72 | 0.000 | 0.000 |
| `sleeve_opening_cm` | 72 | 0.000 | 0.000 |
| `armhole_depth_cm` | 72 | 0.000 | 0.000 |
| `neck_width_cm` | 72 | 0.000 | 0.000 |
| `neck_drop_cm` | 72 | 0.007 | 0.007 |

## Mannequin error

Requested body measurements against the fitted mannequin. Girths are measured on slices of the
mesh, with the same method that the fitting uses. This shows that the fitting converges. It does not show how well
the mannequin matches a real person.

| Body measurement | Cases | Mean absolute error (cm) | Largest error (cm) |
|---|---|---|---|
| `height_cm` | 78 | 0.000 | 0.000 |
| `chest_circ_cm` | 78 | 0.002 | 0.010 |
| `waist_circ_cm` | 78 | 0.001 | 0.010 |
| `hips_circ_cm` | 78 | 0.003 | 0.020 |
| `shoulder_width_cm` | 78 | 0.024 | 0.090 |
| `arm_length_cm` | 78 | 0.010 | 0.080 |

78 of 78 bodies were built.

## One T-shirt from tight to loose

The same shirt on the same body (`neutral_average`, chest 99.8 cm), changing only its width. Strain is relative:
the simulated fabric is not calibrated to a real one. Score thresholds are provisional.

### On a GPU

| Pit to pit (cm) | Chest ease (cm) | Ease label | Drape | Chest strain | Chest gap (cm) | Waist gap (cm) | Chest score | Time (s) | Frames | Warnings |
|---|---|---|---|---|---|---|---|---|---|---|
| 46 | -7.8 | too_tight | not run | – | – | – | – | – | – | – |
| 49 | -1.8 | tight | not run | – | – | – | – | – | – | – |
| 52 | 4.2 | fitted | not run | – | – | – | – | – | – | – |
| 56 | 12.2 | relaxed | not run | – | – | – | – | – | – | – |
| 60 | 20.2 | loose | not run | – | – | – | – | – | – | – |
| 64 | 28.2 | loose | not run | – | – | – | – | – | – | – |

### On a CPU

| Pit to pit (cm) | Chest ease (cm) | Ease label | Drape | Chest strain | Chest gap (cm) | Waist gap (cm) | Chest score | Time (s) | Frames | Warnings |
|---|---|---|---|---|---|---|---|---|---|---|
| 46 | -7.8 | too_tight | run | 0.0312 | 0.4687 | 0.8173 | 0.3518 | 540.3 | 2399 | static_equilibrium |
| 49 | -1.8 | tight | run | 0.0176 | 0.6517 | 1.9481 | 0.1457 | 111.0 | 450 | – |
| 52 | 4.2 | fitted | run | 0.0075 | 0.7938 | 2.5113 | -0.0121 | 50.9 | 187 | – |
| 56 | 12.2 | relaxed | run | 0.0044 | 1.1879 | 2.892 | -0.0848 | 90.7 | 335 | – |
| 60 | 20.2 | loose | run | 0.0048 | 1.5729 | 3.8547 | -0.1552 | 85.7 | 299 | – |
| 64 | 28.2 | loose | run | 0.0048 | 1.566 | 4.1914 | -0.1498 | 149.3 | 323 | – |

These are real simulations, run with a coarser mesh (`resolution_scale` 2.0) and several at a time.
Use them for the trend. They do not show how fast a GPU is.

## Simulation time and failure rate

A drape that reached the frame limit before the cloth came to rest counts as "did not settle". It still gives a result.

| Device | Drapes | Mean time (s) | Failed | Did not settle |
|---|---|---|---|---|
| GPU | not run | not run | not run | not run |
| CPU | 6 | 171.3 (from 50.9 to 540.3) | 0 of 6 | 1 of 6 |
