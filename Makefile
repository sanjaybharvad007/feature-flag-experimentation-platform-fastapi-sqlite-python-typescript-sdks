.PHONY: install test typecheck serve vectors experiments report

install:
	pip install -r requirements.txt

test:              ## Python tests (they also run the TypeScript tests through Node when it is installed)
	python -m pytest -q
	cd sdk/typescript && node --test test/*.test.ts

typecheck:         ## needs `npm install` in sdk/typescript first
	cd sdk/typescript && npx tsc --noEmit

serve:
	FLAGD_DB=flags.sqlite uvicorn flagd.api:app_from_env --factory --port 8000

vectors:           ## regenerate the cases the TypeScript tests check themselves against
	python -m flagd.vectors 200 > sdk/typescript/test/vectors.json

experiments:
	python experiments/run_all.py

report:
	python scripts/report.py
