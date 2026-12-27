UV=uv

test-telegram:
	@echo "Running telegram connection test..."
	$(UV) run --env-file .env hunter.py --test-telegram