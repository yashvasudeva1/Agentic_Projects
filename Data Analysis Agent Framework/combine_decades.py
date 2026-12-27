"""Combine the yearly CSVs in data/ into one CSV per decade in data_combined/.

Safe to re-run: every decade file is rebuilt from whatever years are downloaded.
"""
from itertools import groupby
from pathlib import Path

ROOT = Path(__file__).parent


def year_of(path):
    return int(path.stem.rsplit("_", 1)[1])


def combine(paths):
    """Join CSV files that share a header into one text with a single header."""
    header, rows = None, []
    for path in paths:
        first, *rest = path.read_text(encoding="utf-8").splitlines()
        assert header in (None, first), f"{path.name} has different columns"
        header = first
        rows += rest
    return "\n".join([header, *rows]) + "\n"


def main():
    for kind in ("daily", "hourly"):
        yearly = sorted((ROOT / "data" / kind).glob("*.csv"), key=year_of)
        folder = ROOT / "data_combined" / kind
        folder.mkdir(parents=True, exist_ok=True)
        for decade, group in groupby(yearly, key=lambda p: year_of(p) // 10 * 10):
            paths = list(group)
            (folder / f"delhi_{kind}_{decade}s.csv").write_text(combine(paths), encoding="utf-8")
            print(f"{kind} {decade}s: {len(paths)} years, {year_of(paths[0])}-{year_of(paths[-1])}")


if __name__ == "__main__":
    main()
