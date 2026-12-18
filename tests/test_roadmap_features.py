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
from clearwrite.model_cli import CLIInfo, CODEX_DISABLED_FEATURES, _command, cli_info
from clearwrite.styles import conformance
from clearwrite.ui import PAGE, Server, demo, reapply_selected


class StabilityTests(unittest.TestCase):
    def run_discovery(self, features_out):
        cli_info.cache_clear()
        results = [
            subprocess.CompletedProcess([], 0, b"--ignore-user-config --output-schema --ephemeral", b""),
            subprocess.CompletedProcess([], 0, b"codex 0.200.0\n", b""),
            subprocess.CompletedProcess([], 0, features_out, b""),
        ]
        try:
            with patch("clearwrite.model_cli._native_candidates", return_value=[("codex",)]), \
                 patch("clearwrite.model_cli.subprocess.run", side_effect=results):
                return cli_info("codex")
        finally:
            cli_info.cache_clear()

    def test_codex_discovery_fails_closed_when_any_restricted_feature_is_missing(self):
        # A renamed feature could stay enabled under its new name, so a partial list is refused.
        partial = "".join(f"{name} stable false\n" for name in CODEX_DISABLED_FEATURES[:-1]) + "future_feature stable true\n"
        info = self.run_discovery(partial.encode())
        self.assertIsNotNone(info)
        self.assertFalse(info.supported)

    def test_codex_discovery_disables_every_restricted_feature(self):
        full = "".join(f"{name} stable true\n" for name in CODEX_DISABLED_FEATURES)
        info = self.run_discovery(full.encode())
        self.assertTrue(info.supported)
        cmd = _command(info, Path(tempfile.gettempdir()), None)
        for name in CODEX_DISABLED_FEATURES:
            self.assertIn(name, cmd)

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
        # Springer Nature pages disagree on copy-editing declarations, so never claim an exemption.
        self.assertEqual(out["guidance"]["status"], "check_threshold")
        self.assertEqual(build_disclosure(report, preset="icml")["guidance"]["status"], "usually_exempt")
        self.assertEqual(build_disclosure(report, preset="kci")["guidance"]["status"], "check_threshold")
        stm_statement = build_disclosure(report, preset="stm")["statement_en"]
        self.assertIn("STM category: refine, correct, edit, or format", stm_statement)
        self.assertIn("ClearWrite intervention level", stm_statement)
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


class CrossReviewRegressionTests(unittest.TestCase):
    """Regressions from the 2026-12-18 cross-review of the roadmap branch."""

    def report(self):
        return DisclosureAndExportTests.sample_report(self)

    def test_huge_integer_rate_is_an_input_error_not_overflow(self):
        report = self.report()
        report["change_statistics"]["rate_percent"] = 10 ** 400
        with self.assertRaises(InputError):
            build_disclosure(report)
        with self.assertRaises(InputError):
            export_html_proof(report)

    def test_html_export_rejects_wrong_container_types_instead_of_emptying_them(self):
        for key, bad in (("change_statistics", []), ("notes", False), ("rejected_edits", {}), ("changes", "x")):
            report = self.report()
            report[key] = bad
            with self.subTest(key=key), self.assertRaises(InputError):
                export_html_proof(report)

    def test_html_export_shows_non_string_replacement_instead_of_deletion(self):
        report = self.report()
        report["changes"][0]["replacement"] = 10
        doc = export_html_proof(report)
        self.assertIn("<td class='repl'>10</td>", doc)

    def test_docx_rejects_reversed_or_mistyped_offsets(self):
        for edit in ({"start": 2, "end": 1, "original": "", "replacement": "X"},
                     {"start": "0", "end": 1, "original": "이", "replacement": "X"}):
            report = self.report()
            report["applied_edits"] = [report["applied_edits"][0], edit]
            with self.subTest(edit=edit), self.assertRaises(InputError):
                export_docx_tracked(report)
        for key, bad in (("applied_edits", {}), ("notes", False)):
            report = self.report()
            report[key] = bad
            with self.subTest(key=key), self.assertRaises(InputError):
                export_docx_tracked(report)

    def test_disclosure_statements_scope_negative_claims_to_this_tool(self):
        report = self.report()
        for preset in PRESETS:
            out = build_disclosure(report, preset=preset)
            with self.subTest(preset=preset):
                self.assertNotIn("No scientific content", out["statement_en"])
                self.assertNotIn("were AI-generated", out["statement_en"])
        det = {**report, "backend": "builtin"}
        out = build_disclosure(det)
        self.assertIn("in this ClearWrite step", out["statement_en"])
        self.assertNotIn("used on this manuscript", out["statement_en"])

    def test_icml_statement_distinguishes_unavailable_from_failed_checks(self):
        report = self.report()
        report["verification"] = {k: v for k, v in report["verification"].items() if k != "passed"}
        out = build_disclosure(report, preset="icml")
        self.assertIn("result is unavailable", out["statement_en"])
        self.assertIn("확인할 수 없으므로", out["statement_ko"])
        self.assertNotIn("통과되지 않았으므로", out["statement_ko"])

    def test_local_reapply_without_edits_does_not_claim_ai_review(self):
        from clearwrite.disclosure import stm_classification
        self.assertEqual(stm_classification("proofreader", "local", 0)["level"], "unknown_origin_no_edits")
        out = build_disclosure({**self.report(), "backend": "local", "applied_edits": []})
        self.assertNotIn("AI-assisted review", out["statement_en"])
        self.assertEqual(out["guidance"]["status"], "check_threshold")

    def test_unspecified_persona_guidance_does_not_assert_restructuring(self):
        report = {**self.report(), "persona": {"id": "custom-x"}}
        out = build_disclosure(report)
        self.assertEqual(out["guidance"]["status"], "check_threshold")
        self.assertNotIn("modifies phrasing", out["guidance"]["en"])

    def test_preset_listing_returns_copies(self):
        from clearwrite.disclosure import list_presets
        list_presets()[0].clear()
        self.assertTrue(list_presets()[0])
        build_disclosure(self.report())["preset"].clear()
        self.assertTrue(PRESETS["stm"])

    def test_hedging_guard_detects_swapped_certainty(self):
        text = "Method A appears reliable. Method B is definitely reliable."
        swapped = "Method A is definitely reliable. Method B appears reliable."
        self.assertIn("academic_hedging_changed", verify(text, swapped, guard_hedging=True)["failures"])
        ko = "연구진은 이를 효과로 추정했다."
        self.assertNotIn("academic_hedging_changed",
                         verify(ko, "연구진은 이를 효과로 추정하였다.", guard_hedging=True)["failures"])

    def test_math_and_citation_protection_edge_cases(self):
        def kinds(text):
            return [(text[a:b], k) for a, b, k in protected_spans(text)]
        self.assertIn(("$x + \\text{\\$5}$", "math"), kinds("식 $x + \\text{\\$5}$ 끝"))
        self.assertEqual(kinds("$5/$10 가격"), [])
        self.assertIn(("(García, 2020)", "citation"), kinds("(García, 2020) 결과"))

    def test_sentence_splitter_edges_and_linear_time(self):
        from clearwrite.styles import _iter_sentences
        def spans(text):
            return [text[a:b] for a, b in _iter_sentences(text)]
        self.assertEqual(spans("이 결과의 출처는 Kim et al.\n"), ["이 결과의 출처는 Kim et al."])
        self.assertEqual(spans("E.g. 다음과 같습니다."), ["E.g. 다음과 같습니다."])
        self.assertEqual(spans("측정은 10 ms. 끝."), ["측정은 10 ms.", " 끝."])
        import time
        started = time.perf_counter()
        self.assertEqual(len(spans("Fig. " * 20000 + "확인했다.")), 1)
        self.assertLess(time.perf_counter() - started, 5)

    def test_reapply_requires_mode_and_origin_and_drops_model_for_preserve(self):
        d = demo()
        base = {"text": d["source_text"], "plan": d["proposed_plan"], "selected": [1],
                "persona": "editor", "style": "keep", "backend": "demo"}
        with self.assertRaises(InputError):
            reapply_selected(base)  # mode omitted
        with self.assertRaises(InputError):
            reapply_selected({**base, "mode": "personal", "backend": None})
        kept = reapply_selected({**base, "mode": "preserve", "backend": "codex", "model": "gpt-x"})
        self.assertEqual(kept["backend"], "preserve")
        self.assertIsNone(kept["model"])

    def test_failed_exclusive_write_leaves_no_partial_file(self):
        from clearwrite import io as cw_io
        class Boom(Exception):
            pass
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "out.docx"
            real_fdopen = cw_io.os.fdopen
            def failing_fdopen(fd, *args, **kwargs):
                handle = real_fdopen(fd, *args, **kwargs)
                def write(_data):
                    raise Boom()
                handle.write = write
                return handle
            with patch.object(cw_io.os, "fdopen", failing_fdopen), self.assertRaises(Boom):
                cw_io.write_bytes(str(target), b"data")
            self.assertFalse(target.exists())
            # A file that replaced ours at the same path is left alone.
            real_os_stat = cw_io.os.stat
            def swapped_stat(path, *args, **kwargs):
                result = real_os_stat(path, *args, **kwargs)
                if Path(path) == target:
                    return cw_io.os.stat_result((result.st_mode, result.st_ino + 1) + tuple(result)[2:])
                return result
            with patch.object(cw_io.os, "fdopen", failing_fdopen), patch.object(cw_io.os, "stat", swapped_stat), \
                    self.assertRaises(Boom):
                cw_io.write_bytes(str(target), b"data")
            self.assertTrue(target.exists())
            target.unlink()
            cw_io.write_bytes(str(target), b"data")
            self.assertEqual(target.read_bytes(), b"data")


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
