"""`forgebench generate --loop-labels`: labels only, per function, and nothing changes without the option."""
import os
import re

from forgebench.backends.loop_labels import add_loop_labels
from forgebench.cli import generate

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CONFIG = os.path.join(REPO, "designs", "configs", "modular_designs", "llm", "gpt_transformer_p1.json")
COMMITTED = os.path.join(REPO, "designs", "hls", "modular_designs", "llm", "gpt_transformer_p1", "top.cpp")


def test_labels_are_per_function_and_skip_comments():
    src = ("void f(int a[4])\n{\n    for (int i = 0; i < 4; i++) for (int j = 0; j < 4; j++) a[i] += j;\n"
           "    // for (int k = 0; k < 4; k++)\n}\n"
           "void g(\n    int a[4]\n)\n{\n    mine: for (int i = 0; i < 4; i++) {\n        for (int j = 0; j < 2; j++) a[i]++;\n    }\n}\n")
    out = add_loop_labels(src).split("\n")
    assert out[2] == "    loop_1: for (int i = 0; i < 4; i++) loop_2: for (int j = 0; j < 4; j++) a[i] += j;"
    assert out[3] == "    // for (int k = 0; k < 4; k++)"
    assert out[9] == "    mine: for (int i = 0; i < 4; i++) {"
    assert out[10] == "        loop_1: for (int j = 0; j < 2; j++) a[i]++;"


def test_generated_design_differs_only_by_labels(tmp_path):
    plain = generate(CONFIG, str(tmp_path / "plain"), data_type="fixed<32,10>")
    labeled = generate(CONFIG, str(tmp_path / "labeled"), data_type="fixed<32,10>", loop_labels=True)
    with open(COMMITTED) as f:
        committed = f.read()
    with open(os.path.join(plain, "top.cpp")) as f:
        assert f.read() == committed
    with open(os.path.join(labeled, "top.cpp")) as f:
        code = f.read()
    assert re.sub(r"loop_\d+: ", "", code) == committed
    n_for = len(re.findall(r"(?<![\w:])for\s*\(", "\n".join(ln for ln in committed.split("\n") if not ln.lstrip().startswith("//"))))
    assert len(re.findall(r"loop_\d+: for", code)) == n_for
    assert "    loop_5: for (int j = 0; j < 128; j++) {" in code
