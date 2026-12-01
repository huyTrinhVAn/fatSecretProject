"""Hash of the agent's code, stamped on every eval result.

The CI gate compares it with the current code: if prompts, tools or guardrails changed
since the last eval, the saved scores no longer describe the code, and the gate fails
until the eval is re-run locally and the new results are committed.

Line endings are normalised, so a Windows checkout (CRLF) and the Linux CI runner (LF)
give the same hash.
"""

import hashlib
from pathlib import Path

CODE_DIR = Path("nutriguard")


def code_hash(root: Path = CODE_DIR) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*.py")):
        if "__pycache__" in p.parts:
            continue
        h.update(p.relative_to(root).as_posix().encode())
        h.update(b"\0")
        h.update(p.read_bytes().replace(b"\r\n", b"\n"))
        h.update(b"\0")
    return h.hexdigest()[:16]
