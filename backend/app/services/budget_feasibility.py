"""Search bounds are not hard allocations; retain all accepted candidates."""
from decimal import Decimal

def bounds(total, accepted):
    if total is None:
        return dict.fromkeys(accepted)
    total = Decimal(str(total))
    minima = {c: min((Decimal(str(p["price"])) for p in items.values()), default=None)
              for c, items in accepted.items()}
    missing = [c for c, v in minima.items() if v is None]
    residual = total - sum(v for v in minima.values() if v is not None)
    if missing:
        # Equal provisional shares for multiple missing categories.
        share = max(Decimal(0), residual / len(missing))
        return {c: float(share if c in missing else max(Decimal(0), minima[c] + min(residual, Decimal(0)))) for c in minima}
    if residual < 0:
        # Seek a cheaper candidate; allow partial deficit reductions.
        return {c: float(max(Decimal(0), minima[c] - min(-residual, minima[c] / 2))) for c in minima}
    return {c: float(minima[c] + residual) for c in minima}
