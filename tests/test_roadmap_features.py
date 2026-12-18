"""Tests for 0.4.1–0.6.0 roadmap: stability, notes, UI reapply, academic guards, disclosure, and exports."""
# ruff: noqa: E402
from __future__ import annotations

import contextlib
import http.client
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from clearwrite import cli
from clearwrite.comparison import comparison
from clearwrite.core import (
    InputError,
    apply_plan,
    make_plan,
    plan_schema,
    prepare,
    proposal_schema,
    protected_spans,
    resolve_proposals,
    text_hash,
    verify,
)
from clearwrite.disclosure import PRESETS, build_disclosure
from clearwrite.export import W_NS, export_docx_tracked, export_html_proof
from clearwrite.model_cli import CLIInfo, CODEX_REQUIRED_DISABLED_FEATURES, _command, cli_info
from clearwrite.styles import conformance
from clearwrite.ui import PAGE, Server, demo, reapply_selected


class StabilityTests(unittest.TestCase):
    def test_codex_cli_info_accepts_partial_feature_list_when_required_present(self):
        cli_info.cache_clear()
        help_out = b"--ignore-user-config --output-schema --ephemeral"
        features_out = b"shell_tool enabled\nunified_exec disabled\napps disabled\nfuture_feature enabled\n"
        results = [
            subprocess.CompletedProcess([], 0, help_out, b""),
            subprocess.CompletedProcess([], 0, b"codex 0.200.0\n", b""),
            subprocess.CompletedProcess([], 0, features_out, b""),
        ]
        try:
            with patch("clearwrite.model_cli._native_candidates", return_value=[("codex",)]), \
                 patch("clearwrite.model_cli.subprocess.run", side_effect=results):
                info = cli_info("codex")
            self.assertIsNotNone(info)
            self.assertTrue(info.supported)
            self.assertEqual(info.disabled_features, ("shell_tool", "unified_exec", "apps"))
            cmd = _command(info, Path(tempfile.gettempdir()), None)
            self.assertIn("shell_tool", cmd)
            self.assertIn("unified_exec", cmd)
            self.assertIn("apps", cmd)
            self.assertNotIn("multi_agent", cmd)
        finally:
            cli_info.cache_clear()

    def test_codex_cli_info_rejects_missing_required_feature(self):
        cli_info.cache_clear()
        help_out = b"--ignore-user-config --output-schema --ephemeral"
        features_out = b"shell_tool enabled\napps disabled\nplugins disabled\n"
        results = [
            subprocess.CompletedProcess([], 0, help_out, b""),
            subprocess.CompletedProcess([], 0, b"codex 0.200.0\n", b""),
            subprocess.CompletedProcess([], 0, features_out, b""),
        ]
        try:
            with patch("clearwrite.model_cli._native_candidates", return_value=[("codex",)]), \
                 patch("clearwrite.model_cli.subprocess.run", side_effect=results):
                info = cli_info("codex")
            self.assertIsNotNone(info)
            self.assertFalse(info.supported)
            self.assertEqual(set(CODEX_REQUIRED_DISABLED_FEATURES), {"shell_tool", "unified_exec"})
        finally:
            cli_info.cache_clear()

    def test_styles_conformance_does_not_split_decimals_or_abbreviations(self):
        text = "버전 3.14에서 속도가 빨라졌어요. Fig. 1을 참고하면 결과가 분명해요."
        report = conformance(text, "haeyo")
        self.assertEqual(report["sentences"], 2)
        self.assertEqual(report["matching"], 2)
        self.assertEqual(report["rate"], 1.0)
        # Verify actual sentence spans (not just Korean ending count).
        from clearwrite.styles import _iter_sentences
        self.assertEqual(len(list(_iter_sentences("See Fig. 1 for details."))), 1)
        self.assertEqual(len(list(_iter_sentences("For e.g. this works."))), 1)
        self.assertEqual(len(list(_iter_sentences("Smith et al. showed this."))), 1)
        self.assertEqual(len(list(_iter_sentences("**끝났다.** 다음이에요."))), 2)
        self.assertEqual(len(list(_iter_sentences("끝났다.그리고 갔다."))), 2)

    def test_summary_text_disambiguates_duplicate_original_positions(self):
        text = "alpha test. alpha test."
        plan_edits = [
            {"start": 0, "end": 5, "original": "alpha", "replacement": "beta", "reason": "first", "rule": "r"},
            {"start": 12, "end": 17, "original": "alpha", "replacement": "beta", "reason": "second", "rule": "r"},
        ]
        fake_result = {
            "status": "edited",
            "text": "beta test. alpha test.",
            "applied_edits": [plan_edits[0]],
            "rejected_edits": [{"edit": plan_edits[1], "reason": "protected_span_overlap"}],
            "verification": {"character_change_rate": 0.05, "failures": []},
            "notes": [{"quote": "alpha test.", "category": "specificity", "note": "구체화 필요"}],
        }
        summary = cli.summary_text(fake_result, [1, 2], plan_edits, max_change=0.35, include_text=False)
        self.assertIn("[1] 적용", summary)
        self.assertIn("[2] 제외(protected_span_overlap)", summary)
        self.assertIn("[메모:specificity]", summary)

    def test_web_app_maps_every_core_error_code(self):
        js = (ROOT / "src/clearwrite/web/app.js").read_text(encoding="utf-8")
        for code in (
            "claim_qualifier_changed",
            "academic_hedging_changed",
            "new_protected_structure",
            "format_control_in_replacement",
            "rhetoric_erased",
            "glossary_term_changed",
            "empty_output",
        ):
            self.assertIn(code, js)


class NotesSchemaTests(unittest.TestCase):
    TEXT = "그날 행사는 아주 뜻깊고 인상적이었다. 참가자는 24명이었다."

    def test_schemas_include_notes_and_stay_strict(self):
        for schema in (plan_schema(), proposal_schema()):
            self.assertIn("notes", schema["properties"])
            self.assertIn("notes", schema["required"])
            self.assertFalse(schema["additionalProperties"])

    def test_proposals_with_valid_notes_pass_and_preserve_notes(self):
        prop = {
            "schema_version": "1.0",
            "source_sha256": text_hash(self.TEXT),
            "edits": [],
            "notes": [
                {"quote": "아주 뜻깊고 인상적이었다", "category": "specificity", "note": "어떤 장면이 인상적이었는지 구체 사례를 보태면 좋습니다."}
            ],
        }
        plan = resolve_proposals(self.TEXT, prop)
        result = apply_plan(self.TEXT, plan)
        self.assertEqual(result["status"], "unchanged")
        self.assertEqual(len(result["notes"]), 1)
        self.assertEqual(result["notes"][0]["category"], "specificity")

    def test_notes_without_exact_quote_are_rejected(self):
        prop = {
            "schema_version": "1.0",
            "source_sha256": text_hash(self.TEXT),
            "edits": [],
            "notes": [{"quote": "원문에 없는 인용", "category": "specificity", "note": "메모"}],
        }
        with self.assertRaises(InputError):
            resolve_proposals(self.TEXT, prop)

    def test_legacy_plan_without_notes_remains_valid(self):
        prop = {"schema_version": "1.0", "source_sha256": text_hash(self.TEXT), "edits": []}
        result = apply_plan(self.TEXT, resolve_proposals(self.TEXT, prop))
        self.assertEqual(result["notes"], [])

    def test_explicit_null_notes_is_rejected(self):
        prop = {"schema_version": "1.0", "source_sha256": text_hash(self.TEXT), "edits": [], "notes": None}
        with self.assertRaises(InputError):
            resolve_proposals(self.TEXT, prop)


class AcademicGuardTests(unittest.TestCase):
    def test_latex_math_and_citations_are_protected(self):
        text = (
            r"The model achieves $E = mc^2$, \( f(x) = 1 \), and $\alpha = 0.05$ as shown in "
            r"\cite{smith2024} (Kim, Lee, & Park, 2025; 김철수 외, 2024)."
        )
        spans = protected_spans(text)
        kinds = {k for _, _, k in spans}
        self.assertIn("math", kinds)
        self.assertIn("citation", kinds)
        for snippet in ("mc^2", "f(x)", "smith2024", "Kim, Lee, & Park, 2025", "김철수 외, 2024"):
            a = text.index(snippet)
            plan = {
                "schema_version": "1.0",
                "source_sha256": text_hash(text),
                "edits": [{"start": a, "end": a + len(snippet), "original": snippet, "replacement": "changed", "reason": "t", "rule": "t"}],
            }
            res = apply_plan(text, plan)
            self.assertEqual(res["status"], "blocked", snippet)

    def test_two_currency_amounts_are_not_misread_as_latex_math(self):
        for text in (
            "The fee rose from $100 to $200 in order to cover hosting costs.",
            "The price $5-$10 stays low in order to help students.",
            "Budgets of $100k and $200k were set in order to expand.",
        ):
            with self.subTest(text=text):
                math_spans = [s for s in protected_spans(text) if s[2] == "math"]
                self.assertEqual(math_spans, [])
                res = apply_plan(text, make_plan(text))
                self.assertEqual(res["status"], "edited")

    def test_academic_hedging_gate_blocks_overclaiming(self):
        cases = (
            ("These results suggest a link between sleep and memory performance.",
             "These results prove a link between sleep and memory performance."),
            ("These results suggested a link between sleep and memory performance.",
             "These results confirmed a link between sleep and memory performance."),
            ("이 실험 결과는 두 변수의 관련성을 시사한다.",
             "이 실험 결과는 두 변수의 관련성을 입증한다."),
            ("이 치료의 장기 효과는 아직 불확실하다.",
             "이 치료의 장기 효과는 아직 확실하다."),
        )
        for before, after in cases:
            with self.subTest(before=before):
                check = verify(before, after, max_change=0.5, guard_hedging=True)
                self.assertFalse(check["passed"])
                self.assertIn("academic_hedging_changed", check["failures"])
        # Default non-academic mode does not block general prose edits.
        self.assertTrue(verify(cases[0][0], cases[0][1], max_change=0.5, guard_hedging=False)["passed"])

    def test_academic_mode_prepare_mentions_hedging(self):
        task = prepare("이 결과는 가능성을 시사한다.", mode="academic")
        self.assertEqual(task["mode"], "academic")
        self.assertIn("헤징", task["instruction"])


class DisclosureAndExportTests(unittest.TestCase):
    def sample_report(self):
        text = "이와 같은 절차를 사용하여 12개 항목을 확인한다.\n두 번째 문단은 그대로 둔다."
        plan = resolve_proposals(text, {
            "schema_version": "1.0",
            "source_sha256": text_hash(text),
            "edits": [
                {"original": "이와 같은", "replacement": "이런", "reason": "지시 표현 정리", "rule": "wording"},
                {"original": "사용하여", "replacement": "사용해", "reason": "연결 간소화", "rule": "wording"},
            ],
            "notes": [
                {"quote": "두 번째 문단은 그대로 둔다.", "category": "specificity", "note": "구체 예시 추가 검토"}
            ],
        })
        result = apply_plan(text, plan)
        result.update(comparison(text, result))
        result.update(
            source_text=text,
            backend="claude",
            mode="academic",
            persona={"id": "editor", "label": "담백한 편집자"},
            style={"id": "keep", "label": "원문 종결어미 유지"},
        )
        return result

    def test_all_disclosure_presets_generate_en_and_ko(self):
        report = self.sample_report()
        for preset in PRESETS:
            with self.subTest(preset=preset):
                out = build_disclosure(report, preset=preset, model_name="claude-sonnet")
                self.assertIn("ClearWrite", out["statement_en"])
                self.assertIn("ClearWrite", out["statement_ko"])
                self.assertEqual(out["stm_classification"]["level"], "standard_copyediting")
                self.assertEqual(out["provenance"]["applied_edits"], 2)

    def test_disclosure_maps_proofreader_and_builtin_honestly(self):
        report = self.sample_report()
        report["persona"] = {"id": "proofreader", "label": "꼼꼼한 교정자"}
        out = build_disclosure(report, preset="nature")
        self.assertEqual(out["stm_classification"]["level"], "basic_refinement")
        self.assertEqual(out["guidance"]["status"], "usually_exempt")
        self.assertFalse(out["provenance"]["author_reviewed"])

        # STM default preset also describes proofreader as basic_refinement, not standard/advanced.
        stm_basic = build_disclosure(report, preset="stm")
        self.assertEqual(stm_basic["guidance"]["status"], "check_threshold")
        self.assertIn("Basic", stm_basic["guidance"]["en"])

        # Generative backend with 0 applied edits stays distinct from deterministic rules.
        zero_edit = {**report, "applied_edits": []}
        gen_zero = build_disclosure(zero_edit, preset="stm")
        self.assertEqual(gen_zero["stm_classification"]["level"], "generative_no_edits")

        # ICML preset does not claim checks passed when verification failed.
        failed = {**report, "verification": {**report["verification"], "passed": False}}
        icml_fail = build_disclosure(failed, preset="icml")
        self.assertIn("manual verification", icml_fail["statement_en"])
        self.assertNotIn("Automated checks confirmed", icml_fail["statement_en"])

        # Non-bool passed or non-finite rate_percent handled safely.
        str_passed = {**report, "verification": {"passed": "false"}}
        self.assertEqual(build_disclosure(str_passed, preset="stm")["provenance"]["preservation_status"], "not_run")
        with self.assertRaises(InputError):
            build_disclosure({**report, "change_statistics": {"rate_percent": None}}, preset="stm")
        with self.assertRaises(InputError):
            build_disclosure({**report, "change_statistics": {"rate_percent": float("nan")}}, preset="stm")

        report["backend"] = "builtin"
        det = build_disclosure(report, preset="stm")
        self.assertEqual(det["stm_classification"]["level"], "none_or_deterministic")
        self.assertEqual(det["guidance"]["status"], "not_required")

    def test_html_proof_escapes_script_and_includes_notes_and_disclosure(self):
        report = self.sample_report()
        report["notes"].append({"quote": "두 번째 문단", "category": "specificity", "note": "<script>alert(1)</script>"})
        report["changes"][0]["id"] = '1"><script>alert(2)</script>'
        report["before_segments"][0]["change_id"] = '1"><script>alert(3)</script>'
        report["before_segments"][0]["kind"] = "removed"
        report["rejected_edits"] = [{"reason": "test", "edit": None}]
        doc = export_html_proof(report, preset="elsevier")
        self.assertIn("<!doctype html>", doc)
        self.assertNotIn("<script>alert(1)</script>", doc)
        self.assertNotIn("<script>alert(2)</script>", doc)
        self.assertNotIn("<script>alert(3)</script>", doc)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", doc)
        self.assertIn("Declaration of generative AI", doc)
        self.assertIn("필자 확인 메모", doc)

    def test_docx_tracked_changes_valid_ooxml_with_del_ins_and_comments(self):
        report = self.sample_report()
        raw = export_docx_tracked(report, author="Jane Doe")
        with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
            names = set(zf.namelist())
            self.assertTrue({"[Content_Types].xml", "_rels/.rels", "word/document.xml", "word/comments.xml", "word/_rels/document.xml.rels"} <= names)
            doc_xml = ET.fromstring(zf.read("word/document.xml"))
            comments_xml = ET.fromstring(zf.read("word/comments.xml"))
        dels = doc_xml.findall(f".//{{{W_NS}}}del")
        inss = doc_xml.findall(f".//{{{W_NS}}}ins")
        comments = comments_xml.findall(f".//{{{W_NS}}}comment")
        self.assertEqual(len(dels), 2)
        self.assertEqual(len(inss), 2)
        self.assertEqual(len(comments), 3)  # 2 edit reasons + 1 author note
        self.assertEqual(comments[0].attrib[f"{{{W_NS}}}initials"], "JD")
        # All annotation IDs (comments + revisions) must be globally unique.
        all_ids = [el.attrib[f"{{{W_NS}}}id"] for el in (*dels, *inss, *comments)]
        self.assertEqual(len(all_ids), len(set(all_ids)))

    def test_cli_disclose_and_export_commands(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            report_path = root / "report.json"
            report_path.write_text(json.dumps(self.sample_report(), ensure_ascii=False), encoding="utf-8")
            disc_path = root / "disclosure.json"
            html_path = root / "proof.html"
            docx_path = root / "tracked.docx"
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(cli.main(["disclose", str(report_path), "--preset", "kci", "-o", str(disc_path)]), 0)
                self.assertEqual(cli.main(["export", str(report_path), "--format", "html", "--preset", "gaidet", "-o", str(html_path)]), 0)
                self.assertEqual(cli.main(["export", str(report_path), "--format", "docx", "-o", str(docx_path)]), 0)
            disc = json.loads(disc_path.read_text(encoding="utf-8"))
            self.assertEqual(disc["preset"]["id"], "kci")
            self.assertIn("GAIDeT", html_path.read_text(encoding="utf-8"))
            self.assertTrue(zipfile.is_zipfile(docx_path))


class WebNewEndpointsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = Server(0)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(3)

    def post(self, path, data):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        headers = {
            "Origin": self.server.origin,
            "X-ClearWrite-Token": self.server.token,
            "Content-Type": "application/json",
        }
        conn.request("POST", path, body=json.dumps(data).encode("utf-8"), headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        status = resp.status
        ctype = resp.getheader("Content-Type", "")
        conn.close()
        return status, ctype, raw

    def test_page_contains_new_controls(self):
        for marker in ('value="academic"', 'id="terms"', 'id="voice"', 'id="notes-panel"',
                       'id="rejected-panel"', 'id="disclosure-preset"', 'id="export-html"', 'id="export-docx"'):
            self.assertIn(marker, PAGE)
        self.assertNotIn("__DISCLOSURE_OPTIONS__", PAGE)

    def test_reapply_endpoint_cherry_picks_edits_without_model_call(self):
        d = demo()
        plan = d["proposed_plan"]
        self.assertEqual(len(plan["edits"]), 2)
        status, _, raw = self.post("/api/reapply", {
            "text": d["source_text"], "plan": plan, "selected": [1],
            "mode": "personal", "persona": "editor", "style": "keep", "backend": "demo",
        })
        self.assertEqual(status, 200)
        updated = json.loads(raw)
        self.assertEqual(len(updated["applied_edits"]), 1)
        self.assertEqual(updated["model_requests"], 0)
        # Clearing all edits returns original text cleanly and exports without edits.
        cleared = reapply_selected({
            "text": d["source_text"], "plan": plan, "selected": [],
            "mode": "personal", "persona": "editor", "style": "keep", "backend": "demo",
        })
        self.assertEqual(cleared["text"], d["source_text"])
        self.assertEqual(cleared["status"], "unchanged")
        self.assertEqual(len(cleared["applied_edits"]), 0)
        status, _, docx_empty = self.post("/api/export", {"report": cleared, "format": "docx"})
        self.assertEqual(status, 200)
        self.assertTrue(zipfile.is_zipfile(io.BytesIO(docx_empty)))

    def test_disclose_and_export_http_endpoints(self):
        d = demo()
        status, _, raw = self.post("/api/disclose", {"report": d, "preset": "elsevier"})
        self.assertEqual(status, 200)
        payload = json.loads(raw)
        self.assertEqual(payload["preset"]["id"], "elsevier")
        self.assertFalse(payload["provenance"]["author_reviewed"])

        # Falsy non-strings and style-with-terms are strictly rejected.
        self.assertEqual(self.post("/api/export", {"report": d, "format": "docx", "author": []})[0], 400)
        self.assertEqual(self.post("/api/disclose", {"report": d, "preset": 123})[0], 400)
        self.assertEqual(self.post("/api/jobs", {"action": "style", "text": d["source_text"], "backend": "codex",
                                                 "allow_model": True, "terms": ["x"]})[0], 400)

        status, ctype, html_raw = self.post("/api/export", {"report": d, "format": "html", "preset": "nature"})
        self.assertEqual(status, 200)
        self.assertIn("text/html", ctype)
        self.assertIn("<!doctype html>", html_raw.decode("utf-8"))

        status, ctype, docx_raw = self.post("/api/export", {"report": d, "format": "docx"})
        self.assertEqual(status, 200)
        self.assertIn("wordprocessingml", ctype)
        self.assertTrue(zipfile.is_zipfile(io.BytesIO(docx_raw)))


if __name__ == "__main__":
    unittest.main()
