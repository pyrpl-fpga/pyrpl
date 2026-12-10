from pathlib import Path

from .notebook_runner import run_notebook

# Checks that PyRPL's asynchronous calls work in a Jupyter kernel. The notebook
# uses a simulated (_FAKE_) Red Pitaya, so the test needs no hardware.
NOTEBOOK = Path(__file__).with_name("test_notebook.ipynb")


def test_scope_notebook():
    run_notebook(NOTEBOOK, cell_timeout=60, timeout=120)
