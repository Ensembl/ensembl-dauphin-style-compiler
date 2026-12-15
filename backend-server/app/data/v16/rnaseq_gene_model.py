"""BED12 gene models for the RNA-seq detail and overview renderer."""

from hashlib import sha256

from command.coremodel import DataAccessor, DataHandler, Panel
from command.exceptionres import DataException
from data.v16.dataalgorithm import data_algorithm
from data.v16.rnaseq_features import bed_score, feature_rows, score_shade


def bed12_blocks(start: int, end: int, fields: list[str]):
    if len(fields) < 9:
        raise DataException("RNA-seq gene models require BED12 exon blocks")

    name = fields[0]
    try:
        thick_start, thick_end = map(int, fields[3:5])
        count = int(fields[6])
        sizes = [int(value) for value in fields[7].removesuffix(",").split(",")]
        offsets = [int(value) for value in fields[8].removesuffix(",").split(",")]
    except ValueError as error:
        raise DataException(
            f"Invalid BED12 coordinates for RNA-seq model {name}"
        ) from error

    if not (count > 0 and len(sizes) == count == len(offsets)):
        raise DataException(f"Invalid BED12 block count for RNA-seq model {name}")

    blocks = [
        (start + offset, start + offset + size) for offset, size in zip(offsets, sizes)
    ]
    if (
        not start <= thick_start <= thick_end <= end
        or blocks[0][0] != start
        or blocks[-1][1] != end
        or any(left >= right for left, right in blocks)
        or any(left[1] > right[0] for left, right in zip(blocks, blocks[1:]))
    ):
        raise DataException(f"Invalid BED12 block bounds for RNA-seq model {name}")
    return blocks, thick_start, thick_end


def gene_model_overview(rows, panel_start: int, panel_end: int):
    starts, ends, shades = [], [], []
    for start, end, rest in sorted(rows):
        start, end = max(start, panel_start), min(end, panel_end)
        if start >= end:
            continue
        shade = score_shade(bed_score(rest))
        if ends and start <= ends[-1]:
            ends[-1] = max(end, ends[-1])
            shades[-1] = max(shade, shades[-1])
        else:
            starts.append(start)
            ends.append(end)
            shades.append(shade)
    return {"summary_start": starts, "summary_end": ends, "summary_shade": shades}


class RNASeqGeneModelDataHandler(DataHandler):
    def process_data(
        self, data_accessor: DataAccessor, panel: Panel, scope: dict, accept: str
    ) -> dict:
        chrom, rows = feature_rows(data_accessor, panel, self.get_datafile(scope))
        strings = {key: [] for key in ("chr", "name", "strand", "score", "id")}
        numbers = {
            key: []
            for key in (
                "start",
                "end",
                "shade",
                "exon_start",
                "exon_end",
                "exon_model",
                "thick_start",
                "thick_end",
                "thick_model",
                "summary_start",
                "summary_end",
                "summary_shade",
            )
        }

        if self.get_scope(scope, "summary") == "true":
            numbers.update(
                gene_model_overview(
                    rows, max(0, panel.start), min(panel.end, chrom.size)
                )
            )
        else:
            for model, (start, end, rest) in enumerate(sorted(set(rows))):
                fields = rest.split("\t", 9)
                blocks, thick_start, thick_end = bed12_blocks(start, end, fields)
                name, score, strand = fields[:3]
                strings["chr"].append(chrom.name)
                strings["name"].append(name)
                strings["strand"].append(strand)
                strings["score"].append(score)
                strings["id"].append(
                    sha256(f"{chrom.name}\0{start}\0{end}\0{rest}".encode()).hexdigest()
                )
                numbers["start"].append(start)
                numbers["end"].append(end)
                numbers["shade"].append(score_shade(score))

                for left, right in blocks:
                    numbers["exon_start"].append(left)
                    numbers["exon_end"].append(right)
                    numbers["exon_model"].append(model)
                    coding_start, coding_end = (
                        max(left, thick_start),
                        min(right, thick_end),
                    )
                    if coding_start < coding_end:
                        numbers["thick_start"].append(coding_start)
                        numbers["thick_end"].append(coding_end)
                        numbers["thick_model"].append(model)

        return {
            **{key: data_algorithm("SZ", values) for key, values in strings.items()},
            **{key: data_algorithm("NDZRL", values) for key, values in numbers.items()},
        }
