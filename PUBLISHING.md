# Publishing Guide (PyPI)

This project follows **Semantic Versioning** and uses **uv** for versioning, build, and publish.

You can run the same workflow via `make` shortcuts (see `Makefile`), e.g. `make test`, `make release-patch`, `make build`, `make publish-pypi`.

## 1) Prepare release

```bash
# run tests
uv run pytest -q

# optional: quick demo sanity check
uv run python main.py
```

## 2) Bump version (SemVer)

Choose one:

```bash
uv version --bump patch   # 0.1.0 -> 0.1.1
uv version --bump minor   # 0.1.0 -> 0.2.0
uv version --bump major   # 0.1.0 -> 1.0.0
```

Check new version:

```bash
uv version --short
```

## 3) Build artifacts

```bash
uv build
```

This creates:
- `dist/*.whl`
- `dist/*.tar.gz`

## 4) Publish

### TestPyPI (recommended first)

```bash
uv publish --index testpypi --token "$UV_PUBLISH_TOKEN"
```

### PyPI

```bash
uv publish --index pypi --token "$UV_PUBLISH_TOKEN"
```

`UV_PUBLISH_TOKEN` should be a PyPI API token (format: `pypi-...`).

## 5) Git release metadata

```bash
VERSION="$(uv version --short)"
git add pyproject.toml uv.lock CHANGELOG.md
git commit -m "chore(release): v${VERSION}"
git tag "v${VERSION}"
git push && git push --tags
```

---

## Automated publishing via GitHub Actions

A workflow is included at `.github/workflows/publish.yml`:

- Push tag `v*.*.*` => test, build, publish to **PyPI** (trusted publishing)
- Manual dispatch => choose **testpypi** or **pypi**

To use trusted publishing, configure this repository as a trusted publisher in:
- PyPI project settings (for `pypi` environment)
- TestPyPI project settings (for `testpypi` environment)
