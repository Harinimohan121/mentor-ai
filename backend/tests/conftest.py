"""Test configuration picked up automatically by pytest.

Its whole job is to make the two guards unconditional: no test reaches
the live Gemini API, and no test reaches the developer's real Supabase
project. The standalone runners at the bottom of each test file install
them too, because the project runs its tests as plain scripts; this
covers the pytest path so neither way of running them can escape.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from no_database import install as close_database
from no_gemini import install as close_gemini

close_gemini()
close_database()
