"""Workflow hygiene pins that the medlow suite does not cover.

* Every ``${{ }}`` expression inside a ``run:`` body must be one of a small
  allowlist of values that cannot carry shell syntax (event name, SHAs, PR
  number). Inputs, titles, bodies, branch names and step outputs must reach
  the shell through ``env:``.
* Workflows (``*.yml`` and ``*.yaml``) are parsed as YAML, so quoted keys and
  flow-style steps are scanned like any other.
* Every ``uses:`` (job-level reusable workflows and steps) is pinned
  to a full commit SHA (actions) or a fixed version (docker images), and
  never to an abandoned or ``latest`` ref.
* Every claim-grade step that consumes ``$PR_NUMBER`` validates it first.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

import yaml  # installed by the tripwires self-tests job (pinned)

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"

SAFE_EXPR = re.compile(
    r"^\s*(github\.event_name"
    r"|github\.event\.pull_request\.(base|head)\.sha"
    r"|github\.event\.before|github\.sha"
    r"|github\.event\.pull_request\.number)\s*$"
)


def workflow_files(directory: Path) -> list:
    """Every file GitHub Actions treats as a workflow (.yml and .yaml)."""
    return sorted([*directory.glob("*.yml"), *directory.glob("*.yaml")])


def load_workflow(text: str) -> dict:
    doc = yaml.safe_load(text)
    if not isinstance(doc, dict):
        raise AssertionError("workflow is not a mapping")
    return doc


def _jobs(doc: dict):
    for name, job in (doc.get("jobs") or {}).items():
        if isinstance(job, dict):
            yield name, job


def _steps(job: dict):
    for step in job.get("steps") or []:
        if isinstance(step, dict):
            yield step


def unsafe_run_expressions(doc: dict) -> list:
    """Every ${{ }} in a parsed run: value that is not allowlisted."""
    bad = []
    for name, job in _jobs(doc):
        for step in _steps(job):
            for expr in re.findall(r"\$\{\{(.*?)\}\}", str(step.get("run", "")), re.S):
                if not SAFE_EXPR.match(expr):
                    bad.append(f"{name}: ${{{{{expr}}}}}")
    return bad


def unpinned_refs(doc: dict) -> list:
    """Every job-level and step-level uses: not pinned to a commit SHA (or,
    for docker://, a fixed version or digest), plus abandoned/latest refs."""
    refs = []
    for _, job in _jobs(doc):
        if "uses" in job:
            refs.append(job["uses"])
        refs.extend(step["uses"] for step in _steps(job) if "uses" in step)
    bad = []
    for ref in refs:
        ref = str(ref)
        if ref.startswith("./"):
            continue
        if "returntocorp" in ref or ref.endswith((":latest", "@latest")):
            bad.append(ref)
        elif ref.startswith("docker://"):
            if not re.search(r"(:\d+\.\d+\.\d+|@sha256:[0-9a-f]{64})$", ref):
                bad.append(ref)
        elif not re.search(r"@[0-9a-f]{40}$", ref):
            bad.append(ref)
    return bad


class RunBodyExpressions(unittest.TestCase):
    def test_only_allowlisted_expressions_reach_a_shell(self) -> None:
        bad = []
        for wf in workflow_files(WORKFLOWS):
            doc = load_workflow(wf.read_text(encoding="utf-8"))
            bad += [f"{wf.name}: {b}" for b in unsafe_run_expressions(doc)]
        self.assertEqual(bad, [], "route these through env: instead")

    def test_detector_sees_a_dispatch_input_in_run(self) -> None:
        sample = (
            "jobs:\n"
            "  a:\n"
            "    steps:\n"
            "      - name: x\n"
            "        run: |\n"
            "          ./grade.py --pr \"${{ github.event.inputs.pr }}\"\n"
        )
        self.assertEqual(len(unsafe_run_expressions(load_workflow(sample))), 1)

    def test_detector_sees_an_expression_split_across_lines(self) -> None:
        sample = (
            "jobs:\n"
            "  a:\n"
            "    steps:\n"
            "      - run: |\n"
            "          echo \"${{\n"
            "            github.event.inputs.pr }}\"\n"
        )
        self.assertEqual(len(unsafe_run_expressions(load_workflow(sample))), 1)


class ActionRefs(unittest.TestCase):
    def test_every_uses_line_is_pinned(self) -> None:
        bad = []
        files = workflow_files(WORKFLOWS)
        self.assertTrue(files, "no workflows found")
        for wf in files:
            doc = load_workflow(wf.read_text(encoding="utf-8"))
            bad += [f"{wf.name}: {r}" for r in unpinned_refs(doc)]
        self.assertEqual(bad, [])


class ParsedWorkflowCoverage(unittest.TestCase):
    """The scanners must see every workflow file GitHub runs (.yml and .yaml)
    and every valid YAML spelling of a step key (quoted, flow-style)."""

    def test_discovery_includes_both_extensions(self) -> None:
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            for name in ("a.yml", "b.yaml", "c.txt"):
                (Path(d) / name).write_text("")
            self.assertEqual([p.name for p in workflow_files(Path(d))], ["a.yml", "b.yaml"])

    def test_quoted_and_flow_style_keys_are_seen(self) -> None:
        sample = (
            "jobs:\n"
            "  a:\n"
            "    steps:\n"
            "      - \"uses\": actions/checkout@v4\n"
            "      - {uses: 'actions/cache@v4'}\n"
            "      - \"run\": echo \"${{ github.event.inputs.pr }}\"\n"
            "      - {name: x, run: 'echo ${{ steps.s.outputs.o }}'}\n"
        )
        doc = load_workflow(sample)
        self.assertEqual(sorted(unpinned_refs(doc)), ["actions/cache@v4", "actions/checkout@v4"])
        self.assertEqual(len(unsafe_run_expressions(doc)), 2)


class SkeletonSuiteList(unittest.TestCase):
    def test_every_listed_skeleton_module_exists(self) -> None:
        # The self-tests job names the skeleton's modules so an adopter's own
        # tests/ never run there. A renamed or removed module would silently
        # drop out of CI; a listed name must match a file beside this one.
        doc = load_workflow((WORKFLOWS / "tripwires.yml").read_text(encoding="utf-8"))
        steps = [st for st in _steps(doc["jobs"]["self-tests"])
                 if "SKELETON_TESTS" in (st.get("env") or {})]
        self.assertEqual(len(steps), 1, "self-tests job must name SKELETON_TESTS once")
        listed = str(steps[0]["env"]["SKELETON_TESTS"]).split()
        here = Path(__file__).resolve().parent
        self.assertIn(Path(__file__).name, listed)
        # The job keys on this marker, not on module names an adopter's own
        # tests/ could share.
        self.assertTrue((here / SUITE_MARKER).is_file(), f"tests/{SUITE_MARKER} is missing")
        run = str(steps[0].get("run", ""))
        self.assertIn(f"tests/{SUITE_MARKER}", run, "the self-tests step does not key on the marker")
        self.assertEqual([n for n in listed if not (here / n).is_file()], [])
        # In the pristine skeleton (bootstrap has not generated CONFIG.md),
        # every test module here is a skeleton module and must be listed. An
        # adopting project's own modules are not, so the check stops there.
        if not (here.parent / ".agentile" / "CONFIG.md").exists():
            present = sorted(p.name for p in here.glob("test_*.py"))
            self.assertEqual(sorted(listed), present, "SKELETON_TESTS and tests/ disagree")


SUITE_MARKER = ".agentile-skeleton-suite"

GUARD = '[[ ! "$PR_NUMBER" =~ ^[0-9]+$ ]]'


# $PR_NUMBER, ${PR_NUMBER} or any ${PR_NUMBER...} expansion.
PR_USE = re.compile(r"\$(PR_NUMBER\b|\{PR_NUMBER\b)")


def pr_number_guard_problems(run: str) -> list:
    """The first use of $PR_NUMBER must open the numeric guard, and the guard
    body must be: optional `echo ... >&2` lines, then `exit N` (N > 0) as its
    last line, then `fi`. No else/elif, no other command, so invalid input
    always stops the step before anything consumes it."""
    lines = run.splitlines()
    first = next((i for i, line in enumerate(lines) if PR_USE.search(line)), None)
    if first is None:
        return []
    head = lines[first].strip()
    if head != "if " + GUARD + "; then":
        return [f"first use of $PR_NUMBER is not the guard: {head!r}"]
    body = []
    for line in lines[first + 1:]:
        if line.strip() == "fi":
            break
        body.append(line.strip())
    else:
        return ["guard has no closing fi"]
    if not body or not re.fullmatch(r"exit [1-9][0-9]*", body[-1]):
        return ["guard does not end in a non-zero exit"]
    others = [b for b in body[:-1] if not re.fullmatch(r'echo "[^"`$]*(\$PR_NUMBER[^"`$]*)?" >&2', b)]
    if others:
        return [f"guard runs something other than an echo to stderr before exiting: {others}"]
    return []


class ClaimGradePrNumber(unittest.TestCase):
    def test_every_pr_number_consumer_rejects_invalid_input(self) -> None:
        doc = load_workflow((WORKFLOWS / "claim-grade.yml").read_text(encoding="utf-8"))
        users = 0
        for _, job in _jobs(doc):
            for step in _steps(job):
                run = str(step.get("run", ""))
                if PR_USE.search(run):
                    users += 1
                    self.assertEqual(pr_number_guard_problems(run), [], step.get("name"))
        self.assertGreater(users, 0)

    def test_guard_check_refuses_a_guard_that_does_not_exit(self) -> None:
        for run in (
            'if ' + GUARD + '; then\n  echo bad\nfi\n./x --pr "$PR_NUMBER"\n',
            'if ' + GUARD + '; then\n  exit 0\nfi\n./x --pr "$PR_NUMBER"\n',
            'if ' + GUARD + '; then\n  ./x --pr "$PR_NUMBER"\n  exit 1\nfi\n',
            'if ' + GUARD + '; then\n  echo ok\nelse\n  exit 1\nfi\n./x --pr "$PR_NUMBER"\n',
            'if ' + GUARD + '; then\n  exit 1\n  echo never\nfi\n',
            './x --pr "${PR_NUMBER}"\n',
            'echo start\n./x --pr ${PR_NUMBER:-0}\n',
            './x --pr "$PR_NUMBER"\n',
        ):
            self.assertTrue(pr_number_guard_problems(run), run)

    def test_every_step_using_pr_number_validates_it_first(self) -> None:
        text = (WORKFLOWS / "claim-grade.yml").read_text(encoding="utf-8")
        guard = '[[ ! "$PR_NUMBER" =~ ^[0-9]+$ ]]'
        users = 0
        for step in re.split(r"\n\s*- name:", text):
            if "run:" not in step:
                continue
            body = step.split("run:", 1)[1]
            if "$PR_NUMBER" not in body:
                continue
            users += 1
            # The first shell use of $PR_NUMBER must be the numeric check.
            self.assertEqual(
                body.find("$PR_NUMBER"), body.find(guard) + len('[[ ! "'),
                f"step '{step.splitlines()[0].strip()}' uses $PR_NUMBER before validating it",
            )
        self.assertGreater(users, 0)


if __name__ == "__main__":
    unittest.main()
