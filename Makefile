parse:
	uv run src/parse.py $(filter-out $@,$(MAKECMDGOALS))

# catch-all: silently accept the extra argument "target" (file.x)
%:
	@:
