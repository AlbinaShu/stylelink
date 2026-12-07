import unittest
from unittest.mock import patch
from uuid import uuid4

from app.outfits import create_outfits
from app.schemas import OutfitRequest


class Models:
    def encode_request(self, products, context):
        return {
            p.product_id: [1.0, 0.0] if p.name.endswith('0') else [0.8, 0.6]
            for p in products
        }, [1.0, 0.0]


class DistinctOutfitsTest(unittest.TestCase):
    def generate(self, counts, budget=5000, required=True):
        products = [
            dict(product_id=uuid4(), name=f'{category} {i}', category=category,
                 price=1000, image_url='https://example.com/item.jpg')
            for category, count in counts.items() for i in range(count)
        ]
        request = OutfitRequest(
            generation_id=uuid4(), context={'budget': budget}, products=products,
            required_categories=list(counts) if required else None)
        with patch('app.outfits.get_outfit_models', return_value=Models()) as models:
            result = create_outfits(request)
        if result.outfits:
            models.assert_called_once()
        ids = [item.product_id for outfit in result.outfits for item in outfit.items]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual([o.rank for o in result.outfits], list(range(1, len(result.outfits) + 1)))
        for outfit in result.outfits:
            self.assertLessEqual(len(outfit.items) * 1000, budget)
            if required:
                self.assertEqual({i.category for i in outfit.items}, set(counts))
        return result

    def test_three_outfits_use_different_products_beyond_top_three_combinations(self):
        self.assertEqual(len(self.generate({'top': 4, 'bottom': 4, 'shoes': 4}).outfits), 3)

    def test_scarce_category_returns_two_without_reusing_products(self):
        self.assertEqual(len(self.generate({'top': 4, 'bottom': 2}).outfits), 2)

    def test_budget_applies_to_each_outfit(self):
        self.assertEqual(len(self.generate({'top': 3, 'bottom': 3}, budget=2000).outfits), 3)
        self.assertEqual(self.generate({'top': 3, 'bottom': 3}, budget=1999).outfits, [])

    def test_missing_category_returns_empty(self):
        self.assertEqual(self.generate({'top': 3, 'bottom': 0}).outfits, [])

    def test_legacy_compositions_do_not_repeat_shoes_or_accessories(self):
        result = self.generate({'top': 3, 'bottom': 3, 'shoes': 3, 'accessory': 3}, required=False)
        self.assertEqual(len(result.outfits), 3)

    def test_dress_composition(self):
        self.assertEqual(len(self.generate({'dress': 3, 'shoes': 3}, required=False).outfits), 3)
