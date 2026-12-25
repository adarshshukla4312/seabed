PYTHON := .venv/bin/python
PYTEST := $(PYTHON) -m pytest

.PHONY: setup audio test bench-dry-run bench analyze dashboard studio record-demo record-ab-gifs version-status version-log version-bump

setup:
	uv venv .venv --python 3.12
	uv pip install --python .venv/bin/python -e ".[dev]"
	uv pip install --python .venv/bin/python moonshine-voice || uv pip install --python .venv/bin/python faster-whisper

audio:
	$(PYTHON) -m benchmark.generate_audio

test:
	$(PYTEST) -v

bench-dry-run:
	$(PYTHON) -m benchmark.harness --mode dry-run --output-dir results/dry_run
	$(PYTHON) -m benchmark.analyze --input-dir results/dry_run

bench:
	$(PYTHON) -m benchmark.harness --mode live --provider $${CUA_PROVIDER:-groq} --output-dir results/live
	$(PYTHON) -m benchmark.analyze --input-dir results/live

tradeoffs:
	$(PYTHON) -m benchmark.harness --tradeoffs --output-dir results/live

analyze:
	$(PYTHON) -m benchmark.analyze --input-dir results/live

dashboard:
	$(PYTHON) -m demo.web_dashboard

studio:
	$(PYTHON) -m demo.ab_studio

record-demo:
	$(PYTHON) -m demo.record_demo

record-ab-gifs:
	$(PYTHON) -m demo.record_ab_gifs

version-status:
	$(PYTHON) -m src.versioning status

version-log:
	$(PYTHON) -m src.versioning log

version-bump:
	$(PYTHON) -m src.versioning bump --part $(or $(PART),minor) --message "$(or $(MSG),incremental snapshot)" $(if $(METRICS),--metrics $(METRICS),)
