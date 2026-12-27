.PHONY: test demo run mcp docker-build clean

PYTHON ?= python3

test:
	$(PYTHON) -m unittest discover -s tests -v

demo:
	PYTHONPATH=. $(PYTHON) scripts/demo.py

run:
	uvicorn src.api.app:app --host 0.0.0.0 --port 8000 --reload

mcp:
	$(PYTHON) -m src.mcp_server.server

docker-build:
	docker build -t ensis-agentic-platform:latest .

clean:
	find . -type d -name "__pycache__" -exec rm -rf {} +
	rm -f data/*.db data/*.db-shm data/*.db-wal
