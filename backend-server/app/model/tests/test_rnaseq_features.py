import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from command.datacmd import make_handlers_for_version
from command.exceptionres import DataException
from data.v16.dataalgorithm import data_algorithm
from data.v16.rnaseq_features import (
    RNASeqFeaturesDataHandler,
    SHADE_COUNT,
    junction_segments,
    score_shade,
    summarize_features,
)

TEST_PANEL_WIDTH = 1 << 16


class RNASeqFeaturesTests(unittest.TestCase):
    def setUp(self):
        self.chrom = SimpleNamespace(
            name="1", size=1000, item_filepath=Mock(return_value="item")
        )
        self.panel = SimpleNamespace(
            start=100, end=200, get_chrom=Mock(return_value=self.chrom)
        )
        self.handler = RNASeqFeaturesDataHandler()

    def process(self, rows, summary=False):
        with patch("data.v16.rnaseq_features.get_bigbed", return_value=rows) as reader:
            result = self.handler.process_data(
                "accessor",
                self.panel,
                {
                    "datafile": ["genome/splice_junction/run.bb"],
                    "summary": [str(summary).lower()],
                },
                "",
            )
        return result, reader

    def test_junction_metadata_and_complete_overlapping_intervals(self):
        result, reader = self.process(
            [
                (50, 150, "forward\t1000\t+\t20000\t4\tGT-AG"),
                (120, 180, "reverse\t36\t-\t36\t2\tCT-AC"),
                (180, 220, "unknown\t0\t.\t0\t19\t."),
            ]
        )
        reader.assert_called_once_with("accessor", "item", 100, 200)
        self.assertEqual(result["chr"], data_algorithm("SZ", ["1"] * 3))
        self.assertEqual(result["start"], data_algorithm("NDZRL", [50, 120, 180]))
        self.assertEqual(result["end"], data_algorithm("NDZRL", [150, 180, 220]))
        self.assertEqual(
            result["name"], data_algorithm("SZ", ["forward", "reverse", "unknown"])
        )
        self.assertEqual(result["score"], data_algorithm("SZ", ["1000", "36", "0"]))
        self.assertEqual(result["shade"], data_algorithm("NDZRL", [7, 4, 0]))
        self.assertEqual(result["strand"], data_algorithm("SZ", ["+", "-", "."]))
        self.assertEqual(
            result["unique_reads"], data_algorithm("SZ", ["20000", "36", "0"])
        )
        self.assertEqual(result["multi_reads"], data_algorithm("SZ", ["4", "2", "19"]))
        self.assertEqual(result["summary_start"], data_algorithm("NDZRL", []))

    def test_triangle_joins_both_sites_with_two_linear_slopes(self):
        thin = list(junction_segments(0, 1024, "36", 0, 1024))
        thick = list(junction_segments(0, 1024, "1000", 0, 1024))
        self.assertEqual((thin[0][0], thin[-1][1]), (0, 1024))
        self.assertEqual(
            [end for _, end, _, _ in thin[:-1]], [start for start, _, _, _ in thin[1:]]
        )
        middle = len(thin) // 2
        self.assertEqual(thin[middle][0], 512)
        rising_edge = [top for _, _, top, _ in thin[:middle]]
        falling_edge = [top for _, _, top, _ in thin[middle:]]
        self.assertEqual(rising_edge, list(range(-2, -44, -1)))
        self.assertEqual(falling_edge, rising_edge[::-1])
        for (start, end, top, bottom), high in zip(thin, thick, strict=True):
            self.assertEqual(high, (start, end, top - 1, bottom + 1))
        self.assertEqual(thick, list(junction_segments(0, 1024, "20000", 0, 1024)))

    def test_overlapping_junctions_index_their_own_segments(self):
        rows = [
            (110, 111, "short\t0\t+\t0\t3\tGT-AG"),
            (110, 112, "longer\t1000\t-\t20000\t8\tCT-AC"),
        ]
        result, _ = self.process(rows)
        self.assertEqual(result["segment_junction"], data_algorithm("NDZRL", [0, 1, 1]))
        self.assertEqual(
            result["segment_start"], data_algorithm("NDZRL", [110, 110, 111])
        )
        self.assertEqual(
            result["segment_end"], data_algorithm("NDZRL", [111, 111, 112])
        )

    def test_fixed_score_shades_handle_invalid_values_and_saturate(self):
        for score in (None, "", ".", "nan", "inf", "-inf", "-5", "0"):
            self.assertEqual(score_shade(score), 0)
        shades = [score_shade(str(score)) for score in range(1001)]
        self.assertEqual(shades, sorted(shades))
        self.assertGreater(score_shade("36"), score_shade("1"))
        self.assertEqual(score_shade("1000"), SHADE_COUNT - 1)
        self.assertEqual(score_shade("20000"), SHADE_COUNT - 1)

    def test_summary_retains_zero_scores_and_uses_the_darkest_overlapping_score(self):
        result = summarize_features(
            [
                (17, 256, "zero\t0"),
                (256, 1024, "low\t1"),
                (400, 600, "high\t1000"),
            ],
            0,
            TEST_PANEL_WIDTH,
            TEST_PANEL_WIDTH,
        )
        self.assertEqual(
            result,
            {
                "summary_start": [17, 256, 400, 600],
                "summary_end": [256, 400, 600, 1024],
                "summary_shade": [0, score_shade("1"), 7, score_shade("1")],
            },
        )

    def test_summary_clips_long_intervals_at_chromosome_edges_and_ignores_nonoverlaps(
        self,
    ):
        result = summarize_features(
            [
                (-100000, 128, "left\t1000"),
                (900, 1000000, "right\t1"),
                (128, 128, "empty\t1000"),
                (-100, 0, "before\t1000"),
                (1000, 2000, "after\t1000"),
            ],
            0,
            TEST_PANEL_WIDTH,
            1000,
        )
        self.assertEqual(
            result,
            {
                "summary_start": [0, 900],
                "summary_end": [128, 1000],
                "summary_shade": [7, score_shade("1")],
            },
        )

    def test_junction_crossing_summary_panels_keeps_its_outer_boundaries(self):
        rows = [(TEST_PANEL_WIDTH - 100, TEST_PANEL_WIDTH + 100, "crossing\t36")]
        first = summarize_features(rows, 0, TEST_PANEL_WIDTH, TEST_PANEL_WIDTH * 2)
        second = summarize_features(
            rows, TEST_PANEL_WIDTH, TEST_PANEL_WIDTH * 2, TEST_PANEL_WIDTH * 2
        )
        self.assertEqual(first["summary_end"], second["summary_start"])
        self.assertEqual(first["summary_start"], [TEST_PANEL_WIDTH - 100])
        self.assertEqual(second["summary_end"], [TEST_PANEL_WIDTH + 100])
        self.assertEqual(first["summary_shade"], second["summary_shade"])

    def test_overview_switch_reduces_dense_regions_without_raw_features(self):
        self.chrom.size = TEST_PANEL_WIDTH
        self.panel.start, self.panel.end = 0, TEST_PANEL_WIDTH
        rows = [(100, 1000, f"junction-{i}\t36\t+\t36\t0\tGT-AG") for i in range(10000)]
        summary, _ = self.process(rows, summary=True)
        self.assertEqual(summary["start"], data_algorithm("NDZRL", []))
        self.assertEqual(summary["score"], data_algorithm("SZ", []))
        self.assertEqual(summary["segment_start"], data_algorithm("NDZRL", []))
        self.assertEqual(summary["summary_start"], data_algorithm("NDZRL", [100]))
        self.assertEqual(summary["summary_end"], data_algorithm("NDZRL", [1000]))

    def test_summary_merges_touching_equal_shades_and_keeps_a_one_base_gap(self):
        rows = [
            (101, 213, "first\t36"),
            (213, 221, "touching\t36"),
            (222, 974, "separated\t36"),
        ]
        result = summarize_features(rows, 0, TEST_PANEL_WIDTH, TEST_PANEL_WIDTH)
        self.assertEqual(result["summary_start"], [101, 222])
        self.assertEqual(result["summary_end"], [221, 974])
        self.assertEqual(result["summary_shade"], [score_shade("36")] * 2)

    def test_adjacent_panels_clip_the_same_roof(self):
        full = list(junction_segments(75, 500, "36", 0, 600))
        left = list(junction_segments(75, 500, "36", 0, 299))
        right = list(junction_segments(75, 500, "36", 299, 600))
        self.assertEqual(left[-1][1], right[0][0])
        self.assertEqual(left[-1][2:], right[0][2:])
        crossing = (left[-1][0], right[0][1], *left[-1][2:])
        self.assertEqual([*left[:-1], crossing, *right[1:]], full)

    def test_query_bounds_and_empty_regions(self):
        self.panel.start, self.panel.end = -50, 1500
        empty, reader = self.process([])
        reader.assert_called_once_with("accessor", "item", 0, 1000)
        self.assertEqual(empty["score"], data_algorithm("SZ", []))
        edges, _ = self.process(
            [
                (0, 1, "left\t0\t+\t0\t0\t."),
                (999, 1000, "right\t0\t-\t0\t0\t."),
            ]
        )
        self.assertEqual(edges["segment_start"], data_algorithm("NDZRL", [0, 999]))
        self.assertEqual(edges["segment_end"], data_algorithm("NDZRL", [1, 1000]))
        for start, end in ((-100, 0), (1000, 2000), (200, 200)):
            self.panel.start, self.panel.end = start, end
            result, reader = self.process([])
            reader.assert_not_called()
            self.assertEqual(result, empty)

    def test_missing_junction_fields_are_an_explicit_data_error(self):
        with self.assertRaisesRegex(DataException, "strand and read counts"):
            self.process([(100, 200, "name-only")])

    def test_v16_endpoint_registration(self):
        self.assertIsInstance(
            make_handlers_for_version(16)["rnaseq_features"], RNASeqFeaturesDataHandler
        )
        self.assertNotIn("rnaseq_features", make_handlers_for_version(15))


if __name__ == "__main__":
    unittest.main()
