UV=uv

test-telegram:
	@echo "Running telegram connection test..."
	$(UV) run --env-file .env hunter.py --test-telegram

test-hetzner-availability:
	@echo "Running Hetzner availability test..."
	$(UV) run --env-file .env hunter.py --once

IMAGE=hetzner-hunter
ARGS=--provision

.PHONY: test-telegram test-hetzner-availability docker-build docker-run

docker-build:
	docker build -t $(IMAGE) .

# Read-only by default. To enable billable creation: make docker-run ARGS=--provision
# The project directory is mounted so host and container share the lock and order marker.
# uv loads .env inside the container: docker's own --env-file keeps quotes and comments.
docker-run: docker-build
	docker run -d --rm -it --name $(IMAGE) \
		--user "$$(id -u):$$(id -g)" \
		-e UV_ENV_FILE=/data/.env \
		-v "$(CURDIR):/data" \
		$(IMAGE) $(ARGS)

docker-stop:
	docker stop $(IMAGE) || true