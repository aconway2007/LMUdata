"""Streamlit entry point: `streamlit run run_app.py` from the project root
(keeps `lmu_analyzer` importable as a normal package)."""
from lmu_analyzer.app import main

if __name__ == "__main__":
    main()
