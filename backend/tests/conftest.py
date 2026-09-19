"""Test configuration picked up automatically by pytest.

Its whole job is to make the Gemini guard unconditional. The standalone
runners at the bottom of each test file install it themselves, because
the project runs its tests as plain scripts; this covers the pytest path
so neither way of running them can reach the live API.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from no_gemini import install

install()
