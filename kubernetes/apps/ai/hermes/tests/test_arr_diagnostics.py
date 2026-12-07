import importlib.util
import unittest
from pathlib import Path


script = Path(__file__).resolve().parents[1] / "app/resources/arr_diagnostics.py"
spec = importlib.util.spec_from_file_location("arr_diagnostics", script)
diagnostics = importlib.util.module_from_spec(spec)
spec.loader.exec_module(diagnostics)


class QueueReasonsTests(unittest.TestCase):
    def test_headings_do_not_mask_a_pure_sample_rejection(self):
        rows = [
            {"statusMessages": [
                {"title": heading, "messages": []} for heading in diagnostics.SUMMARY_TITLES
            ] + [{"title": "sample.mkv", "messages": ["Sample"]}]},
            {"statusMessages": [{"title": "sample.mkv", "messages": ["Sample", ""]}, {}]},
            {"statusMessages": None},
        ]
        self.assertEqual({"Sample"}, diagnostics.queue_reasons(rows))

    def test_specific_titles_and_messages_are_preserved(self):
        rows = [{"statusMessages": [
            {"title": "No files found are eligible for import in /data/downloads/test/", "messages": []},
            {"title": "A general heading", "messages": ["Not enough free space", None]},
        ]}]
        self.assertEqual(
            {"Not enough free space", "No files found are eligible for import in /data/downloads/test/"},
            diagnostics.queue_reasons(rows),
        )


class DiagnoseTests(unittest.TestCase):
    def test_archive_is_more_informative_than_a_sample(self):
        finding, decision = diagnostics.diagnose({"Sample", "Found archive file, might need to be extracted"})
        self.assertIn("archive", finding)
        self.assertIn("Unpackerr", decision)

    def test_temporary_metadata_requires_every_reason_to_match(self):
        tba = "Episode has a TBA title and recently aired"
        self.assertTrue(diagnostics.temporary_metadata({tba, "Episode does not have a title and recently aired"}))
        self.assertFalse(diagnostics.temporary_metadata({tba, "Sample"}))
        self.assertFalse(diagnostics.temporary_metadata({tba, "Not enough free space"}))
        self.assertFalse(diagnostics.temporary_metadata(set()))

    def test_mismatch_reasons_ask_for_the_actual_item(self):
        cases = (
            "Found matching series via grab history, but release was matched to series by ID.",
            "Movie title mismatch, automatic import is not possible. Manual Import required.",
            "Episode 1x06 was unexpected considering the Example.S02E06 folder name",
        )
        for reason in cases:
            with self.subTest(reason=reason):
                finding, decision = diagnostics.diagnose({reason})
                self.assertRegex(finding, "match|verify")
                self.assertRegex(decision, "movie|library item")

    def test_permission_errors_take_priority_over_extraction(self):
        finding, decision = diagnostics.diagnose({
            "Failed to import episode due to permission issues.", "File is still being unpacked",
        })
        self.assertIn("permission", finding)
        self.assertIn("extraction", finding)
        self.assertIn("folders", decision)

    def test_specific_common_rejections(self):
        cases = (
            ("No space left on device", "free space"),
            ("Movie file already imported at 12/07/2026", "prior import"),
            ("Not a Custom Format upgrade for existing episode file(s).", "custom format score"),
            ("Locked file, try again later", "locked the file"),
            ("Found archive file, might need to be extracted", "archive"),
            ("Unable to determine if file is a sample", "usable media"),
            ("No files found are eligible for import in /data/downloads/torrents/complete/radarr", "no files"),
            ("C:\\downloads is not a valid local path. You may need a Remote Path Mapping.", "cannot use the path"),
        )
        for reason, text in cases:
            with self.subTest(reason=reason):
                finding, decision = diagnostics.diagnose({reason})
                self.assertIn(text, finding)
                self.assertTrue(decision)

    def test_unrecognized_reason_is_bounded_and_only_safe_evidence_is_quoted(self):
        finding, _ = diagnostics.diagnose({
            "Import failed for https://example.test/release?token=should-not-leak",
            "Unknown issue key= should-not-leak",
            "Input data unexpected\n" + "transient " * 30,
        })
        self.assertIn("Input data unexpected", finding)
        self.assertNotIn("should-not-leak", finding)
        self.assertNotIn("\n", finding)
        self.assertLess(len(finding), 160)

    def test_no_specific_status_gives_an_explicit_decision(self):
        finding, decision = diagnostics.diagnose(set())
        self.assertIn("specific import rejection", finding)
        self.assertIn("confirm the next action", decision)


if __name__ == "__main__":
    unittest.main()
