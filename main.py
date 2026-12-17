"""
Main entry point for Vidal Health Non-Voice Cognitive / Email Quality Audit.

    python main.py trino [--date YYYY-MM-DD]   scheduled run: Trino (queries/audit_cases.sql) -> audit -> MySQL + Excel
    python main.py <file.csv | file.xlsx>      manual run on a file -> audit -> MySQL + Excel
    python main.py                             trino when TRINO_USER is set, else the sample file
    python main.py setup ...                   Step 1 data setup (data_setup.py)
    --resume                                   continue from the last checkpoint

Credentials (Trino, MySQL, AI Gateway) are read from .env (see .env.example).
"""
import argparse
import sys
import os
from typing import Optional
import pandas as pd

from helper import AuditPipeline

def non_voice_audit(source: str = 'excel', file_path: str = 'Sample Cases\\Audit Master New.csv') -> Optional[pd.DataFrame]:
    """
    Backward-compatible function entry point delegating to AuditPipeline.
    """
    pipeline = AuditPipeline()
    return pipeline.run(source=source, file_path=file_path)


def main():
    """CLI execution entry point."""
    # Step 1: build the Audit Base  (python main.py setup --help)
    if sys.argv[1:2] == ['setup']:
        from data_setup import run_setup_cli
        sys.exit(run_setup_cli(sys.argv[2:]))

    parser = argparse.ArgumentParser(prog='python main.py', description='Non-Voice email quality audit.')
    parser.add_argument('source', nargs='?', help="'trino', or a CSV / Excel file to audit")
    parser.add_argument('file_type', nargs='?', help=argparse.SUPPRESS)  # optional: csv / excel
    parser.add_argument('--date', help='trino only: {data_date} in the query, YYYY-MM-DD (default: yesterday, IST)')
    parser.add_argument('--resume', action='store_true', help='continue from the last checkpoint')
    args = parser.parse_args()

    pipeline = AuditPipeline(resume=args.resume)

    if args.source:
        if args.source in ['trino', 'trino_base', 'trino_report']:
            pipeline.run(source=args.source, run_date=args.date)
        else:
            src = args.file_type or ('csv' if args.source.endswith('.csv') else 'excel')
            pipeline.run(source=src, file_path=args.source)
    else:
        try:
            from config import trinoUser
        except Exception:
            trinoUser = ""

        # Default to trino if credentials exist, or fallback to sample CSV/Excel
        if os.getenv("TRINO_USER") or (trinoUser and len(trinoUser) > 1):
            pipeline.run(source='trino', run_date=args.date)
        elif os.path.exists(os.path.join('Sample Cases', 'Claim Status.csv')):
            pipeline.run(source='csv', file_path=os.path.join('Sample Cases', 'Claim Status.csv'))
        elif os.path.exists('Book3.xlsx'):
            pipeline.run(source='excel', file_path='Book3.xlsx')
        else:
            pipeline.run(source='trino', run_date=args.date)


if __name__ == "__main__":
    main()
