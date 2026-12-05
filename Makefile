PYTHON ?= $(if $(wildcard .venv/Scripts/python.exe),.venv\Scripts\python.exe,python)
BUILD_MODE ?= onedir
SIGN_FLAGS ?=

.PHONY: all help install-tools build build-onefile verify verify-static sign sign-dry-run verify-signatures release test clean

all: build

help:
	@echo Targets:
	@echo   make install-tools   Install PyInstaller build dependency into .venv
	@echo   make build           Build Win64 executables (BUILD_MODE=$(BUILD_MODE))
	@echo   make build-onefile   Build standalone single-file Win64 executables
	@echo   make verify          Verify PE32+ AMD64 headers and run CLI smoke tests
	@echo   make verify-static   Verify PE32+ AMD64 headers and bundled files only
	@echo   make sign            Authenticode-sign .exe and unsigned _internal .pyd/.dll files
	@echo   make sign-dry-run    Show files and signtool configuration without signing
	@echo   make verify-signatures Check Authenticode signatures on built binaries
	@echo   make release         Build and Authenticode-sign Win64 binaries
	@echo   make test            Run pytest unit tests
	@echo   make clean           Remove build/ and dist/ artifacts

install-tools:
	$(PYTHON) scripts\build_win64.py install-tools

build:
	$(PYTHON) scripts\build_win64.py build --mode $(BUILD_MODE)

build-onefile:
	$(PYTHON) scripts\build_win64.py build --mode onefile

verify:
	$(PYTHON) scripts\build_win64.py verify --mode $(BUILD_MODE)

verify-static:
	$(PYTHON) scripts\build_win64.py verify --mode $(BUILD_MODE) --static-only

sign:
	$(PYTHON) scripts\build_win64.py sign --mode $(BUILD_MODE) $(SIGN_FLAGS)

sign-dry-run:
	$(PYTHON) scripts\build_win64.py sign --mode $(BUILD_MODE) --dry-run $(SIGN_FLAGS)

verify-signatures:
	$(PYTHON) scripts\build_win64.py verify-signatures --mode $(BUILD_MODE)

release: build sign

test:
	$(PYTHON) -m pytest

clean:
	$(PYTHON) scripts\build_win64.py clean
