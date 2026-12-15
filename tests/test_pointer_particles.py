from __future__ import annotations
from pathlib import Path
import unittest

class PointerParticleTests(unittest.TestCase):
    def test_legacy_particle_renderer_was_removed(self):
        self.assertFalse((Path(__file__).resolve().parents[1] / "mcp" / "pointer_particles.py").exists())

if __name__ == "__main__": unittest.main()
