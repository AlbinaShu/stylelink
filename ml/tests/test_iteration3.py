import unittest
from unittest.mock import patch
from uuid import uuid4

from app.outfits import create_outfits, category_limits
from app.schemas import OutfitRequest


class EqualScores:
    def encode_request(self, products, context):
        return {p.product_id:[1.,0.] for p in products}, [1.,0.]


class Iteration3Test(unittest.TestCase):
    def generate(self, counts, budget=10000):
        products=[]
        for category,count in counts.items():
            for index in range(count):
                products.append(dict(product_id=uuid4(),name=f'{category} {index}',category=category,
                    price=1000,image_url='https://example.com/x.jpg',model_key='family-a' if index<3 else f'family-{index}'))
        req=OutfitRequest(generation_id=uuid4(),context={'budget':budget},products=products,
            required_categories=list(counts),experimental_diversity=True)
        with patch('app.outfits.get_outfit_models',return_value=EqualScores()):
            result=create_outfits(req)
        return req,result

    def test_layer_complete_and_budget(self):
        counts={'top':3,'bottom':3,'shoes':3,'outerwear':3}
        _,result=self.generate(counts,4000)
        self.assertEqual(len(result.outfits),3)
        self.assertTrue(all({i.category for i in o.items}==set(counts) for o in result.outfits))
        self.assertEqual(self.generate(counts,3999)[1].outfits,[])

    def test_fallback_when_only_one_top(self):
        _,result=self.generate({'top':1,'bottom':3,'shoes':3})
        self.assertEqual(len(result.outfits),3)
        self.assertEqual(len({tuple(i.product_id for i in o.items) for o in result.outfits}),3)

    def test_verified_distinct_families_preferred_at_equal_score(self):
        req,result=self.generate({'top':6,'bottom':6,'shoes':6})
        rows={p.product_id:p for p in req.products}
        for category in ('top','bottom','shoes'):
            families={rows[i.product_id].model_key for o in result.outfits for i in o.items if i.category==category}
            self.assertEqual(len(families),3)

    def test_adaptive_limits_keep_all_small_pools_and_bound_large(self):
        from math import prod
        small={'top':list(range(4)),'bottom':list(range(22)),'shoes':list(range(17))}
        self.assertEqual(category_limits(small,list(small)),{'top':4,'bottom':22,'shoes':17})
        large={c:list(range(20)) for c in ('top','bottom','shoes','outerwear','accessory')}
        limits=category_limits(large,list(large))
        self.assertLessEqual(prod(limits.values()),32768)
        self.assertTrue(all(n>=8 for n in limits.values()))


    def test_ranked_quality_floors_preserved(self):
        class UnequalScores:
            def encode_request(self, products, context):
                return {p.product_id: [1-index/100, 0.0]
                        for index,p in enumerate(products)},[1.,0.]
        from app.outfits import create_outfits
        req,_=self.generate({'top':10,'bottom':10,'shoes':10})
        with patch('app.outfits.get_outfit_models',return_value=UnequalScores()):
            old=create_outfits(req.model_copy(update={'experimental_diversity':False}))
            new=create_outfits(req)
        self.assertEqual(len(new.outfits),3)
        self.assertTrue(all(n.score>=o.score for n,o in zip(new.outfits,old.outfits)))
