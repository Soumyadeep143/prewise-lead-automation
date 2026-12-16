PYTHON ?= python3
export PYTHONPATH := src

.PHONY: install test demo eval api clean
install:
	$(PYTHON) -m pip install -r requirements.txt

test:
	$(PYTHON) -m pytest

demo:            ## run one hot, one warm, one cold and one adversarial lead end to end
	$(PYTHON) -m leadflow.cli demo

eval:            ## full harness: 37 labelled leads, both prompt packs, writes eval/results.json
	$(PYTHON) -m eval.run_eval

api:
	$(PYTHON) -m leadflow.api

clean:
	rm -f data/leadflow.db eval/results.json
	find . -name __pycache__ -type d -exec rm -rf {} +
