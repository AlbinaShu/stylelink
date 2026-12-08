from decimal import Decimal, ROUND_FLOOR, ROUND_CEILING

MIN_CANDIDATES = 1


class BudgetAllocator:
    def __init__(self, total, categories, mode="fixed"):
        if mode not in {"fixed", "adaptive"}:
            raise ValueError("Unknown budget strategy")
        self.mode = mode
        self.categories = list(dict.fromkeys(categories))
        self.caps = {}
        if total is not None and self.categories:
            cents = int((Decimal(str(total)) * 100).to_integral_value(rounding=ROUND_FLOOR))
            if cents < 0:
                raise ValueError("Negative budget")
            share, remainder = divmod(cents, len(self.categories))
            self.caps = {c: share + int(i < remainder)
                         for i, c in enumerate(self.categories)}

    def limit(self, category):
        return self.caps[category] / 100 if category in self.caps else None

    def allows(self, category, price):
        limit = self.limit(category)
        return limit is None or Decimal(str(price)) <= Decimal(str(limit))

    def redistribute(self, accepted, eligible=None):
        if self.mode != "adaptive" or not self.caps:
            return []
        needy = [c for c in self.categories if len(accepted[c]) < MIN_CANDIDATES]
        if eligible is not None:
            needy = [c for c in needy if c in eligible]
        if not needy:
            return []
        transfers = []
        for donor in self.categories:
            if len(accepted[donor]) < MIN_CANDIDATES:
                continue
            prices = sorted(int((Decimal(str(p["price"])) * 100)
                                .to_integral_value(rounding=ROUND_CEILING))
                            for p in accepted[donor].values()
                            if self.allows(donor, p["price"]))
            if len(prices) < MIN_CANDIDATES:
                continue
            reserve = max(0, self.caps[donor] - prices[MIN_CANDIDATES - 1])
            share, remainder = divmod((reserve + 1) // 2, len(needy))
            for i, recipient in enumerate(needy):
                amount = share + int(i < remainder)
                if amount:
                    self.caps[donor] -= amount
                    self.caps[recipient] += amount
                    transfers.append((donor, recipient, amount / 100))
        return transfers


    @staticmethod
    def _cents(price):
        return int((Decimal(str(price)) * 100).to_integral_value(rounding=ROUND_CEILING))

    def donor_reserves(self, accepted):
        return {
            c: max(0, self.caps[c] - min(self._cents(p["price"]) for p in accepted[c].values()))
            for c in self.caps if accepted[c]
        }

    def probe_limit(self, category, accepted):
        if self.mode != "adaptive" or category not in self.caps or accepted[category]:
            return None
        reserve = sum(self.donor_reserves(accepted).values())
        return (self.caps[category] + reserve) / 100 if reserve else None

    def redistribute_targeted(self, accepted, over_cap):
        """Fund observed, fully coverable deficits; keep a verified item per donor."""
        if self.mode != "adaptive" or not self.caps:
            return []
        deficits = sorted(
            (min(self._cents(p["price"]) for p in over_cap[c].values()) - self.caps[c], i, c)
            for i, c in enumerate(self.categories) if not accepted[c] and over_cap[c]
        )
        transfers = []
        for need, _, recipient in deficits:
            reserves = self.donor_reserves(accepted)
            if need <= 0 or sum(reserves.values()) < need:
                continue
            for donor, available in reserves.items():
                amount = min(need, available)
                if amount:
                    self.caps[donor] -= amount
                    self.caps[recipient] += amount
                    transfers.append((donor, recipient, amount / 100))
                    need -= amount
                if not need:
                    break
        return transfers
