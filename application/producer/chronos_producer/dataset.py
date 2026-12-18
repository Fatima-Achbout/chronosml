"""Stream the credit-card CSV (header Time,V1..V28,Amount,Class) with the csv module."""
import csv
from typing import Dict, Iterator, List

EXPECTED_HEADER: List[str] = ["Time"] + ["V%d" % i for i in range(1, 29)] + ["Amount", "Class"]


class DatasetError(Exception):
    """The dataset file is missing, unreadable, empty or has the wrong header."""


def _check_header(header) -> None:
    if header is None:
        raise DatasetError("dataset is empty (no header line)")
    if [h.strip() for h in header] != EXPECTED_HEADER:
        raise DatasetError("dataset header must be: " + ",".join(EXPECTED_HEADER))


def validate_dataset(path: str) -> None:
    """Raise DatasetError unless `path` is readable, has the header and one data row."""
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.reader(fh)
            _check_header(next(reader, None))
            if next(reader, None) is None:
                raise DatasetError("dataset has no data rows")
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise DatasetError("dataset is not readable: %s" % type(exc).__name__)


def iter_rows(path: str, loop: bool = True) -> Iterator[Dict[str, str]]:
    """Yield each data row as a dict of strings; start again at the end when `loop`."""
    while True:
        count = 0
        try:
            with open(path, newline="", encoding="utf-8-sig") as fh:
                reader = csv.reader(fh)
                _check_header(next(reader, None))
                for cells in reader:
                    if not cells:
                        continue
                    count += 1
                    if len(cells) == len(EXPECTED_HEADER):
                        yield dict(zip(EXPECTED_HEADER, cells))
                    else:
                        # Wrong cell count: events.py counts it as a validation error.
                        yield {"__malformed__": str(len(cells))}
        except (OSError, UnicodeDecodeError, csv.Error) as exc:
            raise DatasetError("dataset is not readable: %s" % type(exc).__name__)
        if not loop:
            return
        if count == 0:
            raise DatasetError("dataset has no data rows")
