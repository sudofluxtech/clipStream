"""End-to-end check of a running ClipStream system. Uses only the Python standard library.

    python scripts/smoke_test.py http://localhost:8080 --video clip.mp4
    python scripts/smoke_test.py https://<app>.azurewebsites.net --video clip.mp4 --instances 2

It registers a temporary user, uploads a real video directly to Blob Storage, waits for the worker to
publish it, likes and comments on it, checks playback, then deletes the video.
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.request
import uuid


def call(method, url, body=None, token=None, headers=None, raw=None):
    headers = dict(headers or {})
    data = raw
    if body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, response.read(), response.headers
    except urllib.error.HTTPError as error:
        return error.code, error.read(), error.headers


def check(name, condition, detail=""):
    print(f"{'PASS' if condition else 'FAIL'}  {name}  {detail}", flush=True)
    if not condition:
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("base", help="site or API address, without /api")
    parser.add_argument("--video", required=True, help="a short MP4 file")
    parser.add_argument("--instances", type=int, default=1, help="how many API replicas must answer")
    parser.add_argument("--wait", type=int, default=180, help="seconds to wait for the worker")
    options = parser.parse_args()
    api = options.base.rstrip("/") + "/api"

    def send(method, path, body=None, token=None):
        status, content, _ = call(method, api + path, body, token)
        return status, json.loads(content) if content else None

    status, body = send("GET", "/health/ready/")
    check("API is ready", status == 200, body)

    seen = set()
    for _ in range(60):
        seen.add(call("GET", f"{api}/health/")[2].get("X-Instance"))
        if len(seen) >= options.instances:
            break
        time.sleep(0.5)
    check(f"at least {options.instances} replica(s) answered", len(seen) >= options.instances, sorted(seen))

    name, password = f"smoke_{uuid.uuid4().hex[:10]}", f"Pw-{uuid.uuid4().hex}"
    user = {"username": name, "email": f"{name}@example.com", "password": password}
    status, body = send("POST", "/auth/register/", user)
    check("register", status == 201, body if status != 201 else "")
    status, tokens = send("POST", "/auth/token/", {"username": name, "password": password})
    check("log in", status == 200)
    token = tokens["access"]

    with open(options.video, "rb") as file:
        video = file.read()
    grant = {"filename": "clip.mp4", "content_type": "video/mp4", "size_bytes": len(video)}
    status, upload = send("POST", "/videos/upload-url/", grant, token)
    check("get upload link", status == 200)
    blob_headers = {"x-ms-blob-type": "BlockBlob", "Content-Type": "video/mp4"}
    url = upload["video"]["upload_url"]
    status, body, _ = call("PUT", url, headers=blob_headers, raw=video)
    check("upload directly to Blob Storage", status == 201, body[:300] if status != 201 else f"{len(video)} bytes")
    status, _, _ = call("PUT", url, headers=blob_headers, raw=b"replaced")
    check("upload link cannot overwrite the file", status in (403, 409), status)

    started = time.monotonic()
    registration = {"title": "Smoke test", "blob_name": upload["video"]["blob_name"]}
    status, item = send("POST", "/videos/", registration, token)
    check("register video (202 Accepted)", status == 202, item if status != 202 else "")
    path = f"/videos/{item['id']}/"
    while item["status"] == "processing" and time.monotonic() - started < options.wait:
        time.sleep(1)
        _, item = send("GET", path, token=token)
    took = f"{time.monotonic() - started:.1f} s"
    check("worker published it", item["status"] == "ready", f"{took} {item['processing_error']}")

    status, picture, _ = call("GET", item["thumbnail_url"])
    check("thumbnail is a JPEG", status == 200 and picture[:2] == b"\xff\xd8", f"{len(picture)} bytes")
    status, part, _ = call("GET", item["video_url"], headers={"Range": "bytes=0-99"})
    check("video supports seeking (206)", status == 206 and part == video[:100])

    status, body = send("POST", path + "like/", token=token)
    check("like", (status, body) == (200, {"liked": True, "like_count": 1}), body)
    status, comment = send("POST", path + "comments/", {"text": "Lovely clip"}, token)
    check("comment", status == 201)
    while comment["sentiment"] == "pending" and time.monotonic() - started < options.wait:
        time.sleep(1)
        comment = send("GET", path + "comments/")[1]["results"][0]
    check("worker processed the comment", comment["sentiment"] != "pending", comment["sentiment"])

    check("delete", send("DELETE", path, token=token)[0] == 204)
    check("deleted video is gone", send("GET", path, token=token)[0] == 404)

    fake = b"This is a text file pretending to be a video."
    _, upload = send("POST", "/videos/upload-url/", {**grant, "size_bytes": len(fake)}, token)
    call("PUT", upload["video"]["upload_url"], headers=blob_headers, raw=fake)
    _, item = send("POST", "/videos/", {"title": "Fake", "blob_name": upload["video"]["blob_name"]}, token)
    path, started = f"/videos/{item['id']}/", time.monotonic()
    while item["status"] == "processing" and time.monotonic() - started < options.wait:
        time.sleep(1)
        _, item = send("GET", path, token=token)
    check("a fake video is rejected", item["status"] == "failed", item["processing_error"])
    check("and stays private", send("GET", path)[0] == 404)
    send("DELETE", path, token=token)
    print("All checks passed.")


if __name__ == "__main__":
    main()
