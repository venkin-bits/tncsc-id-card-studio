from __future__ import annotations

import io
import tempfile
import json
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from http.server import ThreadingHTTPServer
from urllib.request import Request, build_opener, ProxyHandler
from urllib.error import HTTPError

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader
from reportlab.pdfgen import canvas

from core.card_generator import HEIGHT, WIDTH, pdf_bytes, render_back, render_front
from core.cropper import crop_fraction, load_scan, save_photo, save_signature
from core.local_ocr import detect_bounds, recognize_line
from core.onnx_numpy import convolution, evaluate
from schema import FIELDS, empty_record, normalize_record, validate_record


class WorkflowTests(unittest.TestCase):
    def test_bundled_recognition_without_network(self):
        image = Image.new("RGB", (700, 90), "white")
        ImageDraw.Draw(image).text((12, 12), "EMPLOYEE 851533",
                                  font=ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 48),
                                  fill="black")
        with patch("socket.create_connection", side_effect=AssertionError("OCR must be offline")):
            result = recognize_line(image)
        self.assertEqual(result["text"], "EMPLOYEE 851533")
        self.assertFalse(result["unknown_classes"])
        self.assertGreater(result["confidence"], .9)

    def test_bundled_detector_finds_printed_line(self):
        image = Image.new("RGB", (700, 500), "white")
        ImageDraw.Draw(image).text((60, 180), "EMPLOYEE 851533",
                                  font=ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 40),
                                  fill="black")
        bounds, method = detect_bounds(image)
        self.assertEqual(method, "bundled ONNX / NumPy")
        self.assertTrue(any(x < 100 and y < 210 and x + w > 400 and y + h > 215
                            for x, y, w, h in bounds), bounds)

    def test_numpy_convolution_against_scalar_reference(self):
        rng = np.random.default_rng(7)
        x = rng.normal(size=(1, 2, 6, 7)).astype(np.float32)
        w = rng.normal(size=(3, 2, 3, 3)).astype(np.float32)
        bias = np.array([1, 2, 3], dtype=np.float32)
        padded = np.pad(x, ((0, 0), (0, 0), (1, 1), (1, 1)))
        expected = np.empty((1, 3, 3, 4))
        for c in range(3):
            for y in range(3):
                for col in range(4):
                    expected[0, c, y, col] = (padded[0, :, y*2:y*2+3, col*2:col*2+3] * w[c]).sum() + bias[c]
        actual = convolution(x, w, bias, {"strides": [2, 2], "pads": [1, 1, 1, 1]})
        np.testing.assert_allclose(actual, expected, atol=2e-6)
        transposed = evaluate("ConvTranspose", [np.ones((1, 1, 2, 2)),
                                               np.arange(4).reshape(1, 1, 2, 2)],
                              {"strides": [2, 2]})
        np.testing.assert_array_equal(transposed[0, 0], np.tile([[0, 1], [2, 3]], (2, 2)))

    def test_pdfium_import_and_reject_multiple_pages(self):
        data = io.BytesIO()
        pdf = canvas.Canvas(data, pagesize=(360, 504))
        pdf.setFillColorRGB(0, 0, 1)
        pdf.rect(30, 30, 100, 100, fill=1)
        pdf.showPage()
        pdf.save()
        image = load_scan(data.getvalue(), "scan.pdf")
        self.assertEqual(image.size, (1500, 2100))
        self.assertEqual(image.getpixel((200, 1850)), (0, 0, 255))
        with self.assertRaisesRegex(ValueError, "single-page"):
            load_scan(pdf_bytes(Image.new("RGB", (WIDTH, HEIGHT), "white"),
                                Image.new("RGB", (WIDTH, HEIGHT), "white")), "two.pdf")

    def test_invalid_crop_and_unknown_character_validation(self):
        for box in ((.9, .9, .2, .2), (0, 0, float("nan"), .3), (0, 0, 0, .3)):
            with self.assertRaises(ValueError):
                crop_fraction(Image.new("RGB", (1000, 1000)), box)
        record = empty_record()
        record.update(ecpf_no="12\ufffd3456", name="TEST\ufffd")
        normalized = normalize_record(record)
        self.assertIn("\ufffd", normalized["ecpf_no"])
        self.assertIn("name", validate_record(normalized))
        self.assertIn("ecpf_no", validate_record(normalized))

    def test_api_sample_ocr_review_export_and_health(self):
        import app
        sample = app.SAMPLE
        if not sample.exists():
            self.skipTest("Sample form unavailable")
        old_output, old_state = app.OUTPUT, app.state
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / "output") as folder:
            app.OUTPUT = Path(folder)
            app.state = {"record": empty_record(), "scan": None,
                         "photo_crop": list(app.DEFAULT_PHOTO), "signature_crop": list(app.DEFAULT_SIGNATURE),
                         "extraction": {}}
            server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_port}"
            opener = build_opener(ProxyHandler({}))
            def call(path, payload=None, **headers):
                request = Request(base + path, data=payload, headers=headers)
                return opener.open(request, timeout=30)
            def post(path, payload):
                with call(path, json.dumps(payload).encode(), **{"X-App-Token": app.TOKEN}) as response:
                    return response.read()
            try:
                with call("/health") as response:
                    self.assertEqual(json.load(response), {"status": "ok", "app": "TNCSC ID Card Studio"})
                with self.assertRaises(HTTPError) as denied:
                    call("/api/extract", b"{}")
                self.assertEqual(denied.exception.code, 403)
                with call("/api/import", sample.read_bytes(), **{
                        "X-App-Token": app.TOKEN, "X-Filename": "sample.jpg"}) as response:
                    self.assertTrue(json.load(response)["has_scan"])
                result = json.loads(post("/api/extract", {"mode": "local"}))
                self.assertEqual(tuple(result["record"]), FIELDS)
                self.assertGreaterEqual(sum(bool(v) for v in result["record"].values()), 10)
                self.assertGreater(result["extraction"]["bounds_count"], 5)
                self.assertEqual(result["extraction"]["bounds_method"], "bundled ONNX / NumPy")
                reviewed = result["record"]
                reviewed.update(name="TEST EMPLOYEE", designation="ASSISTANT", ecpf_no="123456",
                    address_line1="1 TEST STREET", address_line2="TEST AREA", address_taluk="TEST TALUK",
                    address_district="TEST DISTRICT", address_pincode="600001", contact_no1="9876543210",
                    contact_no2="", blood_group="O +ve", dob="02/05/1971", aadhaar_no="123456789012")
                self.assertEqual(json.loads(post("/api/color", {"card_color": "red"}))["card_color"], "red")
                post("/api/save", reviewed)
                preview = json.loads(post("/api/preview", {"record": reviewed, "card_color": "red"}))
                self.assertEqual(preview["card_color"], "red")
                self.assertTrue(preview["front"].startswith("data:image/png;base64,"))
                reviewed["designation"] = "PACKER"
                self.assertEqual(json.loads(post("/api/save", reviewed))["card_color"], "green")
                reader = PdfReader(io.BytesIO(post("/api/export", {"kind": "pdf"})))
                self.assertEqual(len(reader.pages), 2)
                self.assertAlmostEqual(float(reader.pages[1].mediabox.width), 53.98 * 72 / 25.4, places=2)
                with Image.open(io.BytesIO(post("/api/export", {"kind": "front_png"}))) as image:
                    self.assertEqual(image.size, (WIDTH, HEIGHT))
                    self.assertAlmostEqual(image.info["dpi"][0], 300, places=1)
            finally:
                server.shutdown()
                server.server_close()
                thread.join()
                app.OUTPUT, app.state = old_output, old_state

    def test_locked_schema_and_normalization(self):
        record = empty_record()
        self.assertEqual(len(record), 15)
        self.assertEqual(tuple(record), FIELDS)
        record.update(designation="ASSITANT", aadhaar_no="1234 5678 9012",
                      dob="02-05-1971", contact_no1="98765 43210")
        result = normalize_record(record)
        self.assertEqual(result["designation"], "ASSISTANT")
        self.assertEqual(result["aadhaar_no"], "123456789012")
        self.assertEqual(result["dob"], "02/05/1971")
        self.assertEqual(result["contact_no1"], "9876543210")
        result["aadhaar_no"] = "123"
        self.assertIn("aadhaar_no", validate_record(result))

    def test_sample_media_and_exact_cr80_pdf(self):
        sample = Path.home() / "Personal-Works/ON-GOING/ON-GOING/TNCSC/Form.jpg"
        if not sample.exists():
            self.skipTest("Sample form unavailable")
        image = load_scan(sample.read_bytes(), sample.name)
        test_root = Path(__file__).resolve().parents[1] / "output"
        test_root.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=test_root) as folder:
            output = Path(folder)
            photo, signature = output / "photo.png", output / "signature.png"
            save_photo(image, (.004, .013, .16, .15), photo)
            save_signature(image, (.53, .86, .31, .07), signature)
            with Image.open(photo) as cropped:
                self.assertEqual(cropped.size, (600, 750))
            with Image.open(signature) as cropped:
                self.assertGreater(cropped.width, 100)
                self.assertEqual(cropped.mode, "RGBA")
                self.assertIsNotNone(cropped.getbbox())
            record = empty_record()
            record.update(name="TEST EMPLOYEE", designation="ASSISTANT", ecpf_no="123456",
                          address_line1="1 TEST STREET", address_line2="TEST AREA",
                          address_taluk="TEST TALUK", address_district="TEST DISTRICT",
                          address_pincode="600001", contact_no1="9876543210",
                          blood_group="O +ve", dob="02/05/1971",
                          aadhaar_no="123456789012", photo_path=str(photo),
                          signature_path=str(signature))
            self.assertEqual(validate_record(record), {})
            front = render_front(record, output)
            back = render_back(record, output)
            self.assertEqual(front.size, (WIDTH, HEIGHT))
            self.assertEqual(back.size, (WIDTH, HEIGHT))
            reader = PdfReader(io.BytesIO(pdf_bytes(front, back)))
            self.assertEqual(len(reader.pages), 2)
            box = reader.pages[0].mediabox
            self.assertAlmostEqual(float(box.width), 53.98 * 72 / 25.4, places=2)
            self.assertAlmostEqual(float(box.height), 85.60 * 72 / 25.4, places=2)
            green = render_front(record, output, "green")
            blue = render_front(record, output, "blue")
            red = render_front(record, output, "red")
            self.assertEqual(green.getpixel((20, 20)), (0, 141, 80))
            self.assertEqual(blue.getpixel((20, 20)), (0, 119, 168))
            self.assertEqual(red.getpixel((20, 20)), (196, 50, 55))


if __name__ == "__main__":
    unittest.main()

