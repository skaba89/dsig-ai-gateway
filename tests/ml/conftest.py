"""Les tests ML exigent l'image ML (job CI `ml`) ; ignores ailleurs."""
import pytest

pytest.importorskip("sklearn")
pytest.importorskip("ortools")
