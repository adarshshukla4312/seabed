PYTHON := .venv/bin/python
PYTEST := $(PYTHON) -m pytest

.PHONY: setup audio test bench-dry-run bench analyze dashboard record-demo ab-studio record-ab-gifs version-status version-log version-bump

setup:
	uv venv .venv
	uv pip install --python .venv/bin/python -e ".[dev]"
	uv pip install --python .venv/bin/python -e ".[stt]"

audio:
	$(PYTHON) -m benchmark.generate_audio

test:
	$(PYTHON) -m unittest tests.test_root_causes_regression -q

bench-dry-run:
	$(PYTHON) -m benchmark.harness --mode dry-run --output-dir results/dry_run
	$(PYTHON) -m benchmark.analyze --input-dir results/dry_run

bench:
	$(PYTHON) -m benchmark.harness --mode live --provider $${CUA_PROVIDER:-gemini} --output-dir results/live
	$(PYTHON) -m benchmark.analyze --input-dir results/live

tradeoffs:
	$(PYTHON) -m benchmark.harness --tradeoffs --output-dir results/live

analyze:
	$(PYTHON) -m benchmark.analyze --input-dir results/live

dashboard:
	$(PYTHON) -m demo.web_dashboard

record-demo:
	$(PYTHON) -m demo.record_demo

ab-studio:
	$(PYTHON) -m demo.ab_studio

record-ab-gifs:
	$(PYTHON) -m demo.record_ab_gifs

version-status:
	$(PYTHON) -m src.versioning status

version-log:
	$(PYTHON) -m src.versioning log

version-bump:
	$(PYTHON) -m src.versioning bump --part $(or $(PART),minor) --message "$(or $(MSG),incremental snapshot)" $(if $(METRICS),--metrics $(METRICS),)
