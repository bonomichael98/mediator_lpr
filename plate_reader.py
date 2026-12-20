"""
plate_reader.py
---------------
The "eyes" of the system: given one video frame (a picture), find the
license plates in it and turn each one into characters.

HOW IT WORKS (using fast-alpr, https://github.com/ankandrew/fast-alpr)
fast-alpr runs two small models that were trained ONLY on license plates:
  1. A plate DETECTOR (a YOLO model) draws a box around each plate in the
     frame. Because it only looks for plates, signs and lettering on cars
     are ignored.
  2. A plate OCR model reads the characters inside each box, giving a
     confidence for every character.
Both run through ONNX Runtime, which is fast on an ordinary processor
(no graphics card needed).

We then:
  3. Clean up the text and throw away readings that are too short/long or
     low confidence.
  4. Cut out ("crop") the plate area and store it as JPEG bytes for the
     database.

The first time it runs, fast-alpr downloads its two models (a few MB)
from the internet. After that it works offline.
"""

import statistics
from dataclasses import dataclass

import cv2
from fast_alpr import ALPR

import config
from database import normalize_plate


@dataclass
class PlateDetection:
    """One plate found in one frame."""
    text: str            # cleaned-up plate text, e.g. "ABC1234"
    confidence: float    # 0.0 - 1.0, how sure the OCR is (average per character)
    box: tuple           # (x1, y1, x2, y2) pixel corners in the frame
    photo_jpeg: bytes    # cropped picture of the plate, JPEG-encoded
    at_edge: bool = False  # True if probably cut off by the picture's edge


class PlateReader:
    def __init__(self):
        """Load the two models. Takes a moment, so do it ONCE per run."""
        print(f"Loading plate models (detector: {config.ALPR_DETECTOR_MODEL}, "
              f"OCR: {config.ALPR_OCR_MODEL}) ...")
        self.alpr = ALPR(
            detector_model=config.ALPR_DETECTOR_MODEL,
            detector_conf_thresh=config.ALPR_DETECTOR_MIN_CONFIDENCE,
            ocr_model=config.ALPR_OCR_MODEL,
        )

    def read_frame(self, frame) -> list:
        """Find and read every plate in one frame. Returns PlateDetection list."""
        height, width = frame.shape[:2]
        detections = []

        # predict() returns one result per plate the detector found.
        for result in self.alpr.predict(frame):
            if result.ocr is None or not result.ocr.text:
                continue                       # plate found but unreadable

            text = normalize_plate(result.ocr.text)

            # The OCR gives one confidence per character; use the average.
            conf = result.ocr.confidence
            confidence = statistics.mean(conf) if isinstance(conf, list) and conf \
                else float(conf or 0.0)

            # ---- Filters: is this a usable reading? ----
            if confidence < config.MIN_OCR_CONFIDENCE:
                continue
            if not (config.MIN_PLATE_LENGTH <= len(text) <= config.MAX_PLATE_LENGTH):
                continue

            box = result.detection.bounding_box
            x1, y1 = max(0, box.x1), max(0, box.y1)
            x2, y2 = min(width, box.x2), min(height, box.y2)

            # Is the plate probably cut off by the edge of the picture?
            m = config.EDGE_MARGIN
            at_edge = (x1 <= m or y1 <= m or
                       x2 >= width - 1 - m or y2 >= height - 1 - m)

            # Crop with some padding so the photo shows a bit of the car.
            pad_x, pad_y = int((x2 - x1) * 0.4), int((y2 - y1) * 1.0)
            crop = frame[max(0, y1 - pad_y):min(height, y2 + pad_y),
                         max(0, x1 - pad_x):min(width, x2 + pad_x)]
            ok, jpeg = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 90])
            if not ok:
                continue

            detections.append(PlateDetection(
                text=text,
                confidence=float(confidence),
                box=(x1, y1, x2, y2),
                photo_jpeg=jpeg.tobytes(),
                at_edge=at_edge,
            ))
        return detections
