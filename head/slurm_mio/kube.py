"""The few requests to Kubernetes that the head makes, with the pod's own
service account and without kubectl."""
import http.client
import json
import os
import ssl
import urllib.parse

ACCOUNT = "/var/run/secrets/kubernetes.io/serviceaccount"


class Trouble(Exception):
    """No answer, or an answer that is not a verdict."""


class Kube:
    def __init__(self, namespace):
        self.namespace, self.connection = namespace, None
        self.jobs = f"/apis/batch/v1/namespaces/{namespace}/jobs"
        self.pods = f"/api/v1/namespaces/{namespace}/pods"
        self.events = f"/api/v1/namespaces/{namespace}/events"

    def request(self, method, path, body=None):
        """Returns (HTTP status, answer). Raises Trouble if there is none."""
        with open(ACCOUNT + "/token") as f:                     # read each time: Kubernetes replaces it
            headers = {"Authorization": "Bearer " + f.read().strip(), "Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/merge-patch+json" if method == "PATCH" else "application/json"
        for attempt in (1, 2):
            try:
                if not self.connection:
                    self.connection = http.client.HTTPSConnection(
                        os.environ["KUBERNETES_SERVICE_HOST"], int(os.environ.get("KUBERNETES_SERVICE_PORT", 443)), timeout=40,
                        context=ssl.create_default_context(cafile=ACCOUNT + "/ca.crt"))
                self.connection.request(method, path, json.dumps(body) if body is not None else None, headers)
                answer = self.connection.getresponse()
                return answer.status, json.loads(answer.read() or b"{}")
            except (OSError, http.client.HTTPException, ValueError) as e:
                self.connection = None
                # A connection that was kept open may have been closed over there. POST is safe too: a second one for the same name gets 409
                if attempt == 2:
                    raise Trouble(f"{method} {path}: {type(e).__name__} {e}") from None

    def list(self, path, **selector):
        status, answer = self.request("GET", path + "?" + urllib.parse.urlencode(selector))
        if status != 200 or "items" not in answer:
            raise Trouble(f"GET {path}: {status} {answer.get('message')}")
        return answer["items"]

    def list_jobs(self, labels):
        return self.list(self.jobs, labelSelector=labels)

    def list_pods(self, labels):
        return self.list(self.pods, labelSelector=labels)

    def refusals(self):
        """What Kubernetes last said of each Job whose pods it could not make, by the Job's name."""
        found = self.list(self.events, fieldSelector="involvedObject.kind=Job,reason=FailedCreate")
        found.sort(key=lambda e: e.get("lastTimestamp") or e.get("eventTime") or "")
        return {e["involvedObject"]["name"]: e.get("message") or "" for e in found}

    def notices(self):
        """What the controller of the reservations last said of each Job, by the Job's uid: its short reason, and the text."""
        found = self.list(self.events, fieldSelector="involvedObject.kind=Job,reportingComponent=gpu-reservation-controller")
        found.sort(key=lambda e: e.get("lastTimestamp") or e.get("eventTime") or "")
        return {e["involvedObject"].get("uid"): (e.get("reason"), " ".join((e.get("message") or "").split())) for e in found}

    def create_job(self, manifest):
        """Returns "" or the reason why Kubernetes refuses it for good."""
        status, answer = self.request("POST", self.jobs, manifest)
        if status in (201, 409):                                # 409: made before a crash, and used now
            return ""
        if status == 429 or status >= 500:
            raise Trouble(f"creating {manifest['metadata']['name']}: {status} {answer.get('message')}")
        return answer.get("message") or f"HTTP status {status}"

    def delete_job(self, name):
        status, answer = self.request("DELETE", f"{self.jobs}/{name}", {"propagationPolicy": "Background"})
        if status not in (200, 202, 404):
            raise Trouble(f"deleting {name}: {status} {answer.get('message')}")

    def set_deadline(self, pod, seconds):
        status, answer = self.request("PATCH", f"{self.pods}/{pod}", {"spec": {"activeDeadlineSeconds": seconds}})
        return "" if status == 200 else answer.get("message") or f"HTTP status {status}"

    def delete_pod(self, name, uid):
        """Only the pod with this uid, and not a later one of the same name. Returns "" or why it was not done."""
        status, answer = self.request("DELETE", f"{self.pods}/{name}", {"preconditions": {"uid": uid}})
        return "" if status in (200, 202) else answer.get("message") or f"HTTP status {status}"
