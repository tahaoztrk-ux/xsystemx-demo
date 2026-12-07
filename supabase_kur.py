"""Demo şemasını Supabase Postgres veritabanına kurar."""

from pathlib import Path

from dotenv import load_dotenv

from erp.pg import install_schema


load_dotenv(Path(__file__).resolve().parent / '.env')
count = install_schema()
print(f'{count} ifade kuruldu.')
