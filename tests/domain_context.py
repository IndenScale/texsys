"""In-process fixture for the same workspace method contract as the stdio Sidecar."""

from contextlib import contextmanager

from texsys.studio.sidecar import DomainService


@contextmanager
def attached_domain(root):
  service = DomainService()
  service.dispatch("initialize", {"protocolVersion": 1})
  service.dispatch("workspace.attach", {"root": str(root.resolve()), "contextId": "fixture"})
  try:
    def request(method, **params):
      return service.dispatch(method, {"contextId": "fixture", **params})
    yield request
  finally:
    service.close()
