import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from command.datacmd import make_handlers_for_version
from command.exceptionres import DataException
from data.v16.dataalgorithm import data_algorithm
from data.v16.rnaseq_gene_model import RNASeqGeneModelDataHandler


class RNASeqGeneModelTests(unittest.TestCase):
    def setUp(self):
        self.handler = make_handlers_for_version(16)["rnaseq_gene_model"]
        chrom = SimpleNamespace(
            name="1", size=5000, item_filepath=Mock(return_value="item")
        )
        self.panel = SimpleNamespace(
            start=1000, end=3000, get_chrom=Mock(return_value=chrom)
        )
        self.run_model = (
            0,
            4385,
            "gene.1.0.2\t0\t+\t4385\t4385\t0\t3\t961,95,1268,\t0,2370,3117,",
        )

    def process(self, rows, summary=False):
        scope = {"datafile": ["gene_model/run.bb"], "summary": [str(summary).lower()]}
        with patch("data.v16.rnaseq_features.get_bigbed", return_value=rows) as reader:
            result = self.handler.process_data("accessor", self.panel, scope, "")
        return result, reader

    def test_complete_exon_blocks_keep_the_same_model_identity_across_panels(self):
        result, reader = self.process([self.run_model])
        reader.assert_called_once_with("accessor", "item", 1000, 3000)
        self.assertEqual(result["exon_start"], data_algorithm("NDZRL", [0, 2370, 3117]))
        self.assertEqual(result["exon_end"], data_algorithm("NDZRL", [961, 2465, 4385]))
        self.assertEqual(result["exon_model"], data_algorithm("NDZRL", [0, 0, 0]))
        self.assertEqual(result["name"], data_algorithm("SZ", ["gene.1.0.2"]))
        self.assertEqual(result["strand"], data_algorithm("SZ", ["+"]))
        self.assertEqual(result["thick_start"], data_algorithm("NDZRL", []))
        self.panel.start, self.panel.end = 3000, 6000
        adjacent, reader = self.process([self.run_model])
        reader.assert_called_once_with("accessor", "item", 3000, 5000)
        self.assertEqual(result, adjacent)

    def test_thick_interval_is_intersected_with_exons(self):
        coding_model = (2000, 2100, "example\t27\t-\t2010\t2090\t0\t2\t30,30\t0,70")
        result, _ = self.process([coding_model])
        self.assertEqual(result["thick_start"], data_algorithm("NDZRL", [2010, 2070]))
        self.assertEqual(result["thick_end"], data_algorithm("NDZRL", [2030, 2090]))
        self.assertEqual(result["thick_model"], data_algorithm("NDZRL", [0, 0]))
        self.assertEqual(result["score"], data_algorithm("SZ", ["27"]))
        self.assertEqual(result["strand"], data_algorithm("SZ", ["-"]))

    def test_overview_uses_the_model_span_without_expanding_exons(self):
        self.panel.end = 5000
        result, _ = self.process(
            [self.run_model, (4100, 4500, "overlap\t1000"), (4600, 5100, "gap\t0")],
            summary=True,
        )
        self.assertEqual(result["summary_start"], data_algorithm("NDZRL", [1000, 4600]))
        self.assertEqual(result["summary_end"], data_algorithm("NDZRL", [4500, 5000]))
        self.assertEqual(result["summary_shade"], data_algorithm("NDZRL", [7, 0]))
        self.assertEqual(result["exon_start"], data_algorithm("NDZRL", []))

    def test_empty_panel_and_invalid_blocks(self):
        self.panel.start, self.panel.end = -100, 0
        result, reader = self.process([])
        reader.assert_not_called()
        self.assertEqual(result["exon_start"], data_algorithm("NDZRL", []))
        self.panel.start, self.panel.end = 1000, 3000
        with self.assertRaisesRegex(DataException, "require BED12"):
            self.process([(1000, 1200, "junction\t36\t+\t36\t0\tGT-AG")])
        with self.assertRaisesRegex(DataException, "Invalid BED12 block bounds"):
            self.process(
                [(1000, 1200, "model\t0\t.\t1200\t1200\t0\t2\t150,100\t0,100")]
            )

    def test_endpoint_is_specific_to_v16(self):
        self.assertIsInstance(self.handler, RNASeqGeneModelDataHandler)
        self.assertNotIn("rnaseq_gene_model", make_handlers_for_version(15))
