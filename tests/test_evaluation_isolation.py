import pytest

from evaluation.isolated import require_clean_directory


def test_chroma_evaluation_rejects_legacy_dotenv(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    require_clean_directory()
    (tmp_path / ".env").write_text("SYNTHETIC_VALUE=example\n")
    with pytest.raises(RuntimeError, match="evaluation.isolated"):
        require_clean_directory()
