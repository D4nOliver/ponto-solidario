import unittest
from backend.app import app
from backend.search_service import approximate_coordinates, distance_km

class SearchUtilityTests(unittest.TestCase):
    def test_rounding(self):
        self.assertEqual(approximate_coordinates(-23.54891,-46.63882),(-23.55,-46.64))
    def test_zero_distance(self):
        self.assertAlmostEqual(distance_km(-23.5,-46.6,-23.5,-46.6),0.0,places=5)
    def test_positive_distance(self):
        value=distance_km(-23.5,-46.6,-23.51,-46.6)
        self.assertGreater(value,1.0)
        self.assertLess(value,1.2)

class ApiTests(unittest.TestCase):
    def setUp(self):
        app.config["TESTING"]=True
        self.client=app.test_client()
    def test_health(self):
        response=self.client.get("/api/health")
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.get_json()["status"],"ok")
    def test_requires_json(self):
        self.assertEqual(self.client.post("/api/search",data="query=Centro").status_code,415)
    def test_invalid_coordinates(self):
        response=self.client.post("/api/search",json={"latitude":"abc","longitude":2})
        self.assertEqual(response.status_code,400)
    def test_security_headers(self):
        response=self.client.get("/api/health")
        self.assertEqual(response.headers.get("X-Frame-Options"),"DENY")
        self.assertEqual(response.headers.get("Referrer-Policy"),"no-referrer")
        self.assertIn("geolocation=(self)",response.headers.get("Permissions-Policy",""))

if __name__ == "__main__":
    unittest.main()
