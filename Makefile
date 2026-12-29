GO ?= go
EXE := $(shell $(GO) env GOEXE)

.PHONY: build test check release
build:
	CGO_ENABLED=0 $(GO) build -trimpath -ldflags="-s -w" -o build/llm-hud$(EXE) ./cmd/llm-hud

test:
	$(GO) test ./...

check: build test
	$(GO) vet ./...
	sh -n install.sh
	python3 -B scripts/test_upgrade.py

release:
	sh scripts/build_release.sh
