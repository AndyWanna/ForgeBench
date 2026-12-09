"""Optional loop labels for the generated top.cpp (config key "loop_labels": true, or `forgebench generate --loop-labels`).

The generators emit unlabeled loops, and their loop pragmas come from the JSON config. A tool that adds directives from
outside the source (a Tcl `set_directive_unroll` / `set_directive_pipeline`, e.g. through HLSFactory's OptDSL) has to name the
loop as `function/label`, and Vitis HLS 2024.1 does not accept its own automatic names (VITIS_LOOP_<line>_<n>) there. With the
option on, every `for` loop gets the label `loop_<n>`, numbered from 1 in source order within its function, on the line of the
loop (line numbers do not change). It is off by default, so designs generated without it are unchanged.
"""
import re

_FUNC = re.compile(r"^[A-Za-z_][\w:<>,\*&\s]*?\b(\w+)\s*\($|^[A-Za-z_][\w:<>,\*&\s]*?\b(\w+)\s*\(.*[^;]\s*$")
_FOR = re.compile(r"(?<![\w:])for\s*\(")


def add_loop_labels(code):
    out, n, in_block_comment = [], 0, False
    for line in code.split("\n"):
        stripped = line.lstrip()
        if in_block_comment:
            in_block_comment = "*/" not in line
            out.append(line)
            continue
        if stripped.startswith("/*") and "*/" not in stripped:
            in_block_comment = True
            out.append(line)
            continue
        if stripped.startswith(("//", "#")):
            out.append(line)
            continue
        if line[:1] not in (" ", "\t", "}", "{", "") and _FUNC.match(line):
            n = 0                                         # a function definition starts: labels are per function
            out.append(line)
            continue
        code_part, sep, comment = line.partition("//")

        def label(m):
            nonlocal n
            if re.search(r"\w\s*:\s*$", code_part[:m.start()]):   # already labeled
                return m.group(0)
            n += 1
            return f"loop_{n}: {m.group(0)}"
        out.append(_FOR.sub(label, code_part) + sep + comment)
    return "\n".join(out)
