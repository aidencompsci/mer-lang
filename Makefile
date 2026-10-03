parse:
	uv run src/parse.py $(filter-out $@,$(MAKECMDGOALS))

grammar:
	uv run src/grammar.py

# catch-all: silently accept the extra argument "target" (file.x)
%:
	@:
