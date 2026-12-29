# Contributing

```bash
pip install -e ".[service,model,dev]"
docker run -d -p 5432:5432 -e POSTGRES_PASSWORD=postgres postgres:16
docker run -d -p 6379:6379 redis:7
export CRASH_DEDUPE_TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/postgres
export CRASH_DEDUPE_TEST_REDIS_URL=redis://localhost:6379/0
pytest && ruff check . && ruff format --check . && mypy
```

Without the two variables, the tests that need a server are skipped. The tests make their own
database and remove it afterwards.

For the web page: `cd ui && npm ci && npm run dev`, with `crash-dedupe serve` running on port 8000.

- **Wrong grouping?** Open an issue with both traces and say if they are the same bug. Remove
  anything private first. The output of `crash-dedupe compare a.txt b.txt` helps.
- **A new language** needs a parser in `src/crash_dedupe/parse/` and a branch in
  `normalize.frame_key`. Please add a real trace as a test.
- **A change to normalisation** gives existing traces new fingerprints. Raise
  `FINGERPRINT_VERSION` in the same commit.
- **A change to `features.py`** needs a retrained model. The tests fail until the model matches.
