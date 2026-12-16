"""RNA-seq splice junctions and shared feature and shading helpers."""

import math

from command.coremodel import DataHandler, DataAccessor, Panel
from command.exceptionres import DataException
from data.v16.dataalgorithm import data_algorithm
from model.bigbed import get_bigbed


SHADE_COUNT = 8
MAX_SHADE_READ_COUNT = 10_000


def read_count_shade(read_count: float) -> int:
    if not math.isfinite(read_count) or read_count <= 0:
        return 0
    strength = math.log1p(min(read_count, MAX_SHADE_READ_COUNT)) / math.log1p(
        MAX_SHADE_READ_COUNT
    )
    return round((SHADE_COUNT - 1) * strength)


def feature_rows(data_accessor: DataAccessor, panel: Panel, filename: str):
    chrom = panel.get_chrom(data_accessor)
    start, end = max(0, panel.start), min(panel.end, chrom.size)
    rows = (
        get_bigbed(data_accessor, chrom.item_filepath(filename), start, end)
        if start < end
        else []
    )
    return chrom, rows


def junction_fields(rest: str) -> tuple[str, str, int, int]:
    fields = rest.split("\t", 5)
    if len(fields) < 5:
        raise DataException(
            "RNA-seq splice junctions require BED name, strand and read counts"
        )
    name, _, strand, unique, multi = fields[:5]
    try:
        return name, strand, int(unique), int(multi)
    except ValueError as error:
        raise DataException("Invalid RNA-seq splice junction read counts") from error


def junction_segments(start, end, unique_reads, panel_start, panel_end):
    span = end - start
    height = min(span // 2, 28, 12 + 3 * round(math.log10(span)))
    steps = max(1, 2 * min(span // 2, 2 * height))
    width = 2 if unique_reads > 500 else 1
    left, y = start, 0
    # Store vertical offsets in half pixels for the two straight slopes.
    for step in range(1, steps + 1):
        right = start + span * step // steps
        next_y = -round(4 * height * min(step, steps - step) / steps)
        clipped_left, clipped_right = max(left, panel_start), min(right, panel_end)
        if clipped_left < clipped_right:
            yield (
                clipped_left,
                clipped_right,
                min(y, next_y) - width,
                max(y, next_y) + width,
            )
        left, y = right, next_y


def summarize_features(rows, panel_start: int, panel_end: int, chrom_size: int):
    """Draw one band with the darkest overlapping shade between junction boundaries."""
    events = []
    for start, end, rest in rows:
        start, end = max(0, panel_start, start), min(chrom_size, panel_end, end)
        if start >= end:
            continue
        _, _, unique_reads, _ = junction_fields(rest)
        shade = read_count_shade(unique_reads)
        events.append((start, shade, 1))
        events.append((end, shade, -1))

    starts, ends, shades = [], [], []
    active = [0] * SHADE_COUNT
    previous = panel_start
    for position, shade, change in sorted(events):
        if previous < position:
            # All events at the previous boundary apply to the span after it.
            strongest = next(
                (i for i in reversed(range(SHADE_COUNT)) if active[i]), None
            )
            if strongest is not None:
                if ends and ends[-1] == previous and shades[-1] == strongest:
                    ends[-1] = position
                else:
                    starts.append(previous)
                    ends.append(position)
                    shades.append(strongest)
            previous = position
        active[shade] += change

    return {"summary_start": starts, "summary_end": ends, "summary_shade": shades}


class RNASeqFeaturesDataHandler(DataHandler):
    def process_data(
        self, data_accessor: DataAccessor, panel: Panel, scope: dict, accept: str
    ) -> dict:
        chrom, rows = feature_rows(data_accessor, panel, self.get_datafile(scope))
        strings = {
            key: [] for key in ("chr", "name", "strand", "unique_reads", "multi_reads")
        }
        segments = {
            key: []
            for key in ("segment_start", "segment_end", "segment_top", "segment_bottom")
        }
        numbers = {
            key: []
            for key in (
                "start",
                "end",
                "shade",
                "segment_junction",
                "summary_start",
                "summary_end",
                "summary_shade",
            )
        }
        if self.get_scope(scope, "summary") == "true":
            numbers.update(summarize_features(rows, panel.start, panel.end, chrom.size))
        else:
            panel_start, panel_end = max(0, panel.start), min(panel.end, chrom.size)
            for start, end, rest in sorted(set(rows)):
                if not (0 <= start < end <= chrom.size):
                    raise DataException("Invalid RNA-seq splice junction bounds")
                name, strand, unique_reads, multi_reads = junction_fields(rest)
                junction = len(numbers["start"])
                for column, value in zip(
                    strings.values(),
                    (chrom.name, name, strand, str(unique_reads), str(multi_reads)),
                    strict=True,
                ):
                    column.append(value)
                numbers["start"].append(start)
                numbers["end"].append(end)
                numbers["shade"].append(read_count_shade(unique_reads))
                for segment in junction_segments(
                    start, end, unique_reads, panel_start, panel_end
                ):
                    for column, value in zip(segments.values(), segment, strict=True):
                        column.append(value)
                    numbers["segment_junction"].append(junction)
        return {
            **{key: data_algorithm("SZ", values) for key, values in strings.items()},
            **{
                key: data_algorithm("NDZRL", values)
                for key, values in (numbers | segments).items()
            },
        }
