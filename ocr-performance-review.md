# OCR performance and iteration log

Static review (6 Dec 2026) and measured update (17 Dec 2026) of the local extract, crop, and card generation pipeline in TNCSC ID Card Studio.

## Fixes applied (17 Dec 2026)

1. **Bound `detect_bounds` to fields (`core/extractor.py`)**
   - `extract_local` now binds `detect_bounds` text boxes to form label anchors (`NAME`, `ECPF NO`, `DESIGNATION`, `DATE OF BIRTH`, `BLOOD GROUP`, `AADHAR`, `ADDRESS`, `PHONE`/`CONTACT`, `SIGNATURE`), supporting both the Chennai South layout (`Form.jpg`) and all 16 Chennai North layouts (`inputs/*.jpeg`), including merged label+value rows.
   - Eliminated redundant 25-angle per-crop deskew on detected line crops (`detect_bounds` crops are recognized directly after gentle page-level deskew in `normalize_scan`).
   - Empty fallback crops with `< 8` ink pixels are skipped; `regions` in extraction metadata updates the UI focus-box coordinates to match the imported form.

2. **Released `RLock` during OCR (`app.py`)**
   - `/api/extract` copies `state["scan"]` under `lock`, releases `lock` for `extract_local`, and checks `state["generation"]` (incremented on `/api/import`) before writing results back.
   - Added `_replace_file` retries for transient Windows/OneDrive file locks during state and crop writes.

3. **Auto photo & signature crops + gentler scan normalization (`core/cropper.py`, `app.py`)**
   - Added `detect_photo_crop` (integral-image density search in top 36%) and `detect_signature_crop` (right-side ink clustering excluding printed `SIGNATURE` labels and lower stamps).
   - Updated `ink_mask` grayscale fallback to anchor to the 80th percentile (paper background) instead of the 15th percentile so tight crops preserve thin strokes.
   - Lowered `normalize_scan` autocontrast cutoff from `0.15` to `0.02` (preserving natural face tones) with gentle page deskew (`limit=4, step=1`).
   - `/api/import` no longer aborts with HTTP 400 when no ink sits in an initial signature box.
   - Coarsened `prepare_handwriting` fallback `deskew` step to `2.0`.

4. **Normalization & CR-80 card rendering (`schema.py`, `core/card_generator.py`, `ui/app.js`)**
   - Expanded `normalize_record` for handwritten blood group variants (`0 +VE`, `B(+)`, `O.P`, `A1 +ve`, `O - NEGATIVE`), mixed DOB separators (`02.05-1971`, `16.051976`, `02104/1969`), and `J.A`/`JR. ASST` -> `JUNIOR ASSISTANT`.
   - Fixed the back-card outer border gap (`y=101..224`) by drawing the border after band fills, and placed the header emblem on a circular white medallion.

5. **Workspace cleanup**
   - Removed unrelated `package-lock.json` and stale artifacts in `output/` (keeping `output/.gitkeep`).

## Measured results (17 Dec 2026)

Measured on cached ONNX NumPy sessions across `Form.jpg` (Chennai South) and all 16 forms in `inputs/` (Chennai North):

| Metric | Measured |
| --- | --- |
| `extract_local` wall-clock across 17 forms | `2.30s – 3.44s` per form |
| `tests.test_workflow` (9 tests) | `8.392s`, all passed |
| `tests/smoke_api.py --self-hosted` | Passed |
| `ecpf_no` exact digits | 17 / 17 |
| `aadhaar_no` exact 12 digits | 16 / 17 |
| `dob` parsed to `DD/MM/YYYY` | 15 / 17 |
| `contact_no1` (where present on form) | 15 / 15 |
| `address_pincode` (where digits present) | 14 / 14 |

**Not changed:** `core/onnx_numpy.py` stays pure NumPy/CPU for offline packaging without `onnxruntime`.
