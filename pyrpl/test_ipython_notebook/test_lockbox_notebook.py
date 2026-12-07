import os
from pathlib import Path

import pytest

from .notebook_runner import run_notebook

# The lockbox tests of pyrpl/test/test_lockbox.py (TestLockbox), in a Jupyter
# kernel, on the Red Pitaya given by the REDPITAYA_* environment variables.
NOTEBOOK = Path(__file__).with_name("test_lockbox.ipynb")


@pytest.mark.hardware
def test_lockbox_notebook(request):
    if "REDPITAYA_HOSTNAME" not in os.environ:
        pytest.skip("needs a Red Pitaya: set the REDPITAYA_* environment variables")
    if any("hardware_session" in item.fixturenames for item in request.session.items):
        # The notebook connects to the board, which restarts its monitor
        # server: the connection of the hardware session would be lost.
        pytest.skip("run it in its own pytest session: pytest pyrpl/test_ipython_notebook")
    run_notebook(NOTEBOOK, cell_timeout=300, timeout=1200)
