"""Locust load test for ClipStream.

  docker run --rm -v "$PWD/loadtests:/mnt/locust" locustio/locust -f /mnt/locust/locustfile.py \
      --host https://<app>.azurewebsites.net --headless -u 25 -r 5 -t 5m --csv /mnt/locust/results/run1

Every run also writes results next to the CSV files:
  <csv>_cosmos.csv    average Request Units per operation, measured by Cosmos DB itself
  <csv>_instances.csv how many requests each API replica answered

Before a run: set RATE_LIMIT_ENABLED=0 on the API and upload a few videos. Test only your own system.
"""
import csv
import random
import uuid
from collections import Counter, defaultdict

from locust import HttpUser, between, events, task

PASSWORD = f"Load-{uuid.uuid4().hex}"
charges = defaultdict(list)
instances = Counter()


@events.request.add_listener
def record_headers(name, response, **_):
    if response is None or not response.headers:
        return
    if instance := response.headers.get("X-Instance"):
        instances[instance] += 1
    if charge := response.headers.get("X-Request-Charge"):
        charges[name].append(float(charge))


@events.quitting.add_listener
def write_summary(environment, **_):
    print("\nRequests per API replica:", dict(instances))
    rows = [(name, len(v), round(sum(v) / len(v), 2), max(v)) for name, v in sorted(charges.items())]
    print("Request Units (operation, requests, average, highest):", *rows, sep="\n  ")
    prefix = getattr(environment.parsed_options, "csv_prefix", None)
    if not prefix:
        return
    with open(f"{prefix}_cosmos.csv", "w", newline="") as file:
        csv.writer(file).writerows([("operation", "requests", "average_ru", "highest_ru"), *rows])
    with open(f"{prefix}_instances.csv", "w", newline="") as file:
        csv.writer(file).writerows([("instance", "requests"), *instances.items()])


class Viewer(HttpUser):
    """Anonymous visitor: scrolls the feed and opens videos. Most real traffic looks like this."""

    weight = 4
    wait_time = between(1, 3)

    def on_start(self):
        self.videos = []

    @task(5)
    def feed(self):
        page = self.client.get("/api/videos/", name="feed").json()
        self.videos = [video["id"] for video in page.get("results", [])] or self.videos
        if page.get("next") and random.random() < 0.3:
            self.client.get(f"/api{page['next']}", name="feed (next page)")

    @task(3)
    def open_video(self):
        if self.videos:
            video = random.choice(self.videos)
            self.client.get(f"/api/videos/{video}/", name="video detail")
            self.client.get(f"/api/videos/{video}/comments/", name="comments")


class Member(HttpUser):
    """Signed-in user: browses, likes and sometimes comments."""

    weight = 1
    wait_time = between(2, 5)

    def on_start(self):
        name = f"load_{uuid.uuid4().hex[:12]}"
        account = {"username": name, "email": f"{name}@example.com", "password": PASSWORD}
        self.client.post("/api/auth/register/", json=account, name="register")
        tokens = self.client.post("/api/auth/token/", json=account, name="log in").json()
        self.client.headers["Authorization"] = f"Bearer {tokens.get('access', '')}"
        self.videos = []

    @task(5)
    def feed(self):
        page = self.client.get("/api/videos/", name="feed (signed in)").json()
        self.videos = [video["id"] for video in page.get("results", [])]

    @task(3)
    def like_and_unlike(self):
        if self.videos:
            path = f"/api/videos/{random.choice(self.videos)}/like/"
            self.client.post(path, name="like")
            self.client.delete(path, name="unlike")

    @task(1)
    def upload_grant(self):
        file = {"filename": "a.mp4", "content_type": "video/mp4", "size_bytes": 1000}
        self.client.post("/api/videos/upload-url/", json=file, name="upload grant")

    @task(1)
    def comment(self):
        # Each comment is one Azure AI Language call in the worker; the free tier has a monthly limit.
        if self.videos and random.random() < 0.3:
            path = f"/api/videos/{random.choice(self.videos)}/comments/"
            self.client.post(path, json={"text": "Load test comment"}, name="add comment")
