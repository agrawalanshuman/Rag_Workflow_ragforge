SHELL := /bin/bash
RAGCORE := crates/ragcore/Cargo.toml
PYTHON ?= python3

.PHONY: install native lint typecheck rust-test test

install:
	$(PYTHON) -m pip install -e '.[dev]'
	$(MAKE) native

native:
	maturin build -i $(PYTHON) --manifest-path $(RAGCORE) --features extension-module --out build/wheels
	$(PYTHON) -m pip install --force-reinstall --no-deps build/wheels/ragcore-*.whl

lint:
	ruff check src tests evals

typecheck:
	mypy src/ragforge

rust-test:
	cargo fmt --manifest-path $(RAGCORE) --check
	cargo clippy --manifest-path $(RAGCORE) --all-targets --locked -- -D warnings
	cargo test --manifest-path $(RAGCORE) --locked

test: lint typecheck rust-test native
	PYTHON=$(PYTHON) bash scripts/test-python.sh
