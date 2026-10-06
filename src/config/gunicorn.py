import os

bind = "localhost:8001"
preload_app = True
timeout = 200
max_requests = 500
max_requests_jitter = 10

# With one sync worker every request waits for the slowest one in front of
# it (Home, its deferred episode labels, HTMX polls). WEB_CONCURRENCY still
# overrides the default.
workers = int(os.environ.get("WEB_CONCURRENCY", "3"))

accesslog = "-"
errorlog = "-"
