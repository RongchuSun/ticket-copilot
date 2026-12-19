.PHONY: setup data up down dev ui mcp test lint eval eval-retrieval demo record ingest
UV ?= uv
RUN = $(UV) run --frozen
setup:
	$(UV) sync --frozen
	$(RUN) python -m scripts.setup
data:
	$(RUN) python -m data.generate
ingest:
	$(RUN) python -m src.ingest.build
up:
	docker compose up --build -d --wait
down:
	docker compose down
dev:
	$(RUN) uvicorn src.api.main:app --host 127.0.0.1 --port 8000
ui:
	$(RUN) streamlit run src/ui/app.py --server.address 127.0.0.1
mcp:
	MCP_TRANSPORT=http $(RUN) python -m src.tools.server
test:
	$(RUN) pytest -q
lint:
	$(RUN) ruff check .
eval:
	$(RUN) pytest -q
	$(RUN) python -m eval.runner
eval-retrieval:
	$(RUN) python -m eval.runner --retrieval-only
demo:
	$(RUN) python -m scripts.demo
record:
	$(RUN) python -m scripts.record_demo
video:
	$(UV) run --frozen --with imageio-ffmpeg==0.6.0 python -m scripts.render_recording

live-check:
	$(RUN) python -m scripts.live_check
eval-hkust:
	$(RUN) python -m eval.runner --provider hkust --judge hkust --modes D --concurrency 3 --output eval/hkust/report.json
eval-challenge:
	$(RUN) python -m eval.runner --cases eval/challenge.json --modes D --output eval/challenge_offline/report.json
dev-hkust:
	LLM_PROVIDER=hkust $(RUN) uvicorn src.api.main:app --host 127.0.0.1 --port 8000
