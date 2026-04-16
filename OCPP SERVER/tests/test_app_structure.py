from __future__ import annotations

import unittest

from src.csms.main import create_app


class AppStructureTests(unittest.TestCase):
    def test_routes_are_registered(self) -> None:
        app = create_app()
        paths = {getattr(route, "path", "") for route in app.routes}
        self.assertIn("/health", paths)
        self.assertIn("/admin", paths)
        self.assertIn("/api/charge-points", paths)
        self.assertIn("/ocpp/{charge_point_id}", paths)


if __name__ == "__main__":
    unittest.main()
