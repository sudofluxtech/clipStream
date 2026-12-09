"""Locust load test for ClipStream.

Run from any machine with Docker (e.g. the cloud VM):

  docker run --rm -p 8089:8089 -v "$PWD/loadtests:/mnt/locust" locustio/locust \
      -f /mnt/locust/locustfile.py --host https://<your-api-host>

then open http://<vm-ip>:8089. Or headless, saving CSV results:

  docker run --rm -v "$PWD/loadtests:/mnt/locust" locustio/locust \
      -f /mnt/locust/locustfile.py --host https://<your-api-host> \
      --headless -u 100 -r 10 -t 5m --csv /mnt/locust/results/run1

Traffic mix: most users browse (read-heavy, like a real video app); a few log in
and like videos. Commenting is rare because each comment calls Azure AI Language
(free tier has a monthly quota).
"""
import random
import uuid

from locust import HttpUser, between, task

PASSWORD = "Load-test-Pass-2026!"


class Viewer(HttpUser):
    """Anonymous visitor scrolling the feed and opening videos."""

    weight = 4
    wait_time = between(1, 3)

    def on_start(self):
        self.video_ids = []

    @task(5)
    def browse_feed(self):
        response = self.client.get("/api/videos/", name="GET /api/videos/")
        if response.ok:
            data = response.json()
            self.video_ids = [v["id"] for v in data.get("results", [])] or self.video_ids
            if data.get("next") and random.random() < 0.3:
                self.client.get(data["next"], name="GET /api/videos/?cursor=")

    @task(3)
    def open_video(self):
        if self.video_ids:
            video_id = random.choice(self.video_ids)
            self.client.get(f"/api/videos/{video_id}/", name="GET /api/videos/[id]/")
            self.client.get(f"/api/videos/{video_id}/comments/", name="GET /api/videos/[id]/comments/")

    @task(1)
    def health(self):
        self.client.get("/api/health/", name="GET /api/health/")


class ActiveUser(HttpUser):
    """Registered user who browses and likes videos."""

    weight = 1
    wait_time = between(2, 5)

    def on_start(self):
        username = f"load_{uuid.uuid4().hex[:10]}"
        self.client.post(
            "/api/auth/register/",
            json={"username": username, "email": f"{username}@example.com", "password": PASSWORD},
            name="POST /api/auth/register/",
        )
        response = self.client.post(
            "/api/auth/token/", json={"username": username, "password": PASSWORD}, name="POST /api/auth/token/"
        )
        token = response.json().get("access") if response.ok else None
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}
        self.video_ids = []

    @task(4)
    def browse(self):
        response = self.client.get("/api/videos/", headers=self.headers, name="GET /api/videos/ (auth)")
        if response.ok:
            self.video_ids = [v["id"] for v in response.json().get("results", [])]

    @task(2)
    def like_toggle(self):
        if self.video_ids and self.headers:
            video_id = random.choice(self.video_ids)
            self.client.post(f"/api/videos/{video_id}/like/", headers=self.headers, name="POST /api/videos/[id]/like/")
            self.client.delete(
                f"/api/videos/{video_id}/like/", headers=self.headers, name="DELETE /api/videos/[id]/like/"
            )

    @task(1)
    def profile(self):
        self.client.get("/api/auth/me/", headers=self.headers, name="GET /api/auth/me/")
