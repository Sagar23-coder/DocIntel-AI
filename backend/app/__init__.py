# Load private local settings before importing any service. Existing environment wins.
from pathlib import Path
from dotenv import load_dotenv
import os
if os.getenv("DOCINTEL_PARSER_CHILD")!="1": load_dotenv(Path(__file__).resolve().parents[2] / '.env', override=False)
