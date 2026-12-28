import pathlib
import re
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "publish.yml"
CI_LOCK = ROOT / ".github" / "requirements-ci.txt"
PUBLISH_LOCK = ROOT / ".github" / "requirements-publish.txt"
PRECOMMIT_CONFIG = ROOT / ".pre-commit-config.yaml"
LINUX_FULL_GATE = ROOT / "scripts" / "run_full_tests_linux.sh"
WINDOWS_FULL_GATE = ROOT / "scripts" / "run_full_tests_windows.ps1"
FULL_SHA = re.compile(r"^[0-9a-f]{40}$")
LOCK_CHECK_NAME = "name: Check that the publication lock can be installed"
LOCK_CHECK_COMMAND = (
    "python -m pip install --dry-run --ignore-installed --require-hashes --only-binary=:all: "
    "-r .github/requirements-publish.txt"
)


def audit_locked_package(
    text: str, package: str, minimum: tuple[int, int, int]
) -> list[str]:
    blocks = re.findall(
        rf"(?m)^{re.escape(package)}(?=[= @<>!;\[]).*"
        r"(?:\n[ \t].*)*",
        text,
    )
    if len(blocks) != 1:
        return [f"{package}:missing_or_duplicate_pin"]
    block = blocks[0]
    # IMPORTANT: packaging has two-part final releases; compare a missing patch as zero.
    pin = re.fullmatch(
        rf"{re.escape(package)}==(\d+)\.(\d+)(?:\.(\d+))?\s+\\",
        block.splitlines()[0],
    )
    if pin is None:
        return [f"{package}:non_exact_final_pin"]
    findings = []
    if tuple(int(part or 0) for part in pin.groups()) < minimum:
        findings.append(f"{package}:below_security_floor")
    hashes = re.findall(r"--hash=sha256:([^\s\\]+)", block)
    if not hashes or any(re.fullmatch(r"[0-9a-f]{64}", value) is None for value in hashes):
        findings.append(f"{package}:missing_or_invalid_hash")
    return findings


def audit_urllib3_locks(ci_text: str, publish_text: str) -> list[str]:
    # CRITICAL: checking CI alone leaves publication's separate HTTP tool lock vulnerable.
    findings = []
    for label, text in (("ci", ci_text), ("publish", publish_text)):
        findings.extend(
            f"{label}:{finding}"
            for finding in audit_locked_package(text, "urllib3", (2, 8, 0))
        )
    if not findings:
        pattern = r"(?m)^urllib3==([^\s]+)"
        ci_pin = re.search(pattern, ci_text).group(1)
        publish_pin = re.search(pattern, publish_text).group(1)
        if ci_pin != publish_pin:
            findings.append("urllib3:manifest_version_drift")
    return findings


def audit_filelock_lock(ci_text: str) -> list[str]:
    # CRITICAL: 4.2.0 still permits SQLite path races and Windows lock denial of service.
    return audit_locked_package(ci_text, "filelock", (4, 2, 1))


def audit_virtualenv_lock(ci_text: str) -> list[str]:
    # CRITICAL: earlier 21.14.x fixes are incomplete; omitted companions break hashed installs.
    findings = []
    for package, minimum in (
        ("virtualenv", (21, 14, 9)),
        ("python-discovery", (1, 6, 1)),
        ("packaging", (26, 3, 0)),
    ):
        findings.extend(audit_locked_package(ci_text, package, minimum))
    return findings


def audit_semver_lock(publish_text: str) -> list[str]:
    # CRITICAL: 3.1.3 fixes GHSA-3qgw-g8j9-rcg4. comfy-cli 1.33.0 refuses 3.2 and later, so a newer pin
    # cannot be installed and would block the publication of a release.
    findings = audit_locked_package(publish_text, "semver", (3, 1, 3))
    pin = re.search(r"(?m)^semver==(\d+)\.(\d+)", publish_text)
    if pin and (int(pin.group(1)), int(pin.group(2))) >= (3, 2):
        findings.append("semver:above_supported_range")
    return findings


def audit_lock_check(text: str) -> list[str]:
    """The validate job must hold one step that resolves the publication lock and can never be passed over."""
    validate = text.split("\n  validate:\n", 1)[-1].split("\n  publication-readiness:\n", 1)[0]
    steps = [step for step in re.split(r"(?m)^      - ", validate) if step.startswith(LOCK_CHECK_NAME + "\n")]
    if len(steps) != 1:
        return ["lock_check_missing"]
    # IMPORTANT: compare the whole step, not single tokens: "|| true", "; true", a pipe or a key such as if:
    # would all keep the tokens. Only comments at the level of the step keys are left out; a "#" line inside
    # the folded command belongs to the command.
    lines = [line.strip() for line in steps[0].splitlines()[1:] if line.strip() and not line.startswith("        #")]
    if lines[:1] != ["run: >-"] or " ".join(lines[1:]) != LOCK_CHECK_COMMAND:
        return ["lock_check_changed"]
    return []


def audit_workflow(text):
    findings = audit_lock_check(text)
    lowered = text.lower()
    for forbidden in (
        "pull_request_target",
        "workflow_run",
        "actions/cache",
        "upload-artifact",
        "download-artifact",
        "continue-on-error",
        "issues: write",
        "contents: write",
        "publish-node-action",
    ):
        if forbidden in lowered:
            findings.append(f"forbidden:{forbidden}")

    uses = re.findall(r"^\s*uses:\s*([^\s#]+)", text, re.MULTILINE)
    if not uses:
        findings.append("missing:uses")
    for value in uses:
        revision = value.rsplit("@", 1)[-1] if "@" in value else ""
        if not FULL_SHA.fullmatch(revision):
            findings.append("mutable_action")

    required = (
        "pull_request:",
        "workflow_dispatch:",
        "branches: [main]",
        "permissions:\n  contents: read",
        "publication-readiness:",
        "publish-node:",
        "needs: validate",
        "needs: [validate, publication-readiness]",
        "persist-credentials: false",
        "--require-hashes --only-binary=:all:",
        "scripts/run_full_tests_linux.sh",
        "validate_publish_candidate.py release",
        "validate_publish_candidate.py archive",
        "--no-enable-telemetry node pack",
        "archive-sha256: ${{ steps.archive.outputs.archive-sha256 }}",
        "READINESS_ARCHIVE_SHA: ${{ needs.publication-readiness.outputs.archive-sha256 }}",
        "needs.publication-readiness.result == 'success'",
    )
    for token in required:
        if token not in text:
            findings.append(f"missing:{token}")

    if text.count("persist-credentials: false") != 3:
        findings.append("checkout_credentials")
    if text.count("--require-hashes --only-binary=:all:") != 4:
        findings.append("dependency_hash_boundary")
    if text.count("validate_publish_candidate.py release") != 2:
        findings.append("release_recheck")
    if text.count("validate_publish_candidate.py archive") != 4:
        findings.append("archive_recheck")
    if text.count("--no-enable-telemetry node pack") != 4:
        findings.append("archive_pack_count")
    if text.count("--check-registry") != 2:
        findings.append("registry_recheck")
    if text.count("--event-sha") != 2 or text.count("--manual-candidate-sha") != 2:
        findings.append("manual_sha_binding")
    if text.count("github.repository_owner == 'rookiestar28'") != 2:
        findings.append("owner_gate")
    if text.count("github.ref == 'refs/heads/main'") != 2:
        findings.append("ref_gate")

    publish_marker = "- name: Publish exact candidate"
    if text.count(publish_marker) != 1:
        findings.append("publish_step")
    else:
        before, final_step = text.split(publish_marker, 1)
        if "secrets." in before or "REGISTRY_ACCESS_TOKEN" in before:
            findings.append("early_secret")
        if "REGISTRY_ACCESS_TOKEN: ${{ secrets.REGISTRY_ACCESS_TOKEN }}" not in final_step:
            findings.append("missing_secret")
        if 'comfy --skip-prompt --no-enable-telemetry node publish --token "$REGISTRY_ACCESS_TOKEN"' not in final_step:
            findings.append("unsafe_publish_command")

    return findings


class PublishWorkflowSecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = WORKFLOW_PATH.read_text(encoding="utf-8")

    def test_workflow_has_no_security_findings(self):
        self.assertEqual(audit_workflow(self.text), [])

    def test_fork_validation_is_secretless_and_read_only(self):
        validate_job = self.text.split("  validate:", 1)[1].split(
            "  publication-readiness:", 1
        )[0]
        self.assertIn("pull_request:", self.text)
        self.assertNotIn("secrets.", validate_job)
        self.assertNotIn("permissions:", validate_job)
        self.assertIn("contents: read", self.text)

    def test_release_jobs_are_gated_to_trusted_main_and_exact_inputs(self):
        readiness = self.text.split("  publication-readiness:", 1)[1].split(
            "  publish-node:", 1
        )[0]
        for token in (
            "github.repository_owner == 'rookiestar28'",
            "github.ref == 'refs/heads/main'",
            "github.event_name == 'push'",
            "github.event_name == 'workflow_dispatch'",
            "inputs.publish == true",
            "--expected-sha",
            "--event-sha",
            "--base-sha",
            "--expected-version",
            "--check-registry",
        ):
            self.assertIn(token, readiness)

    def test_dependency_locks_are_exact_hashed_and_binary_installed(self):
        for path in (CI_LOCK, PUBLISH_LOCK):
            text = path.read_text(encoding="utf-8")
            requirements = [line for line in text.splitlines() if line and not line[0].isspace() and not line.startswith(("#", "--"))]
            self.assertTrue(requirements, path)
            for line in requirements:
                self.assertRegex(
                    line,
                    r"^[a-zA-Z0-9_.-]+(?:==[^ ;\\]+| @ https://[^ ]+#sha256=[0-9a-f]{64})",
                )
            self.assertIn("--hash=sha256:", text)
        ci_text = CI_LOCK.read_text(encoding="utf-8")
        self.assertNotIn("--extra-index-url", ci_text)
        self.assertRegex(ci_text, r"torch @ https://download\.pytorch\.org/.+#sha256=[0-9a-f]{64}")
        self.assertRegex(ci_text, r"torchvision @ https://download\.pytorch\.org/.+#sha256=[0-9a-f]{64}")
        self.assertIn("comfy-cli==1.33.0", PUBLISH_LOCK.read_text(encoding="utf-8"))

    def test_publish_lock_pins_patched_semver_that_comfy_cli_accepts(self):
        self.assertEqual([], audit_semver_lock(PUBLISH_LOCK.read_text(encoding="utf-8")))

    def test_semver_audit_rejects_old_new_and_unhashed_pins(self):
        pin = "semver=={} \\\n    --hash=sha256:" + "a" * 64 + "\n"
        self.assertEqual([], audit_semver_lock(pin.format("3.1.3")))
        self.assertEqual(["semver:below_security_floor"], audit_semver_lock(pin.format("3.0.4")))
        self.assertEqual(["semver:above_supported_range"], audit_semver_lock(pin.format("3.2.2")))
        self.assertEqual(["semver:missing_or_invalid_hash"], audit_semver_lock("semver==3.1.3 \\\n"))

    def test_lock_check_audit_rejects_a_weakened_step(self):
        command_end = "-r .github/requirements-publish.txt\n\n      - name: Validate exact clean checkout before"
        cases = {
            "or_true": (command_end, command_end.replace(".txt", ".txt || true", 1)),
            "then_true": (command_end, command_end.replace(".txt", ".txt; true", 1)),
            "piped": (command_end, command_end.replace(".txt", ".txt | cat", 1)),
            "other_lock": (command_end, command_end.replace("requirements-publish", "requirements-ci", 1)),
            "comment_in_command": (
                # The publish job repeats the option lines, so the anchor starts in the check step's own option.
                "--ignore-installed\n          --require-hashes --only-binary=:all:",
                "--ignore-installed\n          # --require-hashes --only-binary=:all:",
            ),
            "no_dry_run": (" --dry-run", ""),
            "uses_installed": (" --ignore-installed", ""),
            "skippable": (LOCK_CHECK_NAME + "\n", LOCK_CHECK_NAME + "\n        if: github.event_name == 'push'\n"),
            "renamed": (LOCK_CHECK_NAME, "name: Resolve something"),
        }
        for label, (old, new) in cases.items():
            with self.subTest(label=label):
                self.assertEqual(1, self.text.count(old))
                findings = audit_lock_check(self.text.replace(old, new))
                self.assertEqual(1, len(findings), findings)
                self.assertTrue(findings[0].startswith("lock_check_"))

    def test_ci_lock_pins_pillow_at_complete_security_floor(self):
        ci_text = CI_LOCK.read_text(encoding="utf-8")
        match = re.search(r"(?mi)^pillow==(\d+)\.(\d+)\.(\d+)\s+\\$", ci_text)
        self.assertIsNotNone(match, "CI lock must contain one exact Pillow pin")
        self.assertGreaterEqual(
            tuple(int(part) for part in match.groups()),
            (12, 3, 0),
            "Pillow 12.3.0 is the first release covering the complete advisory set",
        )

        pillow_block = ci_text[match.start() :].split("\nplatformdirs==", 1)[0]
        self.assertIn("--hash=sha256:", pillow_block)
        self.assertNotIn(" @ ", pillow_block.splitlines()[0])

    def test_ci_lock_pins_requests_at_security_floor_without_product_reachability(self):
        ci_text = CI_LOCK.read_text(encoding="utf-8")
        publish_text = PUBLISH_LOCK.read_text(encoding="utf-8")
        pattern = r"(?mi)^requests==(\d+)\.(\d+)\.(\d+)\s+\\$"
        ci_match = re.search(pattern, ci_text)
        publish_match = re.search(pattern, publish_text)
        self.assertIsNotNone(ci_match, "CI lock must contain one exact Requests pin")
        self.assertIsNotNone(
            publish_match, "publication lock must contain one exact Requests pin"
        )
        ci_version = tuple(int(part) for part in ci_match.groups())
        publish_version = tuple(int(part) for part in publish_match.groups())
        self.assertGreaterEqual(
            ci_version,
            (2, 33, 0),
            "Requests 2.33.0 is the first release outside the vulnerable range",
        )
        self.assertEqual(ci_version, (2, 34, 2))
        self.assertEqual(ci_version, publish_version)

        requests_block = ci_text[ci_match.start() :].split("\nsimpleeval==", 1)[0]
        self.assertIn("--hash=sha256:", requests_block)
        self.assertNotIn(" @ ", requests_block.splitlines()[0])

        for path in ROOT.glob("*.py"):
            product_text = path.read_text(encoding="utf-8")
            self.assertNotRegex(
                product_text,
                r"(?m)^\s*(?:import requests\b|from requests\b)",
                f"Requests must remain outside product source: {path.name}",
            )
            self.assertNotIn("extract_zipped_paths", product_text, path.name)

    def test_detect_secrets_uses_selected_hash_locked_interpreter(self):
        config = PRECOMMIT_CONFIG.read_text(encoding="utf-8")
        ci_lock = CI_LOCK.read_text(encoding="utf-8")
        linux = LINUX_FULL_GATE.read_text(encoding="utf-8")
        windows = WINDOWS_FULL_GATE.read_text(encoding="utf-8")

        self.assertNotIn("github.com/Yelp/detect-secrets", config)
        self.assertRegex(
            config,
            r"repo:\s*local[\s\S]*?id:\s*detect-secrets[\s\S]*?"
            r"entry:\s*python -m detect_secrets\.pre_commit_hook[\s\S]*?"
            r"language:\s*system",
        )
        self.assertRegex(
            ci_lock,
            r"(?m)^detect-secrets==1\.5\.0\s+\\\n"
            r"\s+--hash=sha256:[0-9a-f]{64}",
        )
        self.assertIn("import sys; print(sys.executable)", linux)
        self.assertIn('export PATH="$(dirname "$SelectedPython"):$PATH"', linux)
        self.assertIn("import sys; print(sys.executable)", windows)
        self.assertIn("[IO.Path]::PathSeparator", windows)
        self.assertIn("$env:PATH", windows)

        mutations = (
            config.replace("language: system", "language: python", 1),
            ci_lock.replace("detect-secrets==1.5.0", "detect-secrets-unlocked", 1),
            linux.replace('export PATH="$(dirname "$SelectedPython"):$PATH"', "", 1),
            windows.replace("[IO.Path]::PathSeparator", "", 1),
        )
        self.assertIn("language: python", mutations[0])
        self.assertNotRegex(mutations[1], r"(?m)^detect-secrets==1\.5\.0")
        self.assertNotIn('export PATH="$(dirname "$SelectedPython"):$PATH"', mutations[2])
        self.assertNotIn("[IO.Path]::PathSeparator", mutations[3])

    def test_both_tool_locks_pin_urllib3_at_complete_security_floor(self):
        self.assertEqual(
            audit_urllib3_locks(
                CI_LOCK.read_text(encoding="utf-8"),
                PUBLISH_LOCK.read_text(encoding="utf-8"),
            ),
            [],
        )

    def test_urllib3_security_pin_rejects_insecure_or_unhashed_mutations(self):
        safe = "urllib3==2.8.0 \\\n    --hash=sha256:" + "a" * 64 + "\n"
        self.assertEqual(audit_locked_package(safe, "urllib3", (2, 8, 0)), [])
        mutations = (
            safe.replace("2.8.0", "2.7.0"),
            safe.replace("2.8.0", "1.26.20"),
            safe.replace("2.8.0", "2.8.0rc1"),
            safe.replace("urllib3==2.8.0", "urllib3>=2.8.0"),
            "",
            safe + safe,
            safe.splitlines()[0] + "\n",
            safe.replace("a" * 64, "invalid"),
        )
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                self.assertTrue(audit_locked_package(mutation, "urllib3", (2, 8, 0)))

    def test_urllib3_lock_pair_rejects_publication_only_downgrade_or_drift(self):
        safe = "urllib3==2.8.0 \\\n    --hash=sha256:" + "a" * 64 + "\n"
        self.assertEqual(audit_urllib3_locks(safe, safe), [])
        for publish in (safe.replace("2.8.0", "2.7.0"), safe.replace("2.8.0", "2.9.0")):
            with self.subTest(publish=publish):
                self.assertTrue(audit_urllib3_locks(safe, publish))

    def test_ci_filelock_pin_covers_sqlite_and_windows_security_fixes(self):
        self.assertEqual(audit_filelock_lock(CI_LOCK.read_text(encoding="utf-8")), [])

    def test_filelock_lock_rejects_vulnerable_or_unverifiable_pins(self):
        safe = "filelock==4.2.1 \\\n    --hash=sha256:" + "a" * 64 + "\n"
        self.assertEqual(audit_filelock_lock(safe), [])
        mutations = [
            safe.replace("4.2.1", version) for version in ("3.32.3", "4.0.0", "4.2.0")
        ]
        mutations.extend(
            (
                "",
                safe + safe,
                safe.replace("==4.2.1", ">=4.2.1"),
                safe.replace("4.2.1", "4.2.1rc1"),
                safe.splitlines()[0] + "\n",
                safe.replace("a" * 64, "invalid"),
            )
        )
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                self.assertTrue(audit_filelock_lock(mutation))

    def test_ci_virtualenv_security_floor_and_companion_dependency_are_compatible(self):
        self.assertEqual(audit_virtualenv_lock(CI_LOCK.read_text(encoding="utf-8")), [])

    def test_virtualenv_lock_rejects_all_vulnerable_intermediate_floors(self):
        safe = (
            "virtualenv==21.14.9 \\\n    --hash=sha256:" + "a" * 64 + "\n"
            "python-discovery==1.6.1 \\\n    --hash=sha256:" + "b" * 64 + "\n"
            "packaging==26.3 \\\n    --hash=sha256:" + "c" * 64 + "\n"
        )
        self.assertEqual(audit_virtualenv_lock(safe), [])
        for version in (
            "21.7.4", "21.7.10", "21.7.11", "21.7.12", "21.7.13",
            "21.14.1", "21.14.2", "21.14.3", "21.14.4",
            "21.14.6", "21.14.7", "21.14.8",
        ):
            with self.subTest(version=version):
                self.assertIn(
                    "virtualenv:below_security_floor",
                    audit_virtualenv_lock(safe.replace("21.14.9", version)),
                )

    def test_virtualenv_lock_rejects_stale_or_missing_companion_pin(self):
        safe = (
            "virtualenv==21.14.9 \\\n    --hash=sha256:" + "a" * 64 + "\n"
            "python-discovery==1.6.1 \\\n    --hash=sha256:" + "b" * 64 + "\n"
            "packaging==26.3 \\\n    --hash=sha256:" + "c" * 64 + "\n"
        )
        for package, version, digest in (
            ("python-discovery", "1.6.1", "b" * 64),
            ("packaging", "26.3", "c" * 64),
        ):
            block = f"{package}=={version} \\\n    --hash=sha256:{digest}\n"
            with self.subTest(missing=package):
                self.assertEqual(
                    audit_virtualenv_lock(safe.replace(block, "")),
                    [f"{package}:missing_or_duplicate_pin"],
                )
            with self.subTest(duplicate=package):
                self.assertEqual(
                    audit_virtualenv_lock(safe + block),
                    [f"{package}:missing_or_duplicate_pin"],
                )
        for mutation in (
            safe.replace("1.6.1", "1.5.2"),
            safe.replace("1.6.1", "1.6.0"),
            safe.replace("26.3", "26.2"),
            safe.split("python-discovery==", 1)[0],
            safe.split("packaging==", 1)[0],
            safe + safe.split("python-discovery==", 1)[0],
            safe + "packaging==" + safe.split("packaging==", 1)[1],
            safe.replace("1.6.1", "1.6.1rc1"),
            safe.replace("packaging==", "packaging>="),
            safe.replace("26.3", "26.3rc1"),
            safe.replace("b" * 64, "invalid"),
            safe.replace("c" * 64, "invalid"),
            safe.replace("    --hash=sha256:" + "c" * 64 + "\n", ""),
        ):
            with self.subTest(mutation=mutation):
                self.assertTrue(audit_virtualenv_lock(mutation))

    def test_numeric_final_pins_normalize_missing_patch_without_weakening_floor(self):
        safe = "packaging==26.3 \\\n    --hash=sha256:" + "a" * 64 + "\n"
        for version in ("26.3", "26.3.0", "26.4"):
            with self.subTest(version=version):
                self.assertEqual(
                    audit_locked_package(safe.replace("26.3", version), "packaging", (26, 3, 0)), []
                )
        for version in ("26.2.99", "26.3rc1", "26.3.post1", "26.3.0.1", "26"):
            with self.subTest(version=version):
                self.assertTrue(
                    audit_locked_package(safe.replace("26.3", version), "packaging", (26, 3, 0))
                )

    def test_mutations_are_detected(self):
        mutations = (
            self.text.replace("needs: validate", "needs: []", 1),
            self.text.replace("@11bd71901bbe5b1630ceea73d27597364c9af683", "@v4", 1),
            self.text.replace("persist-credentials: false", "persist-credentials: true", 1),
            self.text.replace("--require-hashes --only-binary=:all:", "", 1),
            self.text.replace("validate_publish_candidate.py archive", "validator_disabled", 1),
            self.text.replace("--check-registry", "--registry-check-disabled", 1),
            self.text.replace("github.repository_owner == 'rookiestar28'", "true", 1),
            self.text.replace(
                "- name: Run hosted Linux diagnostics",
                "- name: Run hosted Linux diagnostics\n        env:\n          LEAK: ${{ secrets.REGISTRY_ACCESS_TOKEN }}",
                1,
            ),
        )
        for mutation in mutations:
            with self.subTest(digest=hash(mutation)):
                self.assertTrue(audit_workflow(mutation))


if __name__ == "__main__":
    unittest.main()
