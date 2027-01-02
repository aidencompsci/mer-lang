parse:
	PYTHONPATH=. uv run src/cli_parsing.py $(filter-out $@,$(MAKECMDGOALS))

test:
	PYTHONPATH=. uv run tests/parse_all_examples.py


grammar-print:
	PYTHONPATH=. uv run src/cli_grammar.py print

test-grammar:
	PYTHONPATH=. uv run src/cli_grammar.py

compile:
	PYTHONPATH=. uv run src/cli_codegen.py $(filter-out $@,$(MAKECMDGOALS))

test-compile:
	PYTHONPATH=. uv run tests/compile_all_examples.py

test-infer:
	PYTHONPATH=. uv run tests/infer_all_examples.py

test-positions:
	PYTHONPATH=. uv run tests/positions_test.py

test-lsp:
	PYTHONPATH=. uv run tests/lsp_queries_test.py

test-run:
	PYTHONPATH=. uv run tests/compile_all_examples.py run

target:
	PYTHONPATH=. uv run src/cli_targets.py $(filter-out $@,$(MAKECMDGOALS))

target-run:
	PYTHONPATH=. uv run src/cli_targets.py $(filter-out $@,$(MAKECMDGOALS)) run

test-targets:
	PYTHONPATH=. uv run tests/conformance_all.py

test-golden:
	PYTHONPATH=. uv run tests/compile_all_examples.py golden

update-golden:
	PYTHONPATH=. uv run tests/compile_all_examples.py update-golden

run:
	PYTHONPATH=. uv run src/cli_codegen.py $(filter-out $@,$(MAKECMDGOALS)) run

# catch-all: silently accept the extra argument "target" (file.x)
%:
	@:
