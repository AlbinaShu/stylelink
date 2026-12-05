# Tests without paid API calls

From the repository root, install the backend requirements and test dependencies
(`pytest`, `pytest-asyncio`, `aiosqlite`) into a virtual environment. Then run:

```powershell
python scripts/test_offline.py ml tests/test_single_outfit.py tests/test_distinct_outfits.py tests/test_api.py -q
python scripts/test_offline.py backend tests/test_paid_generation_pipeline.py tests/test_marketplace_providers.py tests/test_apify_reviews.py -q
```

The runner blocks external socket connections and datagrams (loopback connections
for Windows asyncio are allowed), clears paid-provider
tokens, disables ML downloads/preloading and uses mocked models. Backend tests use
an in-memory SQLite database and test credentials from `tests/conftest.py`.
BHAPI, Apify and GigaChat receive no real requests. An accidental network call
fails the test instead of consuming a quota. Do not run the local stand or a real
generation as part of this check: those deliberately use live services.

The generation tests compare one and three outfits with the same catalog fixtures:
both perform one ID search and ten card lookups, using mocks, and completed
generations do not repeat those calls. Reviews are mocked too. These checks verify
orchestration and selection rules; they do not measure real FashionCLIP quality
or the availability of live marketplace products.

## Optional live BHAPI check without Apify

`scripts/check_bhapi_outfits.py` provides a separate, explicitly paid catalog check.
It never imports a reviews provider and restricts catalog HTTP requests to
`bhapi.ru`. Install `ml/requirements.txt` as well for real model inference.

```powershell
python scripts/check_bhapi_outfits.py fetch --source-root PATH_TO_LOCAL_CREDENTIALS_REPO --pickup-point 305754
python scripts/check_bhapi_outfits.py score --hf-home PATH_TO_EXISTING_HUGGINGFACE_CACHE
```

The sample uses a Moscow pickup point, women's casual tops, jeans and sneakers,
and a budget of 15,000 RUB per outfit, without a specific user size. Fetching
stops at six usable products per category or 36 provider calls, including retries.
It refuses another fetch when a saved request exists. The scoring stage compares
one and three outfits using the same real FashionCLIP embeddings; it makes no
additional paid calls. Only marketplace image downloads are permitted, models
load from the local cache, and API calls are blocked during scoring.

Candidates, request counts and results are saved under the ignored directory
`.venv/bhapi-outfits-check/`. Re-run `score` on that cache to avoid spending more
BHAPI quota. This is a catalog and ML smoke check, not a full browser or
user-size/pickup-point integration check. Reviews and fit predictions are excluded.
