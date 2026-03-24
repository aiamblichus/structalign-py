.PHONY: help test demo build clean version release-patch release-minor release-major publish-testpypi publish-pypi

help:
	@echo "Available targets:"
	@echo "  make test            - Run test suite"
	@echo "  make demo            - Run demo script"
	@echo "  make build           - Build sdist and wheel"
	@echo "  make clean           - Remove build artifacts"
	@echo "  make version         - Show current version"
	@echo "  make release-patch   - Bump patch version (SemVer)"
	@echo "  make release-minor   - Bump minor version (SemVer)"
	@echo "  make release-major   - Bump major version (SemVer)"
	@echo "  make publish-testpypi - Publish to TestPyPI (requires UV_PUBLISH_TOKEN)"
	@echo "  make publish-pypi    - Publish to PyPI (requires UV_PUBLISH_TOKEN)"

test:
	uv run pytest -q

demo:
	uv run python main.py

build:
	uv build

clean:
	rm -rf dist/

version:
	uv version --short

release-patch:
	uv version --bump patch

release-minor:
	uv version --bump minor

release-major:
	uv version --bump major

publish-testpypi:
	@test -n "$(UV_PUBLISH_TOKEN)" || (echo "UV_PUBLISH_TOKEN is required"; exit 1)
	uv publish --index testpypi --token "$$UV_PUBLISH_TOKEN"

publish-pypi:
	@test -n "$(UV_PUBLISH_TOKEN)" || (echo "UV_PUBLISH_TOKEN is required"; exit 1)
	uv publish --index pypi --token "$$UV_PUBLISH_TOKEN"
