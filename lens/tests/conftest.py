import sys
from pathlib import Path

LENS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LENS / "reference"))
sys.path.insert(0, str(LENS / "tools"))
