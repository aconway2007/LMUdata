"""Run the whole pipeline: raw telemetry files to the final CSV tables.

Run from the project folder:  python run_pipeline.py
"""
from pipeline import clean, export, ingest, validate


def main():
    ingest.main()    # raw files        -> data/interim/*_raw.csv
    clean.main()     # fix and label    -> data/interim/*_clean.csv
    validate.main()  # stops here with an error if the data is broken
    export.main()    # final tables     -> data/processed/*.csv


if __name__ == "__main__":
    main()
