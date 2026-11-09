# Bundled model provenance

Copied without modification from the local light-ocr checkout:
`models/derived/webgpu-fp16-20260719.1/{det,rec}/inference.onnx`.

SHA-256:

- det: `2f0463ba51af55a9f49cae1f18cf905c578d4752236c30456325c817d8e47a1b`
- rec: `f6ee9c86013fdd02cf9dfdf311813e1f2fe56e83d2b5f12994617dfa05d3b9cb`

See copied `provenance.json`, `LIGHT_OCR_LICENSE.txt` and `LIGHT_OCR_NOTICE.txt`.
The upstream character dictionary was absent. `rec/alphabet.json` records the
verified subset; unsupported predictions are explicitly marked, never guessed.
No model or dictionary is downloaded at application runtime.
