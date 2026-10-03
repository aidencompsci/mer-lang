parse:
	PYTHONPATH=. uv run src/parse.py $(filter-out $@,$(MAKECMDGOALS))

grammar:
	PYTHONPATH=. uv run src/grammar.py


test:
	PYTHONPATH=. uv run tests/parse_all_examples.py

# catch-all: silently accept the extra argument "target" (file.x)
%:
	@:
