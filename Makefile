PY=.venv/bin/python

test:
	EMBED_MODEL=hash BOT_MODE=off $(PY) -m pytest -q tests

run:
	BOT_MODE=$${BOT_MODE:-off} .venv/bin/uvicorn app.main:app --reload --port 8000

train:
	$(PY) -m ml.train
