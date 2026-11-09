# TNCSC ID Card Studio

Offline Windows desktop tool for importing employee forms, reviewing the locked
15-field record, and exporting two-sided CR-80 cards.

## Start

Double-click `TNCSC_ID_Card.vbs` or the installed desktop shortcut.
`launch_app.bat` invokes the same silent launcher and exits. Both use
`%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\pythonw.exe`.
No installation, API key, terminal AI, or network download is required.

The dedicated Edge app opens at **http://127.0.0.1:8765/**. `/health` returns
`{"status": "ok", "app": "TNCSC ID Card Studio"}`.
Closing its last window ends the backend (100 ms monitor interval). A Windows
Job Object terminates its entire owned Edge process tree when the backend exits.
Heartbeat loss is a fallback after 8 seconds. A second launch activates a live
window; a stale server is stopped only after its PID, creation time, executable,
installation path and TCP listener ownership are verified. An unrelated service
on port 8765 is left running and startup fails with a diagnostic.

## Workflow

1. Import a JPG, PNG or single-page PDF, or load the installed sample.
2. Select **Extract locally**. Review every field against the source panel.
3. Correct recognition errors and adjust the photo/signature crop if necessary.
4. Export the two-page PDF or separate front/back PNGs. The PDF pages are exactly
   53.98 x 85.60 mm portrait; PNGs are 638 x 1011 pixels with 300 DPI metadata.

Packer cards turn green automatically. Other roles can be set to blue or red with the card colour selector until their role mapping is finalized. Session data, extracted photo/signature, and exports remain in `output/`.
Field regions in `config/regions.json` target the supplied form layout. Other
layouts require region adjustment or manual entry.

## Offline OCR and limitations

Both original FP16 ONNX files are bundled in `models/`. The runtime has no
onnxruntime package, so `core/onnx_numpy.py` reads these fixed graphs and executes
their operators with NumPy FP32 arithmetic. Pillow/NumPy perform resizing,
normalization, detection postprocessing, ink isolation and deskewing. No external
OCR executable or cloud endpoint is used. Model checksums are verified at load.

The source checkout did **not** contain the model's original multilingual
character dictionary. `models/rec/alphabet.json` contains experimentally verified
Latin letters, digits, space and a small punctuation subset. Other predicted
classes display a replacement character; export rejects these until corrected.
Full Tamil or other multilingual transcription is not supported by this bundled
decoder. Confidence scores and raw OCR text are retained in session metadata.
Printed models also misread handwriting; operators must verify all values,
including valid-looking numbers. The custom evaluator supports these exact
models, not arbitrary ONNX.

## Emblem

`assets/tncsc_logo.png` is original 1024-pixel temple-and-paddy artwork for this
installation, rendered from `tools/render_emblem.py`. It is not a certified
official government seal. Place an approved PNG at **assets/logo.png** to
override it on both card faces and the app header.

## Runtime and diagnostics

Only existing Pillow, NumPy, ReportLab, pypdfium2 and pypdf packages plus the
standard library are used. PDF import renders locally through PDFium; Poppler
is not required. `requirements.txt` is an inventory, not an installation list.

From this folder, use the bundled `python.exe` to run:

```
python -m unittest tests.test_workflow -v
python tests/test_lifecycle.py
```

`app.py --no-window` starts a diagnostic server on the same fixed port.
`--data-dir PATH` isolates diagnostic session data. Local launch ownership is
recorded in `output/server.json`. Startup failures are in `output/startup.log`
(or the selected data directory). The lifecycle test opens and closes its own
Edge window and verifies backend/process cleanup.
