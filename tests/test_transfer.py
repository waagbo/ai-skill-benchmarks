import gzip
import io
import json
import tarfile

import pytest

from benchkit.config import BenchError
from benchkit.transfer import MODEL, pack, unpack

# Put together here, so that this file names no version.
EXACT, SHOWN = "claude-" + "opus-9-9-20990101", "Opus" + " 9.9"


def test_results_come_back_unchanged_and_the_packed_ones_name_no_model(tmp_path):
    run = tmp_path / "results" / "20990101-x-opus-high"
    (run / "reviews").mkdir(parents=True)
    (run / "run.json").write_text(json.dumps({"requested_model": "opus", "observed": {EXACT: 3}, "effort": "high"}))
    (run / "reviews" / "reviewer-1.json").write_text(f"Written by {SHOWN}. An opusculum is something else. æøå")
    (run / "board.png").write_bytes(b"\x89PNG\xff\x00 opus")
    (run / "transcript.jsonl").write_text(json.dumps({"type": "AssistantMessage", "model": EXACT, "by": "Jane"}))
    with tarfile.open(run / "submission.tar.gz", "w:gz") as tar:
        for name, text in (("app/src/A.cs", f"// made by {EXACT}"), ("app/opus.txt", "x")):
            info = tarfile.TarInfo(name)
            info.size = len(text)
            tar.addfile(info, io.BytesIO(text.encode()))
    names = pack([run], tmp_path / "packed")
    (packed,) = (tmp_path / "packed").iterdir()
    assert set(names.values()) == {"opus", EXACT, SHOWN} and not MODEL.search(packed.name.encode())
    assert not any(MODEL.search(f.read_bytes()) for f in packed.rglob("*") if f.suffix in {".json", ".md"})
    with tarfile.open(packed / "submission.tar.gz") as tar:
        assert not any(MODEL.search(m.name.encode() + tar.extractfile(m).read()) for m in tar)
    assert not (packed / "transcript.jsonl").exists()

    (back,) = unpack(tmp_path / "packed", names, tmp_path / "back")
    assert back.name == run.name
    for name in ("run.json", "reviews/reviewer-1.json", "board.png"):
        assert (back / name).read_bytes() == (run / name).read_bytes()
    with tarfile.open(back / "submission.tar.gz") as new, tarfile.open(run / "submission.tar.gz") as old:
        assert [(m.name, new.extractfile(m).read()) for m in new] == [(m.name, old.extractfile(m).read()) for m in old]
    with pytest.raises(BenchError):
        unpack(tmp_path / "packed", names, tmp_path / "back")

    names = pack([run], tmp_path / "logs", transcripts=True, private=["jane"])
    unpack(tmp_path / "logs", names, tmp_path / "back")
    assert json.loads(gzip.decompress((back / "transcript.jsonl.gz").read_bytes())) == {"type": "AssistantMessage", "model": EXACT, "by": "[private]"}
