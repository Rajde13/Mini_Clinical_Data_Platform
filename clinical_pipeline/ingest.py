"""Load the four CSV files, as text, into an in-memory database.

Raw data stays in memory: only cleaned, private tables are ever written to disk.
Each row keeps its line number so that a rejected row can be found again.
"""
import csv
import hashlib
from pathlib import Path

import pyarrow as pa

from .rules import REQUIRED_COLUMNS

BATCH_ROWS = 100_000
csv.field_size_limit(10_000_000)


class PipelineError(Exception):
    """The run cannot continue. The message is safe to show: it holds no patient data."""


def load_folder(con, folder: Path) -> dict[str, int]:
    """Create raw_<file> tables and a rejects table. Returns the rows read per file."""
    folder = Path(folder)
    if not folder.is_dir():
        raise PipelineError(f"Data folder not found: {folder}")
    missing = [f"{name}.csv" for name in REQUIRED_COLUMNS if not (folder / f"{name}.csv").is_file()]
    if missing:
        raise PipelineError(f"Missing from the data folder: {', '.join(missing)}")
    con.execute("CREATE TABLE rejects (file VARCHAR, line INTEGER, rule VARCHAR)")
    return {name: _load_file(con, folder / f"{name}.csv", name) for name in REQUIRED_COLUMNS}


def _load_file(con, path: Path, name: str) -> int:
    wanted = REQUIRED_COLUMNS[name]
    schema = pa.schema([("line", pa.int32()), ("fingerprint", pa.string())] + [(c, pa.string()) for c in wanted])
    con.execute(f"CREATE TABLE raw_{name} (line INTEGER, fingerprint VARCHAR, {', '.join(f'{c} VARCHAR' for c in wanted)})")
    malformed: list[int] = []
    rows_read = 0

    def flush(batch):
        if batch:
            columns = [pa.array(col, type=f.type) for col, f in zip(zip(*batch), schema)]
            con.register("batch", pa.Table.from_arrays(columns, schema=schema))
            con.execute(f"INSERT INTO raw_{name} SELECT * FROM batch")
            con.unregister("batch")

    with open(path, encoding="utf-8-sig", errors="replace", newline="") as handle:
        reader = csv.reader(handle)
        header = [h.strip() for h in next(reader, [])]
        absent = [c for c in wanted if c not in header]
        if absent:
            raise PipelineError(f"{path.name} is missing required columns: {', '.join(absent)}")
        positions = [header.index(c) for c in wanted]
        batch = []
        try:
            for row in reader:
                if not row:
                    continue  # empty line
                rows_read += 1
                if len(row) != len(header) or any("\ufffd" in v for v in row):
                    malformed.append(reader.line_num)
                    continue
                values = [v.strip() for v in row]
                # Covers every column, including ones not loaded, so only full repeats match.
                fingerprint = hashlib.md5("\x1f".join(values).encode()).hexdigest()
                batch.append((reader.line_num, fingerprint, *[values[i] or None for i in positions]))
                if len(batch) >= BATCH_ROWS:
                    flush(batch)
                    batch = []
        except csv.Error as error:
            raise PipelineError(f"{path.name} is not readable as CSV near line {reader.line_num}: {error}")
        flush(batch)

    if malformed:
        con.executemany(
            "INSERT INTO rejects VALUES (?, ?, 'malformed_row')", [(name, n) for n in malformed]
        )
    return rows_read
