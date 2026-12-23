import json

from localcut.speech_cache import model_status


def model(root):
    root.mkdir()
    for name in ("config.json", "tokenizer_config.json", "vocab.json"):
        (root / name).write_text('{"x":1}')
    (root / "merges.txt").write_text("a b")


def tensor(path, name):
    header = json.dumps({name: {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]}}).encode()
    path.write_bytes(len(header).to_bytes(8, "little") + header + bytes(4))


def test_missing_config_only_truncated_and_ready(tmp_path):
    root = tmp_path / "model"
    assert model_status(str(root)) == "missing"
    model(root)
    assert model_status(str(root)) == "incomplete"
    weight = root / "model.safetensors"
    tensor(weight, "a")
    assert model_status(str(root)) == "ready"
    weight.write_bytes(weight.read_bytes()[:-1])
    assert model_status(str(root)) == "incomplete"
    tensor(weight, "a")
    (root / "vocab.json").unlink()
    assert model_status(str(root)) == "incomplete"


def test_missing_shard_and_wrong_tensor(tmp_path):
    root = tmp_path / "model"
    model(root)
    index = root / "model.safetensors.index.json"
    index.write_text(json.dumps({"weight_map": {"a": "1.safetensors", "b": "2.safetensors"}}))
    tensor(root / "1.safetensors", "a")
    assert model_status(str(root)) == "incomplete"
    tensor(root / "2.safetensors", "wrong")
    assert model_status(str(root)) == "incomplete"
    tensor(root / "2.safetensors", "b")
    assert model_status(str(root)) == "ready"
    index.unlink()
    assert model_status(str(root)) == "incomplete"
