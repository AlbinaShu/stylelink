import json
import os
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4
from unittest.mock import patch

from app.outfits import create_outfits
from app.schemas import OutfitRequest


class OfficeTraceTest(unittest.TestCase):
    def test_trace_preserves_outfits_and_records_all_ranked_products(self):
        with tempfile.TemporaryDirectory() as directory:
            self.check_ranking(Path(directory))

    def test_trace_empty_request_has_explicit_reason(self):
        with tempfile.TemporaryDirectory() as directory:
            self.check_empty(Path(directory))

    def check_ranking(self, tmp_path):
        products = [dict(product_id=uuid4(), name=f"{category} {index}", category=category,
                     price=1000, image_url="https://example.invalid/image.jpg")
                for category in ("top", "bottom", "shoes") for index in range(10)]
        request = OutfitRequest(generation_id=uuid4(), context={"budget": 5000}, products=products)

        class Models:
            def encode_request(self, items, _context):
                return {item.product_id: [1.0, 0.0] for item in items if item.name != "top 9"}, [1.0, 0.0]

        with patch("app.outfits.get_outfit_models", return_value=Models()), patch.dict(os.environ, {"STYLELINK_OFFICE_ML_TRACE_DIR": ""}):
            baseline = create_outfits(request)
            os.environ["STYLELINK_OFFICE_ML_TRACE_DIR"] = str(tmp_path)
            traced = create_outfits(request)
        assert traced == baseline
        data = json.loads((tmp_path / f"{request.generation_id}.json").read_text(encoding="utf-8"))
        assert len(data["products"]) == len(products)
        assert {row["reason"] for row in data["products"]} == {"selected_for_combinations", "category_limit", "vector_unavailable"}
        assert len(data["ranked_combinations"]) == 8**3
        assert sum(isinstance(row["selection"], int) for row in data["ranked_combinations"]) == len(traced.outfits)
        assert data["outfits"] == [outfit.model_dump(mode="json") for outfit in traced.outfits]


    def check_empty(self, tmp_path):
        request = OutfitRequest(generation_id=uuid4(), context={"budget": 5000}, products=[
            dict(product_id=uuid4(), name="top", category="top", price=1000, image_url="https://example.invalid/image.jpg")])
        with patch.dict(os.environ, {"STYLELINK_OFFICE_ML_TRACE_DIR": str(tmp_path)}):
            assert create_outfits(request).outfits == []
        data = json.loads((tmp_path / f"{request.generation_id}.json").read_text(encoding="utf-8"))
        assert data["reason"] == "missing_required_category"
        assert data["products"][0]["score"] is None
