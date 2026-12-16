from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import pyBigWig

from command.coremodel import Panel
from command.datacmd import make_handlers_for_version
from command.exceptionres import DataException
from data.v16.dataalgorithm import data_algorithm
from data.v16.rnaseq_coverage import CoverageDataHandler


class ExpressionCoverageTests(unittest.TestCase):
    def setUp(self):
        self.chrom = SimpleNamespace(
            size=1 << 25, item_filepath=Mock(return_value="item")
        )
        self.panel = SimpleNamespace(get_chrom=Mock(return_value=self.chrom))
        self.handler = CoverageDataHandler()

    def process(self, samples, viewport=("1000", "2000")):
        with patch("data.v16.rnaseq_coverage.get_bigwig_stats") as stats:
            stats.return_value = (samples, int(viewport[0]), int(viewport[1]))
            result = self.handler.process_data(
                "accessor",
                self.panel,
                {"datafile": ["da/species/run.bw"], "viewport": viewport},
                "",
            )
        return result, stats

    def test_scaling_uses_visible_peaks_and_keeps_linear_ratios(self):
        result, stats = self.process([None, 20, 40, 80])
        stats.assert_called_once_with(
            "accessor",
            "item",
            1000,
            2000,
            consolidation="max",
            nBins=1000,
            pad=False,
            exact=True,
        )
        self.assertEqual(result["range"], data_algorithm("NRL", [1000, 2000]))
        self.assertEqual(result["values"], ["NRA", [0.0, 0.2, 0.4, 0.8]])
        self.assertEqual(result["ticks"], data_algorithm("SZ", ["0", "50", "100"]))
        self.chrom.item_filepath.assert_called_once_with("da/species/run.bw")
        panned, _ = self.process([None, 2, 4, 8], ("2000", "3000"))
        self.assertEqual(panned["values"], result["values"])
        self.assertEqual(panned["ticks"], data_algorithm("SZ", ["0", "5", "10"]))

    def test_peak_shades_use_absolute_coverage(self):
        depths = [0, 1, 10, 30, 100, 500, 2000, 8000]
        ordinary, _ = self.process(depths)
        high_peak, _ = self.process([*depths, 20000], ("2000", "3000"))
        self.assertEqual(ordinary["shade"], data_algorithm("NRL", list(range(8))))
        self.assertEqual(high_peak["shade"], data_algorithm("NRL", [*range(8), 7]))
        self.assertNotEqual(ordinary["ticks"], high_peak["ticks"])

    def test_coverage_is_not_capped_at_the_old_scale(self):
        result, _ = self.process([10000, 20001, 50000])
        self.assertEqual(result["values"], ["NRA", [0.2, 20001 / 50000, 1.0]])
        self.assertEqual(
            result["ticks"], data_algorithm("SZ", ["0", "25,000", "50,000"])
        )

    def test_sparse_bigwig_peak_survives_binning(self):
        width = 10_000_000
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "sparse.bw")
            with pyBigWig.open(path, "w") as bigwig:
                bigwig.addHeader([("1", width)])
                bigwig.addEntries(["1"], [12345], ends=[12346], values=[37.0])

            self.chrom.name = "1"
            self.chrom.size = width
            self.chrom.item_filepath.return_value = SimpleNamespace(stick=lambda: "1")
            accessor = SimpleNamespace(
                data_model=SimpleNamespace(stick=lambda _: self.chrom),
                resolver=SimpleNamespace(get=lambda _: SimpleNamespace(file=path)),
            )
            panel = Panel(["1", 0, 0])
            for start, end in ((12000, 13000), (0, width)):
                result = self.handler.process_data(
                    accessor,
                    panel,
                    {
                        "datafile": ["sparse.bw"],
                        "viewport": [str(start), str(end)],
                    },
                    "",
                )
                nonzero = [value for value in result["values"][1] if value > 0]
                self.assertEqual(nonzero, [37 / 50])

    def test_invalid_values_and_empty_regions_keep_the_zero_axis(self):
        empty, _ = self.process([])
        self.assertEqual(empty["values"], ["NRA", []])
        invalid, _ = self.process([None, 0, -1, float("nan"), float("inf")])
        self.assertEqual(invalid["values"], ["NRA", [0.0] * 5])
        self.assertEqual(invalid["ticks"], empty["ticks"])

    def test_requests_are_clamped_at_chromosome_edges(self):
        self.chrom.size = 100
        scope = {"datafile": ["run.bw"], "viewport": ["99", "110"]}
        with patch(
            "data.v16.rnaseq_coverage.get_bigwig_stats", return_value=([10], 99, 100)
        ) as stats:
            result = self.handler.process_data("accessor", self.panel, scope, "")
            self.assertEqual(stats.call_args.args[2:], (99, 100))
            self.assertEqual(stats.call_args.kwargs["nBins"], 1)
            self.assertEqual(result["range"], data_algorithm("NRL", [99, 100]))
            stats.reset_mock()
            scope["viewport"][0] = "105"
            result = self.handler.process_data("accessor", self.panel, scope, "")
            stats.assert_not_called()
            self.assertEqual(result["range"], data_algorithm("NRL", [100, 100]))

    def test_rejects_malformed_viewport(self):
        for scope in ({}, {"viewport": ["0"]}, {"viewport": ["0", "x"]}):
            with self.assertRaisesRegex(DataException, "requires viewport bounds"):
                self.handler.process_data("accessor", self.panel, scope, "")

    def test_v16_endpoint_registration(self):
        self.assertIsInstance(
            make_handlers_for_version(16)["rnaseq_coverage"], CoverageDataHandler
        )
        self.assertNotIn("rnaseq_coverage", make_handlers_for_version(15))


if __name__ == "__main__":
    unittest.main()
