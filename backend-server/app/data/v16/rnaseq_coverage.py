"""Linear coverage plots scaled to the visible genomic interval."""

import math

from command.coremodel import DataHandler, DataAccessor, Panel
from command.exceptionres import DataException
from data.v16.dataalgorithm import data_algorithm
from data.v16.rnaseq_features import read_count_shade
from model.bigbed import get_bigwig_stats


def axis_maximum(maximum: float) -> float:
    if maximum <= 0:
        return 1.0
    magnitude = 10 ** math.floor(math.log10(maximum))
    return next(
        tick for factor in (1, 2, 2.5, 5, 10) if (tick := factor * magnitude) >= maximum
    )


class CoverageDataHandler(DataHandler):
    def process_data(
        self, data_accessor: DataAccessor, panel: Panel, scope: dict, accept: str
    ) -> dict:
        try:
            left, right = map(int, scope["viewport"])
        except (KeyError, TypeError, ValueError) as error:
            raise DataException("RNA-seq coverage requires viewport bounds") from error

        chrom = panel.get_chrom(data_accessor)
        start = max(0, min(left, chrom.size))
        end = max(start, min(right, chrom.size))
        values = []
        if start < end:
            item = chrom.item_filepath(self.get_datafile(scope))
            samples, start, end = get_bigwig_stats(
                data_accessor,
                item,
                start,
                end,
                consolidation="max",
                nBins=min(1000, end - start),
                pad=False,
                exact=True,
            )
            values = [
                value if value is not None and math.isfinite(value) and value > 0 else 0
                for value in samples
            ]
        maximum = axis_maximum(max(values, default=0))
        return {
            "values": data_algorithm("NRA", [value / maximum for value in values]),
            "shade": data_algorithm(
                "NRL", [read_count_shade(value) for value in values]
            ),
            "range": data_algorithm("NRL", [start, end]),
            "ticks": data_algorithm(
                "SZ", [f"{value:,g}" for value in (0, maximum / 2, maximum)]
            ),
        }
