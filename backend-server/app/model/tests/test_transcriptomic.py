import copy
import unittest
from unittest.mock import Mock

from model.expansions import Expansions
from model.tracks import ExpansionMetadataError


class MetadataCache:
    def __init__(self):
        self.entries = {}

    def get_metadata(self, key):
        return copy.deepcopy(self.entries.get(tuple(key)))

    def set_metadata(self, key, value):
        self.entries[tuple(key)] = copy.deepcopy(value)


class TranscriptomicRegistrationTests(unittest.TestCase):
    def setUp(self):
        self.track_api = Mock(_host="https://tracks.example")
        self.expansion = Expansions(self.track_api)
        self.cache = MetadataCache()
        self.catalogue = {
            "genome_id": "genome",
            "track_count": 2,
            "selections": [
                {
                    "selection_id": f"RUN{i}",
                    "track_products": [
                        {
                            "track_type": "bigwig",
                            "track_id": f"coverage-{i}",
                            "display_label": f"RUN{i} - Coverage forward",
                        }
                    ],
                }
                for i in range(2)
            ],
        }
        self.rendering = [
            {
                "track_id": f"coverage-{i}",
                "label": f"RUN{i} - Coverage forward",
                "lane_order": i,
                "genome_id": "genome",
                "dataset_id": f"dataset-{i}",
                "display_order": 2000,
                "datafiles": {"rnaseq-coverage": f"tracks/run{i}.bw"},
                "settings": {"rnaseq-coverage": {"scales": [0, 100, 3]}},
            }
            for i in range(2)
        ]
        self.track_api.get_transcriptomic_configuration.side_effect = lambda *_: (
            copy.deepcopy(self.catalogue)
        )
        self.track_api.get_tracks.side_effect = lambda *_: copy.deepcopy(self.rendering)
        self.track_api.get_track.side_effect = lambda track_id: copy.deepcopy(
            next(record for record in self.rendering if record["track_id"] == track_id)
        )

    def test_one_catalogue_registers_independent_lanes_and_one_shared_furniture(self):
        tracks = self.expansion.register_track("coverage-0", self.cache)
        self.assertEqual(len(tracks._tracks), 3)
        for i in range(2):
            lane = tracks._tracks[f"coverage-{i}-rnaseq-coverage"]
            self.assertEqual(lane._triggers, [("track", "expand", f"coverage-{i}")])
            self.assertIn(("track_name", f"RUN{i} - Coverage forward"), lane._values)
            self.assertIn(("datafile", f"tracks/run{i}.bw"), lane._values)
            self.assertIn(("lane_order", i), lane._values)
            self.assertIn(("group_id", "transcriptomic-genome"), lane._values)
            self.assertIn(
                ("name", ("track", "expand", f"coverage-{i}", "name")), lane._settings
            )
            self.assertEqual(lane._scales, [0, 100, 3])
        furniture = tracks._tracks["transcriptomic-genome"]
        self.assertEqual(furniture._program_name, "transcriptomic-furniture")
        self.assertEqual(
            furniture._triggers,
            [("track", "expand", f"coverage-{i}") for i in range(2)],
        )
        # Packed responses must retain both lane models and exactly one furniture model.
        self.assertEqual(len(tracks.dump_for_wire()[0]["program_name"]), 3)

    def test_cached_members_need_no_more_track_api_requests(self):
        first = self.expansion.register_track("coverage-0", self.cache)
        second = self.expansion.register_track("coverage-1", self.cache)
        self.assertEqual(list(first._tracks), list(second._tracks))
        self.track_api.get_track.assert_called_once_with("coverage-0")
        self.track_api.get_transcriptomic_configuration.assert_called_once_with(
            "genome"
        )
        self.track_api.get_tracks.assert_called_once_with(["coverage-0", "coverage-1"])

    def test_any_product_can_register_and_cache_the_whole_mixed_catalogue(self):
        programs = [
            ("rnaseq-coverage", "bigwig", "Coverage forward", "bw"),
            ("rnaseq-gene-model", "bigbed", "Gene model", "bb"),
            ("rnaseq-splice-junction", "bigbed", "Splice junction", "bb"),
        ]
        self.catalogue["track_count"] = 3
        self.catalogue["selections"] = []
        self.rendering = []
        for i, (program, file_format, label, extension) in enumerate(programs):
            settings = {program: {"scales": [0, 100, 3]}}
            if program == "rnaseq-gene-model":
                settings = {
                    program: {"scales": [0, 18, 3]},
                    f"{program}-summary": {"scales": [19, 100, 4]},
                }
            elif file_format == "bigbed":
                settings = {
                    program: {"scales": [0, 23, 3]},
                    f"{program}-summary": {"scales": [24, 100, 4]},
                }
            self.catalogue["selections"].append(
                {
                    "selection_id": f"selection-{i}",
                    "track_products": [
                        {
                            "track_id": f"track-{i}",
                            "track_type": file_format,
                        }
                    ],
                }
            )
            self.rendering.append(
                {
                    "track_id": f"track-{i}",
                    "label": f"RUN - {label}",
                    "lane_order": i,
                    "genome_id": "genome",
                    "dataset_id": f"dataset-{i}",
                    "display_order": 2000,
                    "datafiles": {program: f"tracks/product/run.{extension}"},
                    "settings": settings,
                }
            )
        for requested in range(3):
            with self.subTest(first_program=programs[requested][0]):
                cache = MetadataCache()
                self.track_api.reset_mock()
                tracks = self.expansion.register_track(f"track-{requested}", cache)
                self.assertEqual(len(tracks._tracks), 6)
                for i, (program, _, label, _) in enumerate(programs):
                    lane = tracks._tracks[f"track-{i}-{program}"]
                    self.assertEqual(
                        lane._triggers, [("track", "expand", f"track-{i}")]
                    )
                    self.assertIn(("track_name", f"RUN - {label}"), lane._values)
                    self.assertIn(("lane_order", i), lane._values)
                    self.assertEqual(lane._program_name, program)
                    if program == "rnaseq-coverage":
                        self.assertIn(("viewport", ("viewport-range",)), lane._settings)
                    else:
                        summary = tracks._tracks[f"track-{i}-{program}-summary"]
                        self.assertNotIn(
                            ("viewport", ("viewport-range",)), lane._settings
                        )
                        if program == "rnaseq-gene-model":
                            self.assertEqual(lane._scales, [0, 18, 3])
                            self.assertEqual(summary._scales, [19, 100, 4])
                        else:
                            self.assertEqual(lane._scales, [0, 23, 3])
                            self.assertEqual(summary._scales, [24, 100, 4])
                        self.assertEqual(summary._program_name, program)
                        self.assertEqual(summary._triggers, lane._triggers)
                        self.assertEqual(summary._settings, lane._settings)
                        self.assertEqual(
                            dict(summary._values),
                            {**dict(lane._values), "summary": True},
                        )
                for i in range(3):
                    self.expansion.register_track(f"track-{i}", cache)
                self.track_api.get_track.assert_called_once_with(f"track-{requested}")
                self.track_api.get_transcriptomic_configuration.assert_called_once_with(
                    "genome"
                )
                self.track_api.get_tracks.assert_called_once_with(
                    [f"track-{i}" for i in range(3)]
                )

    def test_product_format_must_match_the_renderer(self):
        self.catalogue["selections"][0]["track_products"][0]["track_type"] = "bigbed"
        with self.assertRaisesRegex(ExpansionMetadataError, "format does not match"):
            self.expansion.register_track("coverage-0", self.cache)
        self.assertEqual(self.cache.entries, {})

    def test_api_sources_have_separate_cache_entries(self):
        self.expansion.register_track("coverage-0", self.cache)
        self.track_api._host = "https://other.example"
        self.expansion.register_track("coverage-1", self.cache)
        self.assertEqual(self.track_api.get_track.call_count, 2)
        self.assertEqual(self.track_api.get_transcriptomic_configuration.call_count, 2)
        self.assertEqual(self.track_api.get_tracks.call_count, 2)

        self.track_api._host = "https://tracks.example"
        self.expansion.register_track("coverage-1", self.cache)
        self.assertEqual(self.track_api.get_track.call_count, 2)
        self.assertEqual(self.track_api.get_tracks.call_count, 2)

    def test_genomes_have_separate_catalogues(self):
        self.expansion.register_track("coverage-0", self.cache)
        self.catalogue["genome_id"] = "other-genome"
        for selection in self.catalogue["selections"]:
            for product in selection["track_products"]:
                product["track_id"] = "other-" + product["track_id"]
        for record in self.rendering:
            record["genome_id"] = "other-genome"
            record["track_id"] = "other-" + record["track_id"]

        other = self.expansion.register_track("other-coverage-0", self.cache)
        self.assertIn("transcriptomic-other-genome", other._tracks)
        first = self.expansion.register_track("coverage-1", self.cache)
        self.assertIn("transcriptomic-genome", first._tracks)
        self.assertNotIn("transcriptomic-other-genome", first._tracks)
        self.assertEqual(self.track_api.get_track.call_count, 2)
        self.assertEqual(self.track_api.get_transcriptomic_configuration.call_count, 2)
        self.assertEqual(self.track_api.get_tracks.call_count, 2)

    def test_catalogue_cache_is_shared_between_expansion_instances(self):
        first = self.expansion.register_track("coverage-0", self.cache)
        other_expansion = Expansions(self.track_api)
        second = other_expansion.register_track("coverage-1", self.cache)
        self.assertEqual(list(first._tracks), list(second._tracks))
        self.track_api.get_track.assert_called_once_with("coverage-0")
        self.track_api.get_transcriptomic_configuration.assert_called_once_with(
            "genome"
        )
        self.track_api.get_tracks.assert_called_once_with(["coverage-0", "coverage-1"])

    def test_reversed_catalogue_order_does_not_change_registration(self):
        first = self.expansion.register_track("coverage-0")
        self.catalogue["selections"].reverse()
        self.rendering.reverse()
        second = self.expansion.register_track("coverage-0")
        self.assertEqual(list(first._tracks), list(second._tracks))

    def test_invalid_catalogues_are_not_partially_cached(self):
        for change in (
            "unsafe_path",
            "missing_settings",
            "same_priority",
            "missing_member",
            "wrong_count",
            "wrong_genome",
        ):
            with self.subTest(change=change):
                broken = copy.deepcopy(self.catalogue)
                rendering = copy.deepcopy(self.rendering)
                record = rendering[1]
                if change == "unsafe_path":
                    record["datafiles"]["rnaseq-coverage"] = "../bad.bw"
                elif change == "missing_settings":
                    del record["settings"]
                elif change == "same_priority":
                    record["lane_order"] = 0
                elif change == "missing_member":
                    broken["selections"][0]["track_products"][0]["track_id"] = (
                        "different"
                    )
                elif change == "wrong_genome":
                    record["genome_id"] = "other"
                else:
                    broken["track_count"] = 3
                self.track_api.get_transcriptomic_configuration.side_effect = None
                self.track_api.get_transcriptomic_configuration.return_value = broken
                self.track_api.get_tracks.side_effect = None
                self.track_api.get_tracks.return_value = rendering
                with self.assertRaises(ExpansionMetadataError):
                    self.expansion.register_track("coverage-0", self.cache)
                self.assertEqual(self.cache.entries, {})


if __name__ == "__main__":
    unittest.main()
