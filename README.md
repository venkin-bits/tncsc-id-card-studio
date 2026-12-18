# TNCSC ID Card Studio

Windows desktop tool that reads handwritten TNCSC employee forms and prints two-sided CR-80 ID cards.

## Install (once per computer)

1. Install Python 3.11 or newer from python.org (tick **Add python.exe to PATH**).
2. Double-click **Setup.bat**. It creates a private `.venv`, installs the packages in
   `requirements.txt` (about 60 MB, the only time internet is needed) and adds
   **TNCSC ID Card Studio** to the Desktop and Start Menu.

Open the app from that shortcut (or `TNCSC_ID_Card.vbs`). It opens as its own Edge window at
http://127.0.0.1:8765/ and the backend stops when the window closes.

## Using it

1. **Open scanned form** (or drag a JPG, PNG or one-page PDF onto the window). The form is read
   automatically.
2. Fields marked **Check** were hard to read. Compare them with the scan (clicking a field highlights it
   on the form), correct them, or click **Check** to confirm the value is right. Red badges must be fixed
   before export.
3. **Save print-ready PDF**, or the front/back PNGs. PDF pages are exactly 53.98 x 85.60 mm; PNGs are
   638 x 1011 px at 300 DPI.

Packer cards turn green automatically; other roles can be blue or red. Session data, crops and exports
stay in `output/`.

## How reading works

Everything runs on this computer by default.

- `core/local_ocr.py` runs the bundled PP-OCR detection and recognition models (`models/det`,
  `models/rec`, checksums verified at load) with ONNX Runtime on the CPU.
- `core/extractor.py` finds the printed labels (NAME, ECPF NO, ...) and binds the handwriting next to each,
  for both the Chennai North and Chennai South layouts. Photo and signature crops are found automatically.
- Every field gets a confidence. Below **0.96** the UI marks it **Check**: on the 16 sample forms, values
  under that line were wrong two times in three, values above it 1 time in 33.

The recognizer's original character list was not shipped with the model. `models/rec/alphabet.json`
holds the verified letters, digits and punctuation; anything else shows as `�` and blocks export until
corrected. Tamil script is not read.

### Optional: online double-check (Groq)

Open **Online double-check** in the app and paste a free key from https://console.groq.com/keys (or set
`GROQ_API_KEY`). The key is stored only in `output/groq.json`.

When it is on, after the local reading the fields marked Check among **name, designation, blood group
and address** are cropped, stacked into one image and sent to a Groq vision model
(`qwen/qwen3.8-27b`, override with `GROQ_MODEL`) in one request per form. If Groq agrees with the local
reading the Check mark clears; if it disagrees, Groq's reading is used and the field stays marked Check.
**Aadhaar, phone, ECPF, pincode and date of birth are never sent.** If Groq is unreachable or
rate-limited, the local reading is kept. The free tier allows roughly 3 forms per minute.

This sends personal data (names, addresses) to Groq's servers. Turn it off with
**Turn off and forget the key**.

### Measured accuracy (16 sample forms in `inputs/`)

The sample forms and their transcriptions contain real employee data, so `inputs/` and
`tests/ground_truth.json` are git-ignored and stay on the machine that has them. Without them the
**Try a sample** button is disabled and the sample-based tests skip.

`python tools/eval_ocr.py` scores the pipeline against hand transcriptions in `tests/ground_truth.json`
(set `GROQ_API_KEY` to include the online check).

| | Name exact | Name char. errors | Designation | Blood group | Address char. errors* |
|---|---|---|---|---|---|
| Local only | 10/16 | 3.7% | 14/16 | 15/16 | 18.3% |
| Local + Groq check | 12/16 | 2.2% | 15/16 | 16/16 | 12.3% |

\*15 forms; one address is in Tamil script. Digit fields come from the local reader in both modes.
TrOCR (small and base, handwritten) and PP-OCRv5 were also tried as local recognizers and scored worse.

## Emblem

`assets/tncsc_logo.png` is original temple-and-paddy artwork rendered by `tools/render_emblem.py`, not a
certified government seal. Put an approved PNG at **assets/logo.png** to use it on both card faces and in
the header.

## Development

```
.venv\Scripts\python -m unittest tests.test_workflow -v
.venv\Scripts\python tests\test_lifecycle.py
.venv\Scripts\python tests\smoke_api.py --self-hosted
.venv\Scripts\python tools\eval_ocr.py
```

`app.py --no-window` starts a diagnostic server on the same port; `--data-dir PATH` isolates its data.
Startup failures are written to `output/startup.log`. A second launch activates the open window; a stale
server is stopped only after its PID, creation time, executable and port ownership are verified.
