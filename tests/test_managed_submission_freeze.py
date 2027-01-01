"""Development-only regression for the successful dual-solver submit boundary.

See docs/managed-submission-freeze.md. Never import or invoke this from a host.
"""
import ast
import hashlib
from pathlib import Path

import pytest


# Pin only the listed submit code. Unrelated research changes may share a file.
PINS = {
    "scripts/managed_stdio.py": (
        "",
        "559333cf1466951b1aaac4d65b34e23580ff6b69ff726dfbc3001a46cf005066",
    ),
    "server/managed_workflow.py": (
        "create.workflow_status create.workflow_run Service.call Service.work Service.dispatch Enrollment.claim Enrollment.check_binding enrolled",
        "1f26dafe24b13050727a956833e591dcaa2054b8bab78e77f0b5d55c3781b1f7",
    ),
    "server/standalone.py": (
        "exclusive",
        "f5823577d2572a706c8cb407b39a62d5bbc58eed8dc3c9648199bbc46ca9578b",
    ),
    "server/local_cases.py": (
        "FOUR_HOURS_NS claim Watch supervise execute run",
        "460f8562ca8233ab5f3e3d986f1a58a6f1b78efb47cc0ca3362de93f36346b6e",
    ),
    "server/managed_job.py": (
        "arm admit_reader verify_reader",
        "b5067a2eeb8591acb755a35589c0db0530ac351a0e1839e5d5266959a096346e",
    ),
    "server/windows_job.py": (
        "OwnedJob create_in_job",
        "1f7edb57e8370c39216752d79c339cdd130484882561ea1875b55ee2d2815289",
    ),
    "server/clinic_guard.py": (
        "Guard child",
        "1c43653871f67a20e4aa5076087432e41407e6ae9d8c22d7a70092bc54c71baf",
    ),
    "server/case_revision.py": (
        "RemainingWatch perform run",
        "2b3848157146bc7dde105baac0f755f59e2f553386263972d08f91e44426ff45",
    ),
}


def section(source, names):
    if not names:
        return source
    root = ast.parse(source)
    lines = source.splitlines(keepends=True)
    parts = []
    for name in names.split():
        node = root
        for attr in name.split("."):
            node, = [n for n in node.body if getattr(n, "name", None) == attr or (
                isinstance(n, ast.Assign) and any(getattr(t, "id", None) == attr for t in n.targets)
            )]
        start = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
        parts.extend(lines[start-1:node.end_lineno])
    return "".join(parts)


@pytest.mark.parametrize("filename", PINS)
def test_managed_submission_freeze(filename):
    names, expected = PINS[filename]
    # Universal newlines keep a Windows checkout equivalent to the Git source.
    source = (Path(__file__).resolve().parents[1] / filename).read_text(encoding="utf-8")
    actual = hashlib.sha256(section(source, names).encode()).hexdigest()
    assert actual == expected, "Submission boundary changed. See docs/managed-submission-freeze.md."


@pytest.mark.parametrize("file,start,end,expected", [
    ("server/managed_workflow.py", "    def drive(self,owner):", "    def work(self,operation):",
     "c6e02d7424e00fab86ac4b88625385b5e7bb4d375ffbada3ba5412cd5fcf7191"),
    ("server/managed_workflow.py", '        if "comparison_fyp_sha256" in owner.cfg and not rows:',
     "        current=campaign.ledger_rows(task)",
     "b9e044e9a15677c52ddf9a99784bbedb08d2bfb0966d3231ee350f1d4f30daf8"),
    ("scripts/NativeComsol.java", "            NativeRecipe.build(m);", '            expect("SAVE " + key);',
     "8b9641b8bdaad9295139fe04562a76d4e01a0e1fccae9126f557c85c88db6cb8"),
])
def test_submit_sections(file,start,end,expected):
    source=(Path(__file__).resolve().parents[1]/file).read_text(encoding="utf8")
    i=source.index(start)
    assert hashlib.sha256(source[i:source.index(end,i)].encode()).hexdigest()==expected
