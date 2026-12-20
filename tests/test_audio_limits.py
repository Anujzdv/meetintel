import subprocess
import wave

import pytest

from utils.audio_processor import convert_to_wav


def test_oversized_decoded_audio_is_rejected(tmp_path, monkeypatch):
    output = tmp_path / "normalized.wav"

    def decode(command, **kwargs):
        assert command[command.index("-t") + 1] == "3601"
        assert kwargs["timeout"] == 300
        with wave.open(str(output), "wb") as audio:
            audio.setparams((1, 2, 1, 0, "NONE", "not compressed"))
            audio.writeframes(b"\x00\x00" * 3601)

    monkeypatch.setattr(subprocess, "run", decode)
    with pytest.raises(ValueError, match="60 minutes"):
        convert_to_wav(str(tmp_path / "recording.wav"), output)
