from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
APP_DIR = REPO_ROOT / "backend" / "app"
CATALOG_DATA_DIR = REPO_ROOT / "data" / "catalog"
COMPOSE_FILE = REPO_ROOT / "docker-compose.yml"

FORBIDDEN_RUNTIME_TOKENS = (
    "devismatch-data-kit",
    "expected_dev",
    "expected_test",
    "ground_truth",
    "rfq_test",
    "gold_test_manual",
    "test_synth_ood",
    "google.genai",
    "google_genai",
    "gemini_api_key",
    "gemini",
)

FORBIDDEN_RUNTIME_IMPORTS = (
    "torch",
    "transformers",
    "google.genai",
)

FORBIDDEN_OPENPYXL_PACKAGES = ("catalog", "extraction", "matching")


def test_runtime_code_never_references_expected_or_raw_workbook() -> None:
    violations: list[str] = []
    for py_file in sorted(APP_DIR.rglob("*.py")):
        rel = py_file.relative_to(APP_DIR)
        content = py_file.read_text(encoding="utf-8").lower()
        for token in FORBIDDEN_RUNTIME_TOKENS:
            if token in content:
                violations.append(f"{py_file.relative_to(REPO_ROOT)} contains {token!r}")
        if rel.parts and rel.parts[0] in FORBIDDEN_OPENPYXL_PACKAGES and "openpyxl" in content:
            violations.append(f"{py_file.relative_to(REPO_ROOT)} imports forbidden 'openpyxl'")
        for mod in FORBIDDEN_RUNTIME_IMPORTS:
            if f"import {mod}" in content or f"from {mod}" in content:
                violations.append(f"{py_file.relative_to(REPO_ROOT)} imports forbidden {mod!r}")
    assert violations == []


def test_catalog_data_dir_contains_only_runtime_catalog_artifacts() -> None:
    if not CATALOG_DATA_DIR.is_dir():
        raise AssertionError(f"Expected split catalog dir at {CATALOG_DATA_DIR}")
    actual = sorted(p.name for p in CATALOG_DATA_DIR.iterdir() if p.is_file())
    assert actual == ["aliases.csv", "catalog.csv", "customers.csv", "manifest.json"]


def test_docker_compose_does_not_mount_ground_truth_or_raw_workbook() -> None:
    content = COMPOSE_FILE.read_text(encoding="utf-8")
    assert "./data/catalog:/data/catalog:ro" in content
    for line in content.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        assert "data-prep" not in stripped
        assert "ground_truth" not in stripped
        assert "expected" not in stripped.lower()
        assert "rfq_test" not in stripped
        assert "gold_test_manual" not in stripped
        assert "gemini" not in stripped.lower()


def test_eval_runner_never_reads_ground_truth() -> None:
    runner = (REPO_ROOT / "evaluation" / "run_eval.py").read_text(encoding="utf-8").lower()
    assert "ground_truth" not in runner
    assert "expected_" not in runner


def test_frontend_never_references_ground_truth_or_holdout() -> None:
    fe_src = REPO_ROOT / "frontend" / "src"
    if not fe_src.is_dir():
        return
    violations: list[str] = []
    for path in sorted(fe_src.rglob("*")):
        if not path.is_file():
            continue
        content = path.read_text(encoding="utf-8").lower()
        for token in FORBIDDEN_RUNTIME_TOKENS:
            if token in content:
                violations.append(f"{path.relative_to(REPO_ROOT)} contains {token!r}")
    assert violations == []
