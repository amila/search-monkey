"""What runs in a connector's container. It has an image of its own, deploy/connectors/Dockerfile.

Nothing here may import search_monkey: that is not in the image. The control plane and this share a job, job.json,
and a result, result.json; see collect.py for both.
"""
