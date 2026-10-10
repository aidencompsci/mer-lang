parse:
	PYTHONPATH=. uv run src/cli_parsing.py $(filter-out $@,$(MAKECMDGOALS))

test:
	PYTHONPATH=. uv run tests/parse_all_examples.py


grammar-print:
	PYTHONPATH=. uv run src/cli_grammar.py print

test-grammar:
	PYTHONPATH=. uv run src/cli_grammar.py

# catch-all: silently accept the extra argument "target" (file.x)
%:
	@:
